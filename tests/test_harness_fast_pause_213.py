# -*- coding: utf-8 -*-
"""Offline tests for ODA 2.1.3: native app-server fast pause / resume.

Uses ``tests/fake_app_server.py`` (same NDJSON protocol as Z Code 0.18) so no
real model or OpticStudio is touched.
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

FAKE_APP_SERVER = ROOT / "tests" / "fake_app_server.py"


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


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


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
        "raw_inputs": [{"text": "设计测试物镜"}],
        "system_class": "microscope_objective", "system_type": "显微物镜",
        "parameters": {"na": {"value": 0.9, "unit": "", "source": "user_specified",
                              "confirmed": True, "evidence": "test"}},
    }, ensure_ascii=False), encoding="utf-8")
    return SimpleNamespace(path=root, project_id=pid, name=name, kind="显微物镜")


def _service(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "la"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "ra"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    spec = CliSpec(exe=sys.executable,
                   base_args=["-X", "utf8", str(FAKE_APP_SERVER)],
                   version="fake-protocol-018", entry_sha256="f" * 64,
                   resolved_from=str(FAKE_APP_SERVER), supports_protocol=True)
    return HarnessService(_Settings(), _Env(), cli_spec=spec,
                          profile_root=tmp_path / "profiles")


def _pump(seconds: float = 0.05):
    qapp = QApplication.instance()
    end = time.time() + seconds
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.01)


def _wait(pred, timeout=10.0, step=0.02):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        QApplication.instance().processEvents()
        last = pred()
        if last:
            return last
        time.sleep(step)
    return last


def _state(svc, project, tid):
    QApplication.instance().processEvents()
    return svc.state(project, tid)["state"]


def _wait_status(svc, project, tid, statuses, timeout=10.0):
    box = {}

    def _check():
        st = _state(svc, project, tid)
        if st.get("status") in statuses:
            box["st"] = st
            return True
        return False

    _wait(_check, timeout=timeout)
    return box.get("st") or _state(svc, project, tid)


def _methods(task_dir: Path):
    p = Path(task_dir) / "workspace" / "logs" / "fake_methods.jsonl"
    rows = []
    if p.exists():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def test_protocol_fast_pause_during_model_inference_and_same_session_resume(
        tmp_path, monkeypatch, qapp):
    project = _project(tmp_path / "p1", "p1", "Fast Pause Project")
    svc = _service(tmp_path, monkeypatch)
    try:
        res = svc.start_task(project, "MODEL_SLOW_TEST 长模型推理暂停测试", "model-pause")
        assert res["ok"], res
        tid = res["task_id"]
        assert res["state"]["status"] == "RUNNING"
        # Wait until the fake model is genuinely streaming + session is known.
        def _streaming():
            st = _state(svc, project, tid)
            return ("chunk-" in (st.get("live_text") or "")
                    and st.get("session_id") == "sess_fake_proto_001")
        assert _wait(_streaming, timeout=8), _state(svc, project, tid)
        t0 = time.monotonic()
        paused = svc.pause_task(project, tid)
        assert paused["ok"], paused
        assert paused["state"]["status"] == "PAUSING"
        done = _wait_status(svc, project, tid, {"PAUSED"}, timeout=3.0)
        dt = time.monotonic() - t0
        assert done["status"] == "PAUSED", done
        assert dt < 2.0, f"pause took {dt:.2f}s (must not wait for model completion)"
        assert done["pause_reason"] == ""
        assert done["active_tool_names"] == []
        assert done["turns"][-1]["status"] == "PAUSED"
        assert done["session_id"] == "sess_fake_proto_001"
        # The resident app-server is kept alive for an instant same-session continue.
        assert tid in svc._proto
        assert svc._proto[tid]["server"].is_running
        # Continue must reuse the SAME session without create/resume or redoing work.
        r2 = svc.continue_task(project, tid)
        assert r2["ok"], r2
        st2 = _wait_status(svc, project, tid, {"SUCCEEDED"}, timeout=8.0)
        assert st2["status"] == "SUCCEEDED", st2
        assert len(st2["turns"]) == 2
        assert st2["turns"][1]["kind"] == "resume"
        assert st2["turns"][1]["session_id"] == "sess_fake_proto_001"
        assert "RESUMED" in st2["turns"][1]["response"]
        rows = _methods(Path(st2["task_dir"]))
        methods = [r["method"] for r in rows]
        assert "session/stop" in methods
        assert methods.count("session/send") == 2
        assert methods.count("session/create") == 1
        assert methods.count("session/resume") == 0
        disp2 = json.loads((Path(st2["task_dir"]) / "logs" /
                            "dispatch_turn_2.json").read_text(encoding="utf-8"))
        assert disp2["transport"] == "zcode_app_server"
        assert disp2["resume_session_id"] == "sess_fake_proto_001"
        assert st2["artifacts"]["final_zmx"].endswith("final_design.zmx")
    finally:
        svc.shutdown()


def test_protocol_fast_pause_during_script_execution_kills_tool_child(
        tmp_path, monkeypatch, qapp):
    import psutil
    project = _project(tmp_path / "p2", "p2", "Tool Pause Project")
    svc = _service(tmp_path, monkeypatch)
    try:
        res = svc.start_task(project, "TOOL_SLOW_TEST 普通脚本执行暂停测试", "tool-pause")
        assert res["ok"], res
        tid = res["task_id"]
        marker = Path(res["state"]["workspace"]) / "work" / "child.pid"

        def _tool_running():
            st = _state(svc, project, tid)
            return marker.exists() and "Bash" in (st.get("active_tool_names") or [])

        assert _wait(_tool_running, timeout=8), _state(svc, project, tid)
        child_pid = int(marker.read_text(encoding="utf-8").strip())
        assert psutil.pid_exists(child_pid)
        t0 = time.monotonic()
        paused = svc.pause_task(project, tid)
        assert paused["ok"], paused
        done = _wait_status(svc, project, tid, {"PAUSED"}, timeout=3.0)
        dt = time.monotonic() - t0
        assert done["status"] == "PAUSED", done
        assert dt < 2.0, f"tool pause took {dt:.2f}s"
        # Tool process is really gone; pause did not wait 60 seconds for it.
        gone = _wait(lambda: not psutil.pid_exists(child_pid), timeout=1.5)
        assert gone, f"tool child pid {child_pid} still alive after pause"
        assert done["active_tool_names"] == []
        assert done["integrity"]["original_assets_unchanged"] is True
        r2 = svc.continue_task(project, tid)
        assert r2["ok"], r2
        st2 = _wait_status(svc, project, tid, {"SUCCEEDED"}, timeout=8.0)
        assert st2["status"] == "SUCCEEDED", st2
        assert "RESUMED" in st2["turns"][1]["response"]
    finally:
        svc.shutdown()


def test_protocol_resume_after_restart_uses_session_resume(
        tmp_path, monkeypatch, qapp):
    project = _project(tmp_path / "p3", "p3", "Restart Resume Project")
    svc = _service(tmp_path, monkeypatch)
    tid = ""
    try:
        res = svc.start_task(project, "TOOL_SLOW_TEST 重启后恢复测试", "restart")
        assert res["ok"], res
        tid = res["task_id"]
        marker = Path(res["state"]["workspace"]) / "work" / "child.pid"
        assert _wait(lambda: marker.exists(), timeout=8)
        assert svc.pause_task(project, tid)["ok"]
        done = _wait_status(svc, project, tid, {"PAUSED"}, timeout=3.0)
        assert done["status"] == "PAUSED", done
    finally:
        svc.shutdown()
    # App restart: new service loads the paused task from disk.  Native session
    # is resumed through session/resume (fake accepts sess_fake_proto_001).
    svc2 = _service(tmp_path, monkeypatch)
    try:
        st = _state(svc2, project, tid)
        assert st["status"] == "PAUSED"
        r = svc2.continue_task(project, tid)
        assert r["ok"], r
        st2 = _wait_status(svc2, project, tid, {"SUCCEEDED"}, timeout=8.0)
        assert st2["status"] == "SUCCEEDED", st2
        assert st2["session_id"] == "sess_fake_proto_001"
        assert len(st2["turns"]) == 2
        rows = _methods(Path(st2["task_dir"]))
        assert any(r["method"] == "session/resume" for r in rows)
        # The fake emits RESUMED only after a successful session/resume.
        assert "RESUMED" in st2["turns"][1]["response"]
    finally:
        svc2.shutdown()


def test_protocol_stuck_native_stop_watchdog_forces_pause_and_keeps_resumable(
        tmp_path, monkeypatch, qapp):
    project = _project(tmp_path / "p4", "p4", "Watchdog Pause Project")
    svc = _service(tmp_path, monkeypatch)
    try:
        res = svc.start_task(project, "STUCK_STOP_TEST 卡死兜底测试", "stuck")
        assert res["ok"], res
        tid = res["task_id"]
        assert _wait(lambda: any(r["method"] == "session/send"
                                 for r in _methods(Path(res["state"]["task_dir"]))),
                     timeout=8)
        _pump(0.15)
        t0 = time.monotonic()
        assert svc.pause_task(project, tid)["ok"]
        done = _wait_status(svc, project, tid, {"PAUSED"}, timeout=5.0)
        dt = time.monotonic() - t0
        assert done["status"] == "PAUSED", done
        assert 2.0 <= dt <= 4.5, f"watchdog pause took {dt:.2f}s"
        assert done["session_id"] == "sess_fake_proto_001"
        assert tid not in svc._proto
        # Continue after forced fallback: same session resumed in a new server.
        r = svc.continue_task(project, tid)
        assert r["ok"], r
        st2 = _wait_status(svc, project, tid, {"SUCCEEDED"}, timeout=8.0)
        assert st2["status"] == "SUCCEEDED", st2
        assert st2["session_id"] == "sess_fake_proto_001"
        assert "RESUMED" in st2["turns"][1]["response"]
    finally:
        svc.shutdown()


def test_protocol_pause_writes_cancel_flag_and_atomic_worker_save():
    sys.path.insert(0, str(ROOT / "resources" / "copilot"))
    from core import zos_session
    # Source check for the cooperative pause flag and atomic-safe save helper.
    worker = (ROOT / "tools" / "sequential_opt_worker.py").read_text(encoding="utf-8")
    assert "ODA_PAUSE_FLAG" in worker and "PausedByUser" in worker
    assert "before final save" in worker
    src = Path(zos_session.__file__).read_text(encoding="utf-8")
    assert "os.replace(part, dest_path)" in src
    svc_src = (ROOT / "app" / "harness_service.py").read_text(encoding="utf-8")
    for token in ("session/stop", "session/subscribe", "ZCodeAppServer",
                  "ODA_PAUSE_FLAG", "pause.flag"):
        assert token in svc_src, token
