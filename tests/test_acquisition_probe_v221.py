"""Offline engine selection for desktop acquisition, with no external probes."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app import acquisition_service as acquisition


@pytest.fixture
def setup(tmp_path, monkeypatch):
    source = tmp_path / "model.zmx"
    source.write_bytes(b"fixture")
    project = SimpleNamespace(path=tmp_path, project_id="test", source_zmx=source)
    env = SimpleNamespace(availability=Mock(return_value={"ready": True}))
    service = acquisition.ZemaxAcquisition(settings=object(), env=env)
    for name in ("CopilotIngestRunner", "OpenSourceIngestRunner", "QTimer"):
        monkeypatch.setattr(acquisition, name, Mock())
    engines = acquisition.optical_engines
    monkeypatch.setattr(engines, "engine_status", Mock(side_effect=AssertionError("combined probe")))
    monkeypatch.setattr(engines, "zemax_engine", Mock(return_value={"available": True}))
    monkeypatch.setattr(engines, "optiland_engine", Mock(return_value={"available": True}))
    return service, project, engines


def test_ready_zemax_never_probes_optiland(setup):
    service, project, engines = setup
    assert service.start(project)
    assert service.state == "RUNNING" and service.context["engine"] == "zemax"
    engines.zemax_engine.assert_called_once_with(service.settings)
    engines.optiland_engine.assert_not_called()
    acquisition.CopilotIngestRunner.return_value.start.assert_called_once_with(
        str(project.source_zmx), project.project_id, service.context["label"])
    acquisition.OpenSourceIngestRunner.assert_not_called()


@pytest.mark.parametrize("missing", ["zemax", "runtime"])
def test_fallback_retains_contract_when_zemax_cannot_run(setup, missing):
    service, project, engines = setup
    contract = project.path / "requirement.json"
    contract.write_text("{}", encoding="utf8")
    if missing == "zemax":
        engines.zemax_engine.return_value = {"available": False}
    else:
        service.env.availability.return_value = {"ready": False}
    assert service.start(project)
    assert service.state == "RUNNING" and service.context["engine"] == "optiland"
    engines.optiland_engine.assert_called_once_with(service.settings)
    acquisition.OpenSourceIngestRunner.return_value.start.assert_called_once_with(
        str(project.source_zmx), project.project_id, service.context["label"],
        contract_path=str(contract))
    acquisition.CopilotIngestRunner.assert_not_called()


def test_no_engine_reports_failure_without_launching(setup):
    service, project, engines = setup
    engines.zemax_engine.return_value = {"available": False}
    engines.optiland_engine.return_value = {"available": False, "reason": "no open-source backend"}
    events = []
    service.finished.connect(lambda *args: events.append(args))
    assert not service.start(project)
    assert service.state == "FAILED"
    assert len(events) == 1 and not events[0][0] and "no open-source backend" in events[0][1]
    acquisition.CopilotIngestRunner.assert_not_called()
    acquisition.OpenSourceIngestRunner.assert_not_called()
