"""Real bridge-level tests: DesktopBridge slots with genuine Qt objects and a
real MainWindow-driven service layer over a real temporary workspace.

The QWebChannel *JS* surface cannot run under pytest; the slots themselves
(``contractCall`` / ``saveRequirement`` / ``aiParse``) are the exact surface
QWebChannel exposes, so invoking them on a live QObject with a real services
provider exercises the full native path (bridge → window → service → disk →
adapter payload refresh).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtWidgets")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from app import design_contract as DC  # noqa: E402
from app.bridge import DesktopBridge  # noqa: E402
from app.settings import SettingsStore  # noqa: E402
from app.status import StatusService, TaskManager  # noqa: E402
from app.window import MainWindow  # noqa: E402
from app.workspace import WorkspaceManager  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def app_env(qapp, tmp_path):
    settings = SettingsStore(tmp_path / "settings.json")
    workspace = WorkspaceManager(settings)
    ws = workspace.create_workspace(tmp_path / "ws", "测试工作区", switch=True, import_samples=False)
    settings.set("workspace.current", str(ws.path))
    settings.save()
    tasks = TaskManager()
    status = StatusService(settings, workspace, tasks)
    win = MainWindow(settings, workspace, status, tasks, "Microsoft YaHei UI")
    project = workspace.create_project("桥接测试项目")
    workspace.set_current_project(project.project_id)
    win._load_content()
    yield win
    win.close()


def test_contract_call_parse_saves_and_bumps_rev(app_env):
    win = app_env
    payload = {
        "contract": {}, "save": True, "action": "parse",
        "text": "设计一内窥镜物镜，观察胃壁。已知 CCD 靶面为 1.2 × 1.2 mm",
    }
    raw = win.bridge.contractCall("parse", json.dumps(payload, ensure_ascii=False))
    res = json.loads(raw)
    assert res["ok"] is True
    assert res["rev"] == 1
    assert res["contract"]["system_class"] == "endoscope"
    assert res["saved"] is True
    # real file on disk in the real project dir
    project = win.workspace.current_project()
    on_disk = DC.load_contract(project.path)
    assert on_disk["parameters"]["sensor_width_mm"]["value"] == 1.2
    # payload refreshed through the adapter (analysis page sees the contract)
    assert win._payload["requirement"]["system_class"] == "endoscope"


def test_contract_call_requires_project(app_env):
    win = app_env
    # simulate "no current project" the way the shell does before a workspace
    # is opened: the WorkspaceManager holds no workspace at all
    win.workspace.workspace = None
    win._load_content()
    raw = win.bridge.contractCall("parse", json.dumps({
        "contract": {}, "save": True, "text": "设计一望远镜"}))
    res = json.loads(raw)
    assert res["ok"] is False and "没有当前项目" in res["error"]


def test_contract_call_review_and_prompt(app_env):
    win = app_env
    payload = {"contract": {}, "save": True, "text": "设计一望远镜，观察月球环形山"}
    res = json.loads(win.bridge.contractCall("parse", json.dumps(payload, ensure_ascii=False)))
    c = res["contract"]
    rv = json.loads(win.bridge.contractCall("review", json.dumps({"contract": c})))
    assert rv["ok"] and rv["review"]["verdict"]["label"]
    pr = json.loads(win.bridge.contractCall("prompt", json.dumps(
        {"contract": c, "stage": "verification"})))
    assert pr["ok"] and "Verification" in pr["prompt"]["markdown"]
    # ai parse slot reports unconfigured honestly
    ok, reason = win.ai_parse_requirement("任意文本")
    assert ok is False and "AI 未配置" in reason


def test_legacy_save_requirement_routes_through_v2(app_env):
    win = app_env
    # pre-existing v1 file on disk must be backed up on the first v2 save
    from app import requirement as R1
    v1 = R1.empty_requirement()
    v1["raw_input"] = "旧版本需求"
    v1["structured"] = {"efl_mm": {"value": 10, "unit": "mm", "state": "confirmed"}}
    R1.save_requirement(win.workspace.current_project().path, v1)
    legacy = {
        "schema": "oda.requirement/1",
        "raw_input": "设计一个 50 mm F/5 成像物镜",
        "structured": {"efl_mm": {"value": 50, "unit": "mm", "state": "confirmed"},
                       "f_number": {"value": 5, "unit": "", "state": "extracted"}},
        "hard_constraints": [{"key": "text", "label": "硬约束", "value": "无非球面"}],
    }
    ok, message = win.save_requirement(json.dumps(legacy, ensure_ascii=False))
    assert ok, message
    project = win.workspace.current_project()
    c = DC.load_contract(project.path)
    assert c["schema"] == "oda.requirement/2"
    assert c["parameters"]["efl_mm"]["value"] == 50
    assert c["hard_constraints"][0]["value"] == "无非球面"
    assert (project.path / "requirement.v1.bak.json").exists()
    bak = json.loads((project.path / "requirement.v1.bak.json").read_text(encoding="utf-8"))
    assert bak["raw_input"] == "旧版本需求"          # original file preserved verbatim


def test_mode_switch_via_bridge_does_not_touch_cells(app_env):
    win = app_env
    res = json.loads(win.bridge.contractCall("parse", json.dumps(
        {"contract": {}, "save": True, "text": "设计一内窥镜物镜，观察胃壁。已知 CCD 靶面为 1.2 × 1.2 mm"},
        ensure_ascii=False)))
    c = res["contract"]
    before = json.dumps(c["parameters"], sort_keys=True)
    for mode in ("assignment", "learning", "expert", "guided"):
        r2 = json.loads(win.bridge.contractCall("setMode", json.dumps(
            {"contract": c, "mode": mode, "save": True}, ensure_ascii=False)))
        assert r2["ok"] and r2["contract"]["mode"] == mode
        assert json.dumps(r2["contract"]["parameters"], sort_keys=True) == before
        c = r2["contract"]


def test_cross_project_isolation(app_env):
    win = app_env
    res = json.loads(win.bridge.contractCall("parse", json.dumps(
        {"contract": {}, "save": True, "text": "设计一望远镜，观察月球环形山"},
        ensure_ascii=False)))
    first_project = win.workspace.current_project()
    other = win.workspace.create_project("另一个项目")
    win.workspace.set_current_project(other.project_id)
    win._load_content()
    assert win._payload["requirement"] is None       # no leakage
    raw = win.bridge.contractCall("parse", json.dumps(
        {"contract": {}, "save": True, "text": "设计一个 10× 显微物镜 NA 0.25"},
        ensure_ascii=False))
    assert json.loads(raw)["contract"]["system_class"] == "microscope_objective"
    # first project file untouched
    c1 = DC.load_contract(first_project.path)
    assert c1["system_class"] == "telescope"
    assert c1["parameters"].get("na") is None
