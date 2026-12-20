"""Qt backfill coordinator tests with no child processes or optical engines."""
import json
import os
import sys
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from app import analysis_backfill as backfill, zos_broker


def _write(folder, data):
    (folder / "analyses.json").write_text(json.dumps(data), encoding="utf-8")


def _complete(folder):
    doc = {
        "mtf": {"fields": [{}]},
        "spot": {"fields": [{"per_wavelength": [{"points": [[0, 0]]}]}]},
        "wavefront": {"grids": [{"values": [[0]]}]},
        "relative_illumination": {"series": [{"height_mm": [0], "relative_illumination": [1]}]},
        "fcd": {"series": [{}]}, "ray_fan": {"series": [{}]},
        "encircled_energy": {"series": [{}]},
    }
    _write(folder, doc)
    (folder / "layout3d.json").write_text(
        json.dumps({"surfaces": [{}], "rays": [{"wave": 1}]}), encoding="utf-8")


@pytest.fixture
def service(tmp_path, monkeypatch):
    (tmp_path / "model.zmx").write_bytes(b"fake model for offline tests")
    _write(tmp_path, {})
    env = NS(settings=object(), availability=Mock(return_value={
        "ready": True, "copilot_root": str(tmp_path), "python_exe": sys.executable}))
    svc = backfill.AnalysisBackfillService(env)
    events = []
    svc.finished.connect(lambda *args: events.append(args))
    engine = Mock(return_value={"available": True})
    monkeypatch.setattr(backfill.optical_engines, "zemax_engine", engine)
    for name in ("engine_status", "optiland_engine"):
        monkeypatch.setattr(backfill.optical_engines, name,
                            lambda *args, **kwargs: pytest.fail("Backfill must only check Zemax"))
    # Record launch arguments and signal wiring without starting Qt processes.
    factory = Mock(ProcessError=backfill.QProcess.ProcessError,
                   ProcessState=backfill.QProcess.ProcessState)
    monkeypatch.setattr(backfill, "QProcess", factory)
    monkeypatch.setattr(zos_broker, "broker_env", Mock(return_value={"ODA_TEST": "offline"}))
    monkeypatch.setattr(backfill, "threading", NS(
        Thread=lambda target, **kwargs: NS(start=target)))
    return svc, factory, engine, events


def test_complete_cache_skips_broker_and_force_reports_cache_hit(service, tmp_path):
    svc, factory, engine, events = service
    _complete(tmp_path)
    assert not svc.maybe_start_auto("V", tmp_path)
    assert not events
    assert not svc.start("V", tmp_path, force=True)
    assert len(events) == 1 and events[0][:2] == ("V", True)
    assert svc.refresh_required
    engine.assert_not_called()
    factory.assert_not_called()
    zos_broker.broker_env.assert_not_called()


@pytest.mark.parametrize("failure", ["unavailable", "probe_error", "config", "optiland", "missing", "bad_json"])
def test_blocked_version_never_spawns_and_does_not_loop(service, tmp_path, failure):
    svc, factory, engine, events = service
    if failure == "unavailable":
        engine.return_value = {"available": False, "reason": "disabled"}
        expected = "disabled"
    elif failure == "probe_error":
        engine.side_effect = OSError("test probe error")
        expected = "无法确认 Zemax"
    elif failure == "config":
        svc.env.availability.return_value = {"ready": False, "reason": "offline"}
        expected = "offline"
    elif failure == "optiland":
        _write(tmp_path, {"engine": {"id": "optiland"}})
        expected = "Optiland"
    elif failure == "missing":
        (tmp_path / "model.zmx").unlink()
        expected = "model.zmx"
    else:
        (tmp_path / "analyses.json").write_bytes(b"not-json")
        expected = "不可读"
    for _ in range(2):
        assert not svc.maybe_start_auto("V", tmp_path)
    assert len(events) == 1 and events[0][:2] == ("V", False)
    assert expected in events[0][2]
    factory.assert_not_called()
    zos_broker.broker_env.assert_not_called()


@pytest.mark.parametrize("status", ["partial", "error"])
def test_force_retry_runs_once_and_signals_success(service, tmp_path, status):
    svc, factory, engine, events = service
    _write(tmp_path, {"backfill": {"status": status}})
    assert not svc.maybe_start_auto("OLD", tmp_path)
    factory.assert_not_called()
    started = []
    svc.started.connect(started.append)
    assert svc.start("OLD", tmp_path, force=True)
    assert started == ["OLD"] and svc.running
    assert not svc.start("OTHER", tmp_path, force=True)
    proc = factory.return_value
    proc.setArguments.assert_called_once_with([
        "-X", "utf8", "-m", "core.cli", "backfill", "--version-dir", str(tmp_path.resolve())])
    proc.start.assert_called_once()
    engine.assert_called_once_with(svc.env.settings)
    assert proc.setProcessEnvironment.call_args.args[0].value("ODA_TEST") == "offline"
    _complete(tmp_path)
    svc._on_finished(0, None)
    svc._on_finished(0, None)
    assert not svc.running and svc.refresh_required
    assert len(events) == 1 and events[0][:2] == ("OLD", True)
    assert not svc.maybe_start_auto("OLD", tmp_path)
    factory.assert_called_once()


def test_stale_wave_zero_layout_requires_only_geometry(service, tmp_path):
    svc, factory, _, events = service
    _complete(tmp_path)
    assert not svc.maybe_start_auto("V", tmp_path)
    layout = tmp_path / "layout3d.json"
    stamp = layout.stat().st_mtime + 2
    layout.write_text(
        json.dumps({"surfaces": [{}], "rays": [{"wave": 0}]}), encoding="utf-8")
    # Force a timestamp change even on filesystems with coarse resolution.
    os.utime(layout, (stamp, stamp))
    assert backfill.missing_for_version(tmp_path) == ["layout3d"]
    assert svc.maybe_start_auto("V", tmp_path)
    svc._on_finished(0, None)
    assert events[0][:2] == ("V", False) and "layout3d" in events[0][2]
    assert not svc.maybe_start_auto("V", tmp_path)
    factory.assert_called_once()


def test_failure_reads_cached_reason_and_queues_latest_project(service, tmp_path, monkeypatch):
    svc, factory, _, events = service
    callbacks = []
    monkeypatch.setattr(backfill, "QTimer", NS(singleShot=lambda ms, cb: callbacks.append(cb)))
    new = tmp_path / "another"
    new.mkdir()
    (new / "model.zmx").write_bytes(b"second")
    assert svc.maybe_start_auto("V", tmp_path)
    assert not svc.maybe_start_auto("V", tmp_path)
    assert not svc.maybe_start_auto("skipped", tmp_path / "skipped")
    assert not svc.maybe_start_auto("SECOND", new)
    _write(tmp_path, {"backfill": {"status": "error", "reason": "engine timeout"}})
    svc._on_finished(1, None)
    assert len(events) == 1 and events[0][:2] == ("V", False)
    assert "engine timeout" in events[0][2]
    assert len(callbacks) == 1
    callbacks[0]()
    assert svc.running and svc.version_dir == new.resolve()
    assert factory.call_count == 2
    svc._on_error(factory.ProcessError.FailedToStart)
    assert not svc.running and events[-1][:2] == ("SECOND", False)


def test_cancel_while_broker_pending_ignores_late_launch(service, tmp_path, monkeypatch):
    svc, factory, _, _ = service
    queued = []
    monkeypatch.setattr(backfill, "threading", NS(
        Thread=lambda target, **kwargs: NS(start=lambda: queued.append(target))))
    proc = factory.return_value
    proc.state.return_value = factory.ProcessState.NotRunning
    assert svc.maybe_start_auto("V", tmp_path)
    svc.cancel()
    queued[0]()
    assert not svc.running
    proc.start.assert_not_called()
    proc.deleteLater.assert_called_once()
