"""Offline tests for Windows path migration and isolated ODA tool processes."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from app import config
from app.settings import SettingsStore
from app.workspace import WorkspaceManager
from resources.copilot.core import oda_paths, zos_session


def test_oda_policy_and_override(monkeypatch, tmp_path):
    monkeypatch.delenv("ODA_ROOT", raising=False)
    assert oda_paths.oda_root() == oda_paths.DEFAULT_ROOT
    for unsafe in ("relative", str(tmp_path / ".." / "elsewhere")):
        monkeypatch.setenv("ODA_ROOT", unsafe)
        with pytest.raises(ValueError):
            oda_paths.oda_root()


def test_default_and_child_processes_share_data_without_moving_credentials(tmp_path):
    root = tmp_path / "光学工程" / "ODA"
    env = dict(os.environ, ODA_ROOT=str(root), APPDATA=str(tmp_path / "roaming"),
               LOCALAPPDATA=str(tmp_path / "local"), USERPROFILE=str(tmp_path / "home"))
    script = """
import os
import tempfile
from pathlib import Path
from app import config
from app.settings import SettingsStore
from app.workspace import WorkspaceManager
from app.zcode_profiles import ZCodeProfileManager
from app.agent_gateway import build_child_environment
from app.harness_service import HarnessService
from app import zos_broker
from resources.copilot.core import pipeline
from resources.copilot.studio import library

root = Path(os.environ["ODA_ROOT"])
profile = {k: os.environ[k] for k in ("USERPROFILE", "APPDATA", "LOCALAPPDATA")}
old_temp = os.environ.get("ODA_REAL_TEMP") or os.environ.get("TEMP")
config.configure_runtime()
if old_temp and Path(old_temp).is_dir():
    assert os.environ["ODA_REAL_TEMP"] == old_temp
assert all(os.environ[k] == v for k,v in profile.items())
runtime = root / "Runtime"
assert Path(tempfile.gettempdir()) == runtime / "Temp"
assert all(Path(os.environ[k]) == runtime / "Temp" for k in ("TEMP", "TMP", "TMPDIR"))
assert config.LOG_DIR == runtime / "logs"
assert config.CACHE_DIR == runtime / "cache"
assert config.EXPORT_DIR == root / "Exports"
assert config.SECURE_FILE.parent == Path(profile["APPDATA"]) / config.APP_ID
assert zos_broker._LOG_PATH.parent == config.LOG_DIR
assert zos_broker._STATE_PATH.parent == runtime / "run"
assert library.default_db() == runtime / "optics" / "library-v1.sqlite"
mgr = WorkspaceManager(SettingsStore())
ws = mgr.bootstrap()
assert ws.path == root / "Workspaces" / "Default Workspace"
assert config.DEFAULT_PROJECTS_DIR == ws.path / "Projects" == Path(pipeline.PROJECTS_DIR)
project = mgr.create_project("新项目")
assert project.path.parent == config.DEFAULT_PROJECTS_DIR
assert (project.path / "project.json").is_file()
from types import SimpleNamespace
host = HarnessService._profile_root(SimpleNamespace(_profile_root_override=None), "h_example")
assert host == runtime / "harness_runs" / "h_example"
p = ZCodeProfileManager(host).ensure("G0")
e = build_child_environment(p.env_vars())
assert e["ODA_ROOT"] == str(root)
for k in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TMP", "TEMP", "ZCODE_DATA_BASE_DIR"):
    assert Path(e[k]).is_relative_to(host)
assert not (Path(profile["LOCALAPPDATA"]) / config.APP_ID).exists()
"""
    repo = Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", script],
                   env=env, cwd=repo, check=True, timeout=60)
    # App Server executes design_studio in a standalone interpreter without app/ on sys.path.
    process = subprocess.run(
        [sys.executable, "-B", "-c", "from studio.library import default_db; print(default_db())"],
        cwd=repo / "resources/copilot", env=dict(env, PYTHONIOENCODING="utf8"),
        check=True, text=True, encoding="utf8", capture_output=True, timeout=30)
    assert Path(process.stdout.strip()) == root / "Runtime/optics/library-v1.sqlite"


def test_workspace_and_session_paths_are_upgraded_selectively(monkeypatch, tmp_path):
    from app.harness_service import HarnessService, TASK_SCHEMA

    old = tmp_path / "Documents" / config.LEGACY_NAME
    workspace = tmp_path / "Workspaces"
    new = workspace / "Default Workspace"
    logs = tmp_path / "local" / config.APP_ID / "logs"
    monkeypatch.setattr(config, "DOCUMENTS", old.parent)
    monkeypatch.setattr(config, "ODA_ROOT", tmp_path)
    monkeypatch.setattr(config, "WORKSPACES_DIR", workspace)
    monkeypatch.setattr(config, "DEFAULT_WORKSPACE", new)
    monkeypatch.setattr(config, "LOCAL_APP_DIR", tmp_path / "Runtime")
    monkeypatch.setattr(config, "ensure_dirs", lambda: None)
    monkeypatch.setenv("LOCALAPPDATA", str(logs.parent.parent))
    legacy = old / new.name
    other = tmp_path / "Documents" / (config.APP_NAME + " personal")
    data = {"workspace": {"current": str(legacy), "default_parent": str(old),
                          "recent": [str(legacy), str(new), str(other)]},
            "data": {"log_dir": str(logs)}, "note": str(legacy)}
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(json.dumps(data), encoding="utf8")
    original = settings_path.read_bytes()
    mgr = WorkspaceManager(SettingsStore(settings_path))
    mgr.create_workspace(workspace, new.name, switch=False, import_samples=False)
    assert mgr.settings.get("workspace.recent") == [str(new), str(other)]
    assert mgr.settings.get("workspace.default_parent") == str(workspace)
    assert mgr.settings.get("data.log_dir") == str(tmp_path / "Runtime" / "logs")
    assert mgr.settings.get("note") == str(legacy)
    assert settings_path.read_bytes() == original
    assert mgr.bootstrap().path == new
    assert config.migrated_path(old / ".." / "other") == old / ".." / "other"
    (workspace / "Lab/Studio230").mkdir(parents=True)
    assert config.migrated_path("E:/ODA_Lab/Studio230") == workspace / "Lab/Studio230"
    (tmp_path / "History/Probes/oda_final3_probe_ws").mkdir(parents=True)
    assert config.migrated_path("C:/oda_final3_probe_ws") == tmp_path / "History/Probes/oda_final3_probe_ws"
    (tmp_path / "History/Exports").mkdir(parents=True)
    assert config.migrated_path(Path.home() / "Downloads" / config.LEGACY_NAME) == tmp_path / "History/Exports"
    project = mgr.create_project("existing")
    d = project.path / "Harness/h_example"
    (d / "workspace").mkdir(parents=True)
    old_project = legacy / "Projects" / project.project_id
    task = dict(schema=TASK_SCHEMA, session_id="kept", user_request=str(old_project),
                project_path=str(old_project), workspace=str(old_project / "Harness/h_example/workspace"),
                protected_assets=[{"path": str(old_project / "seed.zmx"), "sha256": "same"}])
    task_path = d / "task.json"
    task_path.write_text(json.dumps(task), encoding="utf8")
    original = task_path.read_bytes()
    loaded = HarnessService._load_task_from_dir(None, d)
    assert loaded["workspace"] == str(d / "workspace")
    assert loaded["project_path"] == str(project.path)
    assert loaded["protected_assets"] == [{"path": str(project.path / "seed.zmx"), "sha256": "same"}]
    assert loaded["user_request"] == str(old_project)
    assert loaded["session_id"] == "kept" and task_path.read_bytes() == original
    mgr.settings.set("workspace.current", str(tmp_path / "missing"))
    assert mgr.bootstrap().current_project_id == project.project_id


def test_zos_uses_ascii_scratch_and_preserves_input(monkeypatch, tmp_path):
    from types import SimpleNamespace

    scratch = tmp_path / "中文目录" / "odc_scratch"
    monkeypatch.setattr(zos_session, "SCRATCH", str(scratch))
    loaded = []
    system = SimpleNamespace(LoadFile=lambda path, _: loaded.append(path))
    monkeypatch.setattr(zos_session, "connect", lambda mode: (None, system))
    model = tmp_path / "测试镜头.zmx"
    model.write_bytes(b"fixture")
    with zos_session.ModelWorkspace(str(model)) as ws:
        assert ws.original_unchanged()
        assert Path(loaded[0]).parent.samefile(scratch)
        assert Path(loaded[0]).read_bytes() == model.read_bytes()
        if os.name == "nt":
            assert loaded[0].isascii()
        with zos_session.scratch_dir("layout") as tmp:
            assert Path(tmp).parent.samefile(scratch)
        assert not Path(tmp).exists()
