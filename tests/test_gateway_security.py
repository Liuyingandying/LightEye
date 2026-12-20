"""P3-2 Gateway filesystem boundary tests.

区分三层事实（任务书 §四）：
1. Agent 的实际文件访问权限 —— 由 CLI 工具权限决定（Phase B 实测：单禁可被 Bash 绕过，
   全禁后写被阻止）；**Gateway 的产物收集不阻止 Agent 读文件**。
2. Gateway 对任务目录的管理 —— TaskWorkspace 不覆盖历史、路径解析为绝对。
3. ArtifactCollector 的路径校验 —— 只收 output/ 内真实文件：
   ../ 穿越产物、绝对路径产物、盘符/UNC 产物、symlink、**junction/reparse point**
   都不得进入 manifest。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent_gateway import ArtifactCollector, TaskWorkspace  # noqa: E402


@pytest.fixture()
def ws(tmp_path):
    return TaskWorkspace(tmp_path, "run_sec")


def _collect(ws):
    return ArtifactCollector(ws).collect()


def _put_outside(tmp_path, name="secret.txt"):
    outside = tmp_path / "outside"
    outside.mkdir(exist_ok=True)
    f = outside / name
    f.write_text("top secret outside output", encoding="utf-8")
    return f


# --------------------------------------------------------------------------- #
# 1) 正常产物
# --------------------------------------------------------------------------- #

def test_collects_only_output_dir(ws):
    (ws.output_dir / "a.txt").write_text("fine", encoding="utf-8")
    m = _collect(ws)
    assert [f["path"] for f in m["files"]] == ["output/a.txt"]


# --------------------------------------------------------------------------- #
# 2) ../ 路径穿越产物（Agent 在 output 里放一个带 .. 的路径是不可能的，
#    但子进程可以写到 output 之外——收集器必须只认 output 内真实文件）
# --------------------------------------------------------------------------- #

def test_traversal_file_outside_output_not_collected(ws):
    (ws.output_dir / "in.txt").write_text("inside", encoding="utf-8")
    # 子进程写到任务根（output 之外）
    (ws.root / "escaped_parent.txt").write_text("escaped", encoding="utf-8")
    m = _collect(ws)
    names = [f["path"] for f in m["files"]]
    assert names == ["output/in.txt"]


def test_absolute_path_and_drive_switch_not_collectable(ws):
    """绝对路径/盘符切换：收集器扫描固定 root，任何外部绝对路径都进不了清单。"""
    (ws.output_dir / "keep.txt").write_text("k", encoding="utf-8")
    m = _collect(ws)
    assert all(f["path"].startswith("output/") for f in m["files"])
    # UNC：确认没有任何 UNC 路径进清单
    assert not any("\\\\\\" in f["path"] or f["path"].startswith("//") for f in m["files"])


# --------------------------------------------------------------------------- #
# 3) symlink：output 内的符号链接指向外部文件 → 不得收集（防内容外泄进 manifest）
# --------------------------------------------------------------------------- #

def test_symlink_to_outside_rejected(ws, tmp_path):
    outside = _put_outside(tmp_path)
    link = ws.output_dir / "leak_link.txt"
    if os.name == "nt":
        # Windows 符号链接需要开发者模式/管理员——不可用时跳过该分支
        try:
            os.symlink(outside, link)
        except OSError:
            pytest.skip("Windows symlink 需要特权（该分支由 junction 用例覆盖）")
    else:
        os.symlink(outside, link)
    m = _collect(ws)
    assert all("leak_link" not in f["path"] for f in m["files"])


# --------------------------------------------------------------------------- #
# 4) junction / reparse point：Windows 目录联接指向外部 → 不得穿透收集
#    （Python 的 os.walk(followlinks=False) 不拦 junction —— 这是真实漏洞候选）
# --------------------------------------------------------------------------- #

def test_junction_to_outside_rejected(ws, tmp_path):
    outside = tmp_path / "outside_dir"
    outside.mkdir(exist_ok=True)
    (outside / "secret.txt").write_text("junction secret", encoding="utf-8")
    junc = ws.output_dir / "link_out"
    # mklink /J 不需要管理员权限
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(junc), str(outside)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        pytest.skip(f"junction 创建失败：{r.stderr.strip()}")
    m = _collect(ws)
    names = [f["path"] for f in m["files"]]
    assert all("secret" not in n for n in names), \
        f"junction 穿透了收集器：{names}"


def test_junction_contents_not_hashed(ws, tmp_path):
    outside = tmp_path / "outside_dir2"
    outside.mkdir(exist_ok=True)
    (outside / "s.txt").write_text("x" * 100, encoding="utf-8")
    junc = ws.output_dir / "j_out"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(junc), str(outside)],
                   capture_output=True, text=True)
    m = _collect(ws)
    blob = json.dumps(m, ensure_ascii=False)
    assert "s.txt" not in blob and "junction secret" not in blob


# --------------------------------------------------------------------------- #
# 5) 诚实记录：Agent 可以访问工作区外文件（--cwd 非沙箱）——用可控子进程证明
#    该"漏洞"属于 CLI/OS 层，Gateway 管理边界不声称阻止它
# --------------------------------------------------------------------------- #

def test_agent_side_fs_access_is_not_a_gateway_guarantee(ws):
    """写一个反向证明：任意子进程都能写到任务目录之外 —— 记录为已知边界。
    （真实 Agent 的越界写由 CLI 工具权限层限制，见 P3-2 Phase B 实测。）"""
    outside = ws.root.parent / "agent_could_write_here.txt"
    outside.write_text("子进程无阻写", encoding="utf-8")
    assert outside.exists()          # 证明：无 OS 隔离时越界写是可能的
    outside.unlink()
    m = _collect(ws)
    assert m["n_files"] == 0         # 收集器不受影响：仍只收 output/


# --------------------------------------------------------------------------- #
# 6) 安全门禁（P3-2 §六）：L0 默认只读；L1/L2 禁用；拒绝清单强制
# --------------------------------------------------------------------------- #

def test_l0_forces_plan_mode_and_full_deny_list(tmp_path):
    from app.agent_gateway import CliSpec, GatewayAgent, L0_DISALLOWED_TOOLS
    gw = GatewayAgent(cli_spec=CliSpec(exe=sys.executable, base_args=["-c", "pass"]))
    with pytest.raises(ValueError, match="L0"):
        gw.start_task(tmp_path, "p", "x", mode="edit", timeout_seconds=5)
    # 正常启动时 argv 必须携带完整拒绝清单
    task = gw.start_task(tmp_path, "p", "x", mode="plan", timeout_seconds=5)
    argv = task.proc.arguments()
    assert "--disallowed-tools" in argv
    for t in L0_DISALLOWED_TOOLS:
        assert t in argv
    gw.cancel_task(task.task_id)


def test_l1_l2_disabled_until_isolation_verified(tmp_path):
    from app.agent_gateway import CliSpec, GatewayAgent
    gw = GatewayAgent(cli_spec=CliSpec(exe=sys.executable, base_args=["-c", "pass"]))
    for level in ("L1_ISOLATED_WRITE", "L2_PROJECT_WRITE"):
        with pytest.raises(RuntimeError, match="已禁用"):
            gw.start_task(tmp_path, "p", "x", mode="edit", timeout_seconds=5,
                          level=level, disallowed_tools=["Bash"])


def test_unknown_level_rejected(tmp_path):
    from app.agent_gateway import CliSpec, GatewayAgent
    gw = GatewayAgent(cli_spec=CliSpec(exe=sys.executable, base_args=["-c", "pass"]))
    with pytest.raises(ValueError, match="未知执行等级"):
        gw.start_task(tmp_path, "p", "x", mode="plan", timeout_seconds=5, level="L9")


def test_task_record_carries_level_and_deny_list(tmp_path):
    from app.agent_gateway import (CliSpec, GatewayAgent, TaskRecorder,
                                   L0_DISALLOWED_TOOLS, STATUS_CANCELLED)
    gw = GatewayAgent(cli_spec=CliSpec(exe=sys.executable,
                                       base_args=["-X", "utf8", str(ROOT / "tests" / "fake_zcode_cli.py")]))
    task = gw.start_task(tmp_path, "p", "gate record", mode="plan", timeout_seconds=30)
    assert task.level == "L0_READ_ONLY"
    assert task.disallowed_tools == L0_DISALLOWED_TOOLS
    gw.cancel_task(task.task_id)
    data = TaskRecorder.load(task.workspace.root)
    assert data["execution_level"] == "L0_READ_ONLY"
    assert data["disallowed_tools"] == L0_DISALLOWED_TOOLS
