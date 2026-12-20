"""Agent Gateway tests — Fake CLI scenarios (taskbook §9A).

These tests validate the Gateway's process management with a locally
controlled fake CLI.  They do NOT impersonate real Z Code tests — real-CLI
integration lives in ``test_agent_gateway_real.py``.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtCore")
pytest.importorskip("psutil")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.agent_gateway import (  # noqa: E402
    ArtifactCollector, CliSpec, GatewayAgent, STATUS_CANCELLED, STATUS_FAILED,
    STATUS_RUNNING, STATUS_SUCCEEDED, STATUS_TIMED_OUT, TaskRecorder,
    kill_process_tree,
)

FAKE_CLI = ROOT / "tests" / "fake_zcode_cli.py"
PYTHON = sys.executable


@pytest.fixture(scope="module")
def qapp():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def spec():
    return CliSpec(exe=PYTHON, base_args=["-X", "utf8", str(FAKE_CLI)],
                   version="fake-1.0", entry_sha256="f" * 64, resolved_from="tests")


def pump(qapp, seconds: float):
    """Run the Qt event loop for a wall-clock duration."""
    end = time.time() + seconds
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.03)


def wait_terminal(qapp, task, timeout=30.0):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if task.final_status not in ("QUEUED", "RUNNING", "CANCEL_REQUESTED"):
            return task.final_status
        time.sleep(0.03)
    return task.final_status


@pytest.fixture()
def gw(qapp, spec, tmp_path):
    return GatewayAgent(cli_spec=spec, max_prompt_chars=5000)


def test_normal_exit_success(gw, qapp, tmp_path):
    task = gw.start_task(tmp_path, "p1", "hello [FAKE:write=art.txt]", mode="plan",
                         timeout_seconds=60)
    status = wait_terminal(qapp, task)
    assert status == STATUS_SUCCEEDED
    assert task.exit_code == 0
    assert (task.workspace.root / "logs" / "stdout.log").exists()
    manifest = json.loads((task.workspace.root / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["n_files"] == 1
    assert manifest["files"][0]["sha256"]


def test_nonzero_exit_maps_to_failed(gw, qapp, tmp_path):
    task = gw.start_task(tmp_path, "p1", "[FAKE:exit=3] boom", mode="plan",
                         timeout_seconds=60)
    assert wait_terminal(qapp, task) == STATUS_FAILED
    assert task.exit_code == 3


def test_timeout_kills_and_marks(gw, qapp, tmp_path):
    task = gw.start_task(tmp_path, "p1", "[FAKE:sleep=30]", mode="plan",
                         timeout_seconds=2)
    assert wait_terminal(qapp, task, timeout=20) == STATUS_TIMED_OUT
    assert task.timeout_seconds == 2
    # 不自动重试
    assert task.executions == 1


def test_cancel_kills_tree_and_verifies_residue(gw, qapp, tmp_path):
    task = gw.start_task(tmp_path, "p1", "[FAKE:child] long-running", mode="plan",
                         timeout_seconds=120)
    pump(qapp, 1.5)                      # 等子进程起来（CI 负载下需更长）
    info = gw.cancel_task(task.task_id)
    assert wait_terminal(qapp, task, timeout=15) == STATUS_CANCELLED
    assert info["job_object_closed"] or info["tree"].get("killed")
    assert info["residue_verified_gone"] is True, info
    # 残留核验：不再存在我们的 fake cli 进程
    time.sleep(0.5)
    import psutil
    fake_running = [p for p in psutil.process_iter(["cmdline"])
                    if any("fake_zcode_cli" in str(a) for a in (p.info["cmdline"] or []))]
    assert not fake_running, fake_running


def test_cancelled_is_terminal(gw, qapp, tmp_path):
    task = gw.start_task(tmp_path, "p1", "[FAKE:sleep=20]", mode="plan",
                         timeout_seconds=60)
    pump(qapp, 0.4)
    gw.cancel_task(task.task_id)
    assert wait_terminal(qapp, task) == STATUS_CANCELLED
    with pytest.raises(RuntimeError, match="终态不可覆盖"):
        task.transition(STATUS_SUCCEEDED, "should be rejected")


def test_stdout_stderr_logged(gw, qapp, tmp_path):
    task = gw.start_task(tmp_path, "p1", "[FAKE:exit=1] with [FAKE:write=a.txt]",
                         mode="plan", timeout_seconds=30)
    assert wait_terminal(qapp, task) == STATUS_FAILED
    out = (task.workspace.stdout_log).read_text(encoding="utf-8", errors="replace")
    assert "[fake-cli]" in out and "sessionId" in out     # 原始输出保留


def test_artifact_collector_hashes_and_rejects_escape(gw, qapp, tmp_path):
    task = gw.start_task(tmp_path, "p1", "[FAKE:write=ok.txt] [FAKE:escape]",
                         mode="plan", timeout_seconds=30)
    assert wait_terminal(qapp, task) == STATUS_SUCCEEDED
    manifest = ArtifactCollector(task.workspace).collect()
    names = [f["path"] for f in manifest["files"]]
    assert any(n.endswith("ok.txt") for n in names)
    assert not any("ESCAPED" in n for n in names)        # 越界产物被拒绝
    # 越界检查：manifest 只包含 output/ 内文件
    assert all(n.startswith("output/") for n in names)


def test_task_json_and_history_recorded(gw, qapp, tmp_path):
    task = gw.start_task(tmp_path, "p1", "record me", mode="plan", timeout_seconds=30)
    assert wait_terminal(qapp, task) == STATUS_SUCCEEDED
    data = TaskRecorder.load(task.workspace.root)
    assert data["schema"] == "oda.agenttask/1"
    assert data["final_status"] == STATUS_SUCCEEDED
    statuses = [h["status"] for h in data["history"]]
    assert statuses[0] == "QUEUED" and "RUNNING" in statuses
    assert data["execution_mode"] == "plan"
    assert data["prompt_sha256"]


def test_token_usage_reported_when_available(gw, qapp, tmp_path):
    task = gw.start_task(tmp_path, "p1", "usage test", mode="plan", timeout_seconds=30)
    assert wait_terminal(qapp, task) == STATUS_SUCCEEDED
    assert task.token_usage["status"] == "reported"
    assert task.token_usage["totalTokens"] == 33


def test_no_auto_retry_on_failure(gw, qapp, tmp_path):
    task = gw.start_task(tmp_path, "p1", "[FAKE:exit=2] no retry", mode="plan",
                         timeout_seconds=30, retry_limit=0)
    assert wait_terminal(qapp, task) == STATUS_FAILED
    assert task.executions == 1                          # 无自动重试
    assert task.retry_limit == 0


def test_oversized_prompt_rejected(gw, tmp_path):
    with pytest.raises(ValueError, match="超长"):
        gw.start_task(tmp_path, "p1", "x" * 6000, mode="plan", timeout_seconds=10)


def test_mode_must_be_explicit_and_valid(gw, tmp_path):
    with pytest.raises(ValueError):
        gw.start_task(tmp_path, "p1", "x", mode="sudo", timeout_seconds=10)


def test_interrupted_recovery(tmp_path):
    """异常退出恢复：RUNNING 状态但进程已死 → INTERRUPTED。"""
    # 构造一个伪造的 RUNNING 任务目录
    run = tmp_path / "AgentRuns" / "run_dead"
    (run / "logs").mkdir(parents=True)
    data = {"schema": "oda.agenttask/1", "task_id": "run_dead",
            "final_status": "RUNNING",
            "history": [{"time": "t", "status": "RUNNING", "detail": "started pid=999999999"}]}
    (run / "task.json").write_text(json.dumps(data), encoding="utf-8")
    gw = GatewayAgent(cli_spec=CliSpec(exe=PYTHON, base_args=[str(FAKE_CLI)]))
    recovered = gw.recover_orphans(tmp_path)
    assert "run_dead" in recovered
    after = TaskRecorder.load(run)
    assert after["final_status"] == "INTERRUPTED"


def test_workspace_never_overwritten(gw, tmp_path):
    from app.agent_gateway import TaskWorkspace
    ws = TaskWorkspace(tmp_path, "run_fixed")
    with pytest.raises(FileExistsError):
        TaskWorkspace(tmp_path, "run_fixed")
    assert (ws.root / "input").exists() and (ws.root / "output").exists()
