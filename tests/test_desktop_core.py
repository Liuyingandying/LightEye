"""Core tests for settings, workspace isolation, status detection and AI config."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402
from app.settings import SettingsStore  # noqa: E402
from app.status import ZemaxDetector, ai_status, probe_ai_connection  # noqa: E402
from app.workspace import WorkspaceManager, WorkspaceError, human_size  # noqa: E402


@pytest.fixture()
def store(tmp_path):
    return SettingsStore(tmp_path / "settings.json")


def test_settings_roundtrip(store, tmp_path):
    store.set("general.theme", "dark")
    store.set("general.start_page", "analysis")
    store.set("workspace.recent", [str(tmp_path)])
    store.save()
    again = SettingsStore(tmp_path / "settings.json")
    assert again.get("general.theme") == "dark"
    assert again.get("general.start_page") == "analysis"
    assert again.get("workspace.recent") == [str(tmp_path)]


def test_settings_redacted_never_contains_key(store, tmp_path, monkeypatch):
    store.set("ai.key_saved", True)
    store.set("ai.provider", "openai")
    store.save()
    raw = (tmp_path / "settings.json").read_text(encoding="utf-8")
    assert "api_key" not in raw.lower()
    assert "secret" not in raw.lower()
    red = store.redacted()
    assert "api_key" not in json.dumps(red)


def test_recent_workspace_dedup(store, tmp_path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()
    (a / "workspace.json").write_text("{}", encoding="utf-8")
    (b / "workspace.json").write_text("{}", encoding="utf-8")
    store.add_recent_workspace(a)
    store.add_recent_workspace(b)
    store.add_recent_workspace(a)
    recent = store.get("workspace.recent")
    assert recent[0] == str(a)
    assert sum(1 for x in recent if Path(x) == a) == 1


def test_workspace_create_structure_and_isolation(tmp_path, store):
    wm = WorkspaceManager(store)
    ws = wm.create_workspace(tmp_path, "Test WS", switch=True, import_samples=False)
    assert (ws.path / "workspace.json").exists()
    for d in ["Projects", "Designs", "Analyses", "References", "Iterations", "Reports", "Logs", "Cache"]:
        assert (ws.path / d).is_dir()
    p = wm.create_project("My Lens")
    assert p.path.is_dir()
    assert (p.path / "Designs").is_dir()
    assert (p.path / "project.json").exists()
    assert wm.current_project().project_id == p.project_id
    # Second workspace must not see the first project.
    other = wm.create_workspace(tmp_path, "Other WS", switch=True, import_samples=False)
    assert other.projects == []


def test_import_zmx_and_sha(tmp_path, store):
    wm = WorkspaceManager(store)
    wm.create_workspace(tmp_path, "WS", switch=True, import_samples=False)
    zmx = tmp_path / "sample.zmx"
    zmx.write_bytes(b"VERS 2401\nMODE SEQ\n")
    p = wm.import_zmx(zmx)
    dest = Path(p.extra["source_zmx"])
    assert dest.exists()
    assert p.sha256 and len(p.sha256) == 64
    assert p.status == "imported"
    assert p.data_bundle is None


def test_project_path_outside_workspace_rejected(tmp_path, store):
    wm = WorkspaceManager(store)
    wm.create_workspace(tmp_path, "WS", switch=True, import_samples=False)
    p = wm.create_project("Lens")
    p.path = tmp_path.parent / "outside"
    with pytest.raises(WorkspaceError):
        wm.safe_project_path(p)


def test_zemax_detector_no_process(store, monkeypatch):
    det = ZemaxDetector(store)
    monkeypatch.setattr(det, "processes", lambda: [])
    snap = det.snapshot(force=True)
    assert "installed" in snap
    assert snap["running"] is False
    assert snap["state"] in ("not_installed", "not_running", "api_unavailable")


def test_ai_unconfigured(store):
    snap = ai_status(store)
    assert snap["state"] == "unconfigured"
    assert snap["key_saved"] is False


def test_ai_invalid_endpoint(store):
    store.set("ai.provider", "openai")
    store.set("ai.endpoint", "not-a-url")
    store.set("ai.key_saved", True)
    result = probe_ai_connection(store)
    assert result["ok"] is False


def test_human_size():
    assert human_size(0) == "0 B"
    assert human_size(1024).startswith("1.0 KB")
    assert human_size(1024 * 1024).startswith("1.0 MB")


def test_adapter_real_samples(store, tmp_path):
    import shutil
    from app.project_data import ProjectDataAdapter
    src = Path(__file__).resolve().parents[1] / "resources/sample_data"
    assert (src / "cooke_triplet/project.json").is_file()
    wm = WorkspaceManager(store)
    ws = wm.create_workspace(tmp_path, "AdapterWS", switch=True, import_samples=False)
    for name in ("cooke_triplet",):
        shutil.copytree(src / name, ws.path / "Projects" / name)
    wm.refresh()
    ada = ProjectDataAdapter(wm)
    for p in wm.workspace.projects:
        pl = ada.payload_for(p)
        assert pl["schema"] == "oda.project/1"
        assert pl["project"]["id"] == p.project_id
        assert pl["availability"]["mtf"] is True
        assert pl["data"] and pl["data"]["optimized"]
        assert pl["data"]["optimized"]["metrics"]["n_surfaces"] > 0
        for c in pl["data"]["candidates"]:
            assert c["real"] is True
        # no synthetic candidates in 1.1
        assert all(c["id"] not in ("C1", "C2", "C3", "C4", "C5", "C6") for c in pl["data"]["candidates"])


def test_adapter_empty_project(store, tmp_path):
    from app.project_data import ProjectDataAdapter
    wm = WorkspaceManager(store)
    wm.create_workspace(tmp_path, "EmptyAdapterWS", switch=True, import_samples=False)
    p = wm.create_project("空白项目")
    ada = ProjectDataAdapter(wm)
    pl = ada.payload_for(p)
    assert pl["project"]["id"] == p.project_id
    assert pl["data"] is None
    assert all(v is False for v in pl["availability"].values())
    assert pl["versions"] == []


def test_adapter_no_cross_project_leak(store, tmp_path):
    import shutil
    from app.project_data import ProjectDataAdapter
    src = Path(__file__).resolve().parents[1] / "resources/sample_data"
    assert (src / "cooke_triplet/project.json").is_file()
    wm = WorkspaceManager(store)
    wm.create_workspace(tmp_path, "LeakWS", switch=True, import_samples=False)
    shutil.copytree(src / "cooke_triplet", wm.workspace.path / "Projects" / "cooke_triplet")
    blank = wm.create_project("OnlyBlank")
    wm.refresh()
    ada = ProjectDataAdapter(wm)
    pl_blank = ada.payload_for(blank)
    assert pl_blank["data"] is None
    cooke = next(p for p in wm.workspace.projects if p.project_id == "cooke_triplet")
    pl_cooke = ada.payload_for(cooke)
    assert pl_cooke["data"] is not None
    assert pl_cooke["project"]["id"] == "cooke_triplet"


# ------------------------------------------------------------------ #
# 1.2.0 — requirement state / targets / AI client
# ------------------------------------------------------------------ #

def test_requirement_save_load_version(store, tmp_path):
    from app.requirement import load_requirement, save_requirement, empty_requirement
    pdir = tmp_path / "proj"
    pdir.mkdir()
    assert load_requirement(pdir) is None  # no requirement yet

    payload = empty_requirement()
    payload["raw_input"] = "设计一个 100× 显微物镜，NA 0.9"
    payload["structured"] = {"magnification": {"value": 100, "unit": "×", "state": "extracted"}}
    payload["history_summary"] = "规则解析 2 项参数"
    saved = save_requirement(pdir, payload)
    assert saved["version"] == 1
    loaded = load_requirement(pdir)
    assert loaded["version"] == 1
    assert loaded["raw_input"].startswith("设计一个 100×")
    assert any(h["action"] for h in loaded["history"])

    saved2 = save_requirement(pdir, dict(payload, raw_input="修改后的需求", history_summary="修改"))
    assert saved2["version"] == 2  # monotonic


def test_requirement_empty_file_is_none(store, tmp_path):
    import json
    from app.requirement import load_requirement
    pdir = tmp_path / "proj2"
    pdir.mkdir()
    (pdir / "requirement.json").write_text(json.dumps({"raw_input": "", "structured": {}}), encoding="utf-8")
    assert load_requirement(pdir) is None


def test_adapter_targets_from_requirement(store, tmp_path):
    from app.project_data import ProjectDataAdapter
    from app.requirement import save_requirement
    import shutil
    src = Path(__file__).resolve().parents[1] / "resources/sample_data"
    assert (src / "cooke_triplet/project.json").is_file()
    wm = WorkspaceManager(store)
    wm.create_workspace(tmp_path, "TargetWS", switch=True, import_samples=False)
    shutil.copytree(src / "cooke_triplet", wm.workspace.path / "Projects" / "cooke_triplet")
    wm.refresh()
    cooke = next(p for p in wm.workspace.projects if p.project_id == "cooke_triplet")
    ada = ProjectDataAdapter(wm)

    # No requirement -> targets unset (never borrow Cooke defaults)
    pl0 = ada.payload_for(cooke)
    assert pl0["data"]["targets"] is None
    assert pl0["data"]["targets_source"] == "unset"
    assert pl0["requirement"] is None

    # With a 100× microscope requirement -> targets come from it, not Cooke
    save_requirement(cooke.path, {
        "raw_input": "设计一个 100× 显微物镜，NA 0.9",
        "structured": {
            "magnification": {"value": 100, "unit": "×", "state": "extracted"},
            "na": {"value": 0.9, "unit": "", "state": "extracted"},
            "spot_rms_max_um": {"value": 0.5, "unit": "µm", "state": "confirmed"},
        },
        "history_summary": "测试",
    })
    pl1 = ada.payload_for(cooke)
    t = pl1["data"]["targets"]
    assert t["rms"]["value"] == 0.5
    assert "mtf50" not in t  # user never stated an MTF target
    assert pl1["data"]["targets_source"] == "requirement"
    assert pl1["requirement"]["version"] == 1


def test_adapter_version_images_embedded(store, tmp_path):
    from app.project_data import ProjectDataAdapter
    src = Path(__file__).resolve().parents[1] / "resources/sample_data"
    assert (src / "cooke_triplet/project.json").is_file()
    wm = WorkspaceManager(store)
    _it = tmp_path / "ImgWS_it"
    wm.create_workspace(_it, "ImgWS", switch=True, import_samples=False)
    import shutil
    shutil.copytree(src / "cooke_triplet", wm.workspace.path / "Projects" / "cooke_triplet")
    wm.refresh()
    cooke = next(p for p in wm.workspace.projects if p.project_id == "cooke_triplet")
    ada = ProjectDataAdapter(wm)
    pl = ada.payload_for(cooke)
    images = pl["data"]["optimized"].get("images") or {}
    assert "layout_3d" in images and images["layout_3d"].startswith("data:image/png;base64,")


def test_ai_client_extract_json():
    from app.ai_client import _extract_json
    assert _extract_json('前置说明 {"a": 1} 后缀') == {"a": 1}
    import pytest
    with pytest.raises(ValueError):
        _extract_json("没有 json")


def test_ai_client_requires_config():
    from app.ai_client import parse_requirement_ai
    try:
        parse_requirement_ai("openai", "", "http://localhost:9/v1", "key", "text", timeout=1)
        assert False, "should raise"
    except ValueError as exc:
        assert "模型" in str(exc)
