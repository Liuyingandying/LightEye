# -*- coding: utf-8 -*-
"""Offline tests for ODA 2.0.1: pause/resume, active conversations, isolation.

No real model/Zemax calls: fake_harness_cli handles special prompt tokens.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6.QtCore")
ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "resources" / "copilot"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.agent_gateway import CliSpec  # noqa: E402
from app.harness_service import HarnessService  # noqa: E402

FAKE_CLI = ROOT / "tests" / "fake_harness_cli.py"


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


class _Env:
    def python_exe(self):
        return Path(sys.executable)

    def copilot_root(self):
        return ROOT / "resources" / "copilot"


class _Settings:
    def __init__(self):
        self.data = {"ai.provider": "example-provider", "ai.model": "example-model",
                     "ai.endpoint": "https://example.invalid/api/v3"}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def get_api_key(self):
        return "test-key-not-secret"


def _project(root: Path, pid: str = "proj", name: str = "Test Project"):
    (root / "versions" / "v1").mkdir(parents=True, exist_ok=True)
    (root / "versions" / "v1" / "model.zmx").write_bytes(b"FAKE_SEED_ZMX_BYTES\n")
    (root / "versions" / "v1" / "osd.json").write_text(
        json.dumps({"system": {"system": "microscope_objective"}}), encoding="utf-8")
    (root / "project.json").write_text(json.dumps({
        "project_id": pid, "title": name,
        "versions": [{"version_id": "v1", "label": "v1", "dir": "versions/v1"}],
        "latest": "v1"}), encoding="utf-8")
    (root / "requirement.json").write_text(json.dumps({
        "schema": "oda.requirement/2", "version": 10, "mode": "guided",
        "raw_inputs": [{"text": "设计测试显微物镜"}],
        "system_class": "microscope_objective", "system_type": "显微物镜",
        "parameters": {
            "na": {"value": 0.9, "unit": "", "source": "user_specified",
                   "confirmed": True, "evidence": "test"},
        },
    }, ensure_ascii=False), encoding="utf-8")
    return SimpleNamespace(path=root, project_id=pid, name=name, kind="显微物镜")


def _service(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "la"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "ra"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    for k in ("HOME",):
        monkeypatch.setenv(k, str(tmp_path / "home"))
    spec = CliSpec(exe=sys.executable,
                   base_args=["-X", "utf8", str(FAKE_CLI)],
                   version="fake-harness-201", entry_sha256="f" * 64)
    return HarnessService(_Settings(), _Env(), cli_spec=spec,
                          profile_root=tmp_path / "profiles")


def _pump(seconds: float = 0.05):
    qapp = QApplication.instance()
    end = time.time() + seconds
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.01)


def _wait_status(svc, project, task_id, statuses, timeout=15):
    end = time.time() + timeout
    st = {}
    while time.time() < end:
        QApplication.instance().processEvents()
        st = svc.state(project, task_id)["state"]
        if st.get("status") in statuses:
            return st
        time.sleep(0.03)
    return st


def test_pause_waits_for_active_tool_then_continues_same_session(tmp_path, monkeypatch, qapp):
    project = _project(tmp_path / "p1", "p1", "Pause Project")
    svc = _service(tmp_path, monkeypatch)
    try:
        res = svc.start_task(project, "PAUSE_TEST 暂停安全点测试", "pause")
        assert res["ok"], res
        tid = res["task_id"]
        # Wait until the active tool is visible in state (log polling).
        end = time.time() + 8
        st = {}
        while time.time() < end:
            QApplication.instance().processEvents()
            st = svc.state(project, tid)["state"]
            if "Bash" in (st.get("active_tool_names") or []):
                break
            time.sleep(0.04)
        assert "Bash" in (st.get("active_tool_names") or []), st
        assert st["status"] == "RUNNING"
        # Pause request must wait for the running tool and stay PAUSING.
        paused = svc.pause_task(project, tid)
        assert paused["ok"], paused
        assert paused["state"]["status"] == "PAUSING"
        _pump(0.25)
        mid = svc.state(project, tid)["state"]
        assert mid["status"] == "PAUSING", mid
        assert "Bash" in (mid.get("active_tool_names") or [])
        # After tool completion the backend safely interrupts CLI and pauses.
        done = _wait_status(svc, project, tid, {"PAUSED"}, timeout=12)
        assert done["status"] == "PAUSED", done
        assert done["turns"][-1]["status"] == "PAUSED"
        assert done["session_id"] == "sess_fake_pause_001"
        assert done["pause_reason"] == ""
        # Intermediate ZMX is marked intermediate; no final result yet.
        assert done["artifacts"]["final_zmx"] == ""
        inter = [z for z in done["artifacts"]["zmx"]
                 if z["relative"] == "work/intermediate.zmx"]
        assert inter and inter[0]["role"] == "intermediate"
        assert done["artifacts"]["intermediate_zmx"]
        assert svc.status_summary(project)["status"] == "paused"
        # Continue must reuse the original session/workspace and not redo.
        res2 = svc.continue_task(project, tid)
        assert res2["ok"], res2
        assert res2["queued"] is False
        st2 = _wait_status(svc, project, tid, {"SUCCEEDED"}, timeout=12)
        assert st2["status"] == "SUCCEEDED", st2
        assert len(st2["turns"]) == 2
        assert st2["turns"][1]["kind"] == "resume"
        assert st2["turns"][1]["session_id"] == "sess_fake_pause_001"
        assert "RESUMED" in st2["turns"][1]["response"]
        task_dir = Path(st2["task_dir"])
        disp2 = json.loads((task_dir / "logs" / "dispatch_turn_2.json").read_text(
            encoding="utf-8"))
        assert "--resume" in disp2["argv_public"]
        assert "sess_fake_pause_001" in disp2["argv_public"]
        assert disp2["cwd"] == st2["workspace"]
        assert "--resume" in " ".join(disp2["argv_public"])
        # Final deliverable determined by harness_result.json; other ZMX intermediate.
        assert st2["artifacts"]["final_zmx"].endswith("final_design.zmx")
        roles = {z["relative"]: z["role"] for z in st2["artifacts"]["zmx"]}
        assert roles.get("output/final_design.zmx") == "final"
        assert roles.get("work/intermediate.zmx") == "intermediate"
        assert st2["integrity"]["original_assets_unchanged"] is True
        assert svc.status_summary(project)["status"] == "done"
    finally:
        svc.shutdown()


def test_active_conversation_draft_and_project_isolation(tmp_path, monkeypatch, qapp):
    proj_a = _project(tmp_path / "pa", "pa", "Project A")
    proj_b = _project(tmp_path / "pb", "pb", "Project B")
    svc = _service(tmp_path, monkeypatch)
    try:
        res = svc.start_task(proj_a, "SLOW_TEST background design", "slowA")
        assert res["ok"], res
        tid_a = res["task_id"]
        # Active state belongs only to Project A.
        st_a = svc.active_state(proj_a)
        assert st_a["ok"] and st_a["task_id"] == tid_a
        assert st_a["state"]["status"] == "RUNNING"
        assert svc.active_state(proj_b)["state"] is None
        assert svc.active_state(proj_b)["draft"] == ""
        assert svc.active_state(proj_b)["task_id"] == ""
        # Drafts are project-scoped.
        assert svc.set_draft(proj_a, "A draft")["ok"]
        assert svc.set_draft(proj_b, "B draft")["ok"]
        assert svc.active_state(proj_a)["draft"] == "A draft"
        assert svc.active_state(proj_b)["draft"] == "B draft"
        # Cross-project task access is rejected.
        assert svc.state(proj_b, tid_a)["ok"] is False
        assert svc.stop_task(proj_b, tid_a)["ok"] is False
        assert svc.list_tasks(proj_b) == []
        # Background task completes while project B has been accessed/drafted.
        done = _wait_status(svc, proj_a, tid_a, {"SUCCEEDED"}, timeout=12)
        assert done["status"] == "SUCCEEDED"
        active_a = svc.active_state(proj_a)
        assert active_a["task_id"] == tid_a
        assert active_a["state"]["status"] == "SUCCEEDED"
        assert active_a["state"]["result"]["schema"] == "oda.harness_result/1"
        assert active_a["draft"] == "A draft"
        assert svc.active_state(proj_b)["state"] is None
        assert svc.active_state(proj_b)["draft"] == "B draft"
        # A fresh service instance recovers active session + draft from disk.
        svc2 = _service(tmp_path, monkeypatch)
        try:
            again_a = svc2.active_state(proj_a)
            assert again_a["task_id"] == tid_a
            assert again_a["draft"] == "A draft"
            assert again_a["state"]["status"] == "SUCCEEDED"
            again_b = svc2.active_state(proj_b)
            assert again_b["state"] is None and again_b["draft"] == "B draft"
        finally:
            svc2.shutdown()
    finally:
        svc.shutdown()


def test_new_conversation_and_history_activation(tmp_path, monkeypatch, qapp):
    project = _project(tmp_path / "p", "p", "History Project")
    svc = _service(tmp_path, monkeypatch)
    try:
        r1 = svc.start_task(project, "first quick task", "first")
        assert r1["ok"]
        t1 = r1["task_id"]
        _wait_status(svc, project, t1, {"SUCCEEDED"}, timeout=10)
        rows = svc.list_tasks(project)
        assert len(rows) == 1 and rows[0]["task_id"] == t1 and rows[0]["active"] is True
        assert svc.active_state(project)["task_id"] == t1
        # Starting a new conversation archives active; previous appears in history.
        before = svc._read_active(project)
        assert before["task_id"] == t1
        newc = svc.new_conversation(project)
        assert newc["ok"] and newc["task_id"] == ""
        assert svc.active_state(project)["state"] is None
        rows = svc.list_tasks(project)
        assert len(rows) == 1 and rows[0]["task_id"] == t1 and rows[0]["active"] is False
        # Activating a history task makes it active again; explicit session switch.
        act = svc.activate_task(project, t1)
        assert act["ok"] and act["task_id"] == t1
        assert act["state"]["status"] == "SUCCEEDED"
        rows = svc.list_tasks(project)
        assert rows[0]["task_id"] == t1 and rows[0]["active"] is True
    finally:
        svc.shutdown()


def test_blocker_detection_and_status_preserved(tmp_path, monkeypatch, qapp):
    project = _project(tmp_path / "pb", "pb", "Blocker Project")
    svc = _service(tmp_path, monkeypatch)
    try:
        r = svc.start_task(project, "BLOCKER_TEST wait for OpticStudio", "blocker")
        assert r["ok"]
        tid = r["task_id"]
        end = time.time() + 8
        st = {}
        while time.time() < end:
            QApplication.instance().processEvents()
            st = svc.state(project, tid)["state"]
            if (st.get("blocker") or {}).get("message"):
                break
            time.sleep(0.04)
        assert st["status"] == "RUNNING"
        assert "OpticStudio" in st["blocker"]["message"]
        summary = svc.status_summary(project)
        assert summary["status"] == "blocked"
        assert summary["message"] == "等待外部处理"
        assert "OpticStudio" in summary["blocker"]
        # Stop clears blocker and ends task; progress artifacts remain saved.
        stop = svc.stop_task(project, tid)
        assert stop["ok"]
        stopped = _wait_status(svc, project, tid, {"STOPPED"}, timeout=8)
        assert stopped["status"] == "STOPPED"
        assert stopped["blocker"] == {}
    finally:
        svc.shutdown()


def test_final_zmx_roles_only_from_actual_result(tmp_path, monkeypatch, qapp):
    svc = _service(tmp_path, monkeypatch)
    try:
        ws = tmp_path / "ws"
        (ws / "output").mkdir(parents=True)
        (ws / "work").mkdir(parents=True)
        (ws / "output" / "final_design.zmx").write_text("CANDIDATE\n", encoding="utf-8")
        (ws / "work" / "opt.zmx").write_text("INTERMEDIATE\n", encoding="utf-8")
        task = {"task_id": "t-role", "workspace": str(ws), "protected_assets": []}
        svc._scan_results_sync(task)
        assert task["artifacts"]["final_zmx"] == ""
        roles = {z["relative"]: z["role"] for z in task["artifacts"]["zmx"]}
        assert roles == {"output/final_design.zmx": "intermediate",
                         "work/opt.zmx": "intermediate"}
        assert len(task["artifacts"]["intermediate_zmx"]) == 2
        result = {
            "schema": "oda.harness_result/1", "status": "FAIL",
            "summary": "test", "candidate_zmx": "output/final_design.zmx",
        }
        (ws / "output" / "harness_result.json").write_text(
            json.dumps(result), encoding="utf-8")
        svc._scan_results_sync(task)
        assert task["artifacts"]["final_zmx"].endswith("output\\final_design.zmx") \
            or task["artifacts"]["final_zmx"].endswith("output/final_design.zmx")
        roles = {z["relative"]: z["role"] for z in task["artifacts"]["zmx"]}
        assert roles["output/final_design.zmx"] == "final"
        assert roles["work/opt.zmx"] == "intermediate"
        assert len(task["artifacts"]["intermediate_zmx"]) == 1
    finally:
        svc.shutdown()


def test_ui_bridge_and_status_expose_pause_session_controls():
    bridge = (ROOT / "app" / "bridge.py").read_text(encoding="utf-8")
    for name in ("getActiveHarnessState", "activateHarnessTask",
                 "newHarnessConversation", "setHarnessDraft",
                 "pauseHarnessTask"):
        assert f"def {name}" in bridge
    assert "projectPayloadChanged" in bridge
    window = (ROOT / "app" / "window.py").read_text(encoding="utf-8")
    assert "projectPayloadChanged.emit" in window
    assert "harness_active_state" in window and "pause_harness_task" in window
    assert "status_summary" in window
    js = (ROOT / "resources" / "ui" / "assets" / "app.js").read_text(encoding="utf-8")
    for token in ("chat-pause-btn", "function chatSyncActiveState",
                  "function chatSaveProjectSnapshot", "function chatIntermediateHTML",
                  "window.odaApplyProject", "window.odaPrepareProjectSwitch",
                  "中间设计成果", "chat-blocker", "正在暂停", "已暂停",
                  "pauseHarnessTask(", "getActiveHarnessState(",
                  "newHarnessConversation(", "activateHarnessTask("):
        assert token in js, token
    assert "filter((t) => !t.active && t.task_id !== state.chat.taskId)" in js
    djs = (ROOT / "resources" / "ui" / "assets" / "desktop.js").read_text(encoding="utf-8")
    assert "projectPayloadChanged" in djs and "odaPrepareProjectSwitch" in djs
    sb = (ROOT / "app" / "widgets" / "status_bar.py").read_text(encoding="utf-8")
    for token in ("pausing", "paused", "blocked", "stopped"):
        assert token in sb
    # JS syntax check (same as existing harness test).
    import shutil
    import subprocess
    node = shutil.which("node")
    if node:
        r = subprocess.run([node, "--check", str(ROOT / "resources/ui/assets/app.js")],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-2000:]


def test_status_bar_maps_harness_task_states(qapp):
    from app.widgets.status_bar import AppStatusBar
    bar = AppStatusBar("2.3.0")
    cases = [
        ("running", "运行中"),
        ("pausing", "正在暂停…"),
        ("paused", "已暂停"),
        ("blocked", "等待外部处理"),
        ("stopped", "已停止"),
        ("interrupted", "已中断"),
        ("done", "已完成"),
        ("failed", "失败"),
    ]
    for status, expected in cases:
        bar.update_snapshot({
            "workspace": {}, "project": {}, "zemax": {}, "ai": {},
            "task": {"status": status, "message": expected, "tooltip": "task tooltip"},
        })
        assert bar.task.value.text() == expected, (status, bar.task.value.text())
        assert bar.task.toolTip() == "task tooltip"
    bar.update_snapshot({"workspace": {}, "project": {}, "zemax": {}, "ai": {}, "task": None})
    assert bar.task.value.text() == "空闲"
