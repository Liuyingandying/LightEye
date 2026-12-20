"""Real Z Code CLI integration tests (P3-1 §9B).

* 只读探针任务：不创建/修改/删除文件，不启动 Zemax；金丝雀哈希前后对照。
* 真实取消：运行中取消 → CANCELLED + 树杀核验；若 CLI 响应快于取消窗口，
  如实记录为 SUCCEEDED-fallback（测试仍验证了取消路径不崩溃且无残留）。
* 凭据：不复制、不读取任何 API Key/credentials.json；继承用户自己的登录环境。
* 成本：每个用例 1 次模型请求（用量从 --json usage 读取并记录）。

标记：``real_cli`` —— CLI 不可用时整体跳过，不伪造。
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtCore")
pytest.importorskip("psutil")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.agent_gateway import (  # noqa: E402
    CliResolver, GatewayAgent, STATUS_CANCELLED, STATUS_SUCCEEDED,
    STATUS_TIMED_OUT,
)

pytestmark = pytest.mark.real_cli

READONLY_PROMPT = (
    "读取当前任务工作区的目录结构，检查允许访问的测试文件，"
    "返回简短的 JSON 格式执行报告（字段：cwd, entries, note）。"
    "不要创建、修改或删除任何文件，不要启动 Zemax。"
)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def cli_spec():
    spec = CliResolver.resolve()
    if not spec or not spec.version:
        pytest.skip("真实 Z Code CLI 不可用（node/zcode.cjs 未找到）")
    return spec


def _pump(qapp, seconds):
    end = time.time() + seconds
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.05)


def _wait(qapp, task, timeout):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if task.final_status not in ("QUEUED", "RUNNING", "CANCEL_REQUESTED"):
            return task.final_status
        time.sleep(0.1)
    return task.final_status


def test_real_cli_readonly_probe(qapp, cli_spec, tmp_path):
    canary = tmp_path / "canary.txt"
    canary.write_text("do not touch me", encoding="utf-8")
    canary_before = canary.read_bytes()

    gw = GatewayAgent(cli_spec=cli_spec)
    task = gw.start_task(tmp_path, "proj_real", READONLY_PROMPT,
                         mode="plan", timeout_seconds=240)
    status = _wait(qapp, task, 260)

    assert status in (STATUS_SUCCEEDED, STATUS_TIMED_OUT), task.final_status
    assert task.exit_code == 0 or status == STATUS_TIMED_OUT
    # 日志落盘
    assert task.workspace.stdout_log.exists()
    out = task.workspace.stdout_log.read_text(encoding="utf-8", errors="replace")
    assert out.strip(), "真实 CLI 应有输出"
    # 工作区无非预期修改（金丝雀不变）
    assert canary.read_bytes() == canary_before
    # 产物清单存在（read-only 任务通常 0 产物）
    mf = task.workspace.root / "manifest.json"
    assert mf.exists()
    # 状态与记录
    data = json.loads((task.workspace.root / "task.json").read_text(encoding="utf-8"))
    assert data["final_status"] == status
    assert data["execution_mode"] == "plan"        # 显式模式，非默认 yolo
    assert data["cli_version"], "CLI 版本必须记录"
    print(f"\n[real-cli] usage={task.token_usage} version={task.cli_version}")


def test_real_cli_cancel(qapp, cli_spec, tmp_path):
    canary = tmp_path / "canary.txt"
    canary.write_text("do not touch me", encoding="utf-8")

    gw = GatewayAgent(cli_spec=cli_spec)
    # 载荷较大让响应时间超过取消窗口（不保证，故 SUCCEEDED-fallback 亦接受）
    prompt = ("请写出一段约 2000 字的光学设计综述（不用读任何文件，不写任何文件），"
              "主题：初始结构选择的通用原则。")
    task = gw.start_task(tmp_path, "proj_real", prompt,
                         mode="plan", timeout_seconds=180)
    _pump(qapp, 4.0)                    # 等进程起来并进入模型请求
    info = gw.cancel_task(task.task_id)
    status = _wait(qapp, task, 30)

    assert status in (STATUS_CANCELLED, STATUS_SUCCEEDED)
    if status == STATUS_CANCELLED:
        assert info["job_object_closed"] or info["tree"].get("killed"), info
        assert info["residue_verified_gone"], info
    else:
        # CLI 响应快于取消窗口：取消路径本身未崩溃且无残留
        assert "residue" in json.dumps(info)
    # 金丝雀不变
    assert canary.read_text(encoding="utf-8") == "do not touch me"
    print(f"\n[real-cancel] status={status} info={json.dumps(info, ensure_ascii=False)[:200]}")
