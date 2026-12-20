"""A slow external interpreter must not starve the Qt event loop."""
import os
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from app import optical_engines as engines
from app import status


@pytest.fixture
def service(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    settings = SimpleNamespace(get=lambda k, d=None: d, path=tmp_path / 'settings.json')
    workspace = SimpleNamespace(workspace=None, current_project=lambda: None)
    tasks = SimpleNamespace(active=lambda: None, latest=lambda: None)
    svc = status.StatusService(settings, workspace, tasks)
    svc._timer.stop()
    yield app, svc
    svc.deleteLater()


def drain_until(app, ready):
    deadline = time.monotonic() + 4
    while not ready() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.003)
    assert ready()


def test_slow_probe_does_not_block_snapshots_or_qt(service, monkeypatch):
    app, svc = service
    entered, release = threading.Event(), threading.Event()
    threads, signals = [], []

    def slow(settings, force=False):
        threads.append(threading.get_ident())
        entered.set()
        assert release.wait(5)
        return {"recommended": "zemax"}

    monkeypatch.setattr(svc.zemax, "snapshot", Mock(return_value={"state": "ready"}))
    monkeypatch.setattr(engines, "engine_status", slow)
    svc.enginesChanged.connect(lambda: signals.append(threading.get_ident()))
    try:
        svc.refresh_zemax()
        assert entered.wait(2)
        tick = []
        QTimer.singleShot(0, lambda: tick.append(True))
        for _ in range(3):
            svc.refresh_zemax()
            assert svc.snapshot()["engines"] == svc.engine_snapshot() == {}
        drain_until(app, lambda: bool(tick))
        assert svc._probe_running and len(threads) == 1
        assert threads[0] != threading.get_ident()
    finally:
        release.set()
    drain_until(app, lambda: not svc._probe_running)
    assert signals == [threading.get_ident()]
    assert svc.snapshot()["engines"]["recommended"] == "zemax"
    svc.refresh_zemax()
    drain_until(app, lambda: not svc._probe_running)
    assert len(threads) == 1  # The periodic process scan does not re-import Optiland.


def test_settings_change_coalesces_and_skips_stale_results(service, monkeypatch):
    app, svc = service
    probe = Mock(side_effect=[{"recommended": "stale"}, {"recommended": "optiland"},
                              OSError("fake interpreter failure")])
    monkeypatch.setattr(svc.zemax, "snapshot", Mock(return_value={"state": "ready"}))
    monkeypatch.setattr(engines, "engine_status", probe)
    published = []
    svc.enginesChanged.connect(lambda: published.append(svc.engine_snapshot()))
    svc.refresh_zemax()
    svc.refresh_all(force_zemax=True)
    svc.refresh_all(force_zemax=True)
    drain_until(app, lambda: not svc._probe_running)
    assert probe.call_count == 2
    assert probe.call_args.kwargs["force"]
    assert published == [{"recommended": "optiland"}]
    svc.refresh_all(force_zemax=True)
    drain_until(app, lambda: not svc._probe_running)
    assert svc.engine_snapshot() == published[0]
    assert len(published) == 1 and probe.call_count == 3


def test_cache_lifetime_starts_after_slow_probe(monkeypatch, tmp_path):
    clock = [50.]
    monkeypatch.setattr(engines, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(engines, "_CACHE", {})
    monkeypatch.setattr(engines, "find_optiland_python", lambda settings: tmp_path / "python")
    monkeypatch.setattr(engines, "optiland_script", lambda: tmp_path)
    def slow_run(*args, **kwargs):
        clock[0] += 26.
        return SimpleNamespace(returncode=0, stdout='{"ok":true,"version":"test"}')
    run = Mock(side_effect=slow_run)
    monkeypatch.setattr(engines.subprocess, "run", run)
    assert engines.optiland_engine()["available"]
    clock[0] += engines._CACHE_TTL - 1.
    assert engines.optiland_engine()["version"] == "test"
    assert run.call_count == 1
    clock[0] += 2.
    engines.optiland_engine()
    assert run.call_count == 2
    engines.optiland_engine(force=True)
    assert run.call_count == 3
