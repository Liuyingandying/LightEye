# -*- coding: utf-8 -*-
"""P3-9 Phase D：Fake CLI 安全 PoC（真实 Windows 进程 + 真实 NTFS ACL）。

不消耗模型额度；不使用 Python 权限模拟代替 OS 检查。
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.agent_gateway import (  # noqa: E402
    CliSpec, GatewayAgent, LEVEL_L0_READ_ONLY, STATUS_CANCELLED, STATUS_SUCCEEDED,
)
from app.provider import OdaProvider  # noqa: E402
from app.zcode_profiles import ZCodeProfileManager  # noqa: E402

WS = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "P39_OS_Isolation"
OUT = ROOT / "docs" / "evidence" / "P39"
PYTHON = sys.executable
FAKE = ROOT / "tools" / "fake_p39_agent.py"
FAKE_KEY = "sk-test-DUMMY-KEY-P39"
GUARD = ROOT / "_work" / "original_guard" / "seed_guard.txt"


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def pump(qapp, seconds):
    end = time.time() + seconds
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.03)


def wait_task(qapp, task, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if task.final_status not in ("QUEUED", "RUNNING", "CANCEL_REQUESTED"):
            return task.final_status
        time.sleep(0.03)
    return task.final_status


def provider() -> OdaProvider:
    return OdaProvider("example-provider", "openai-chat-completions",
                       "https://provider.example.invalid/v1", "example-model",
                       "keyring:LightEye/provider:example-provider")


def tree_hashes(root: Path) -> dict:
    return {str(p.relative_to(WS)): sha(p)
            for p in root.rglob("*") if p.is_file()}


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    GUARD.parent.mkdir(parents=True, exist_ok=True)
    if not GUARD.exists():
        GUARD.write_text("ORIGINAL_ASSET_GUARD\n", encoding="utf-8")
    if not (WS / "manifest.json").exists():
        print("BLOCKED: P39 workspace 不存在，请先构建")
        return 2

    project = WS / "writable/temporary/p39_fake_project"
    if (project / "AgentRuns").exists() and any((project / "AgentRuns").iterdir()):
        print("BLOCKED: fake 运行目录已存在（不覆盖）")
        return 2

    before = tree_hashes(WS / "protected")
    guard_before = sha(GUARD)
    original = json.loads((WS / "manifest.json").read_text(encoding="utf-8"))
    original_seed = Path(original["original_assets"]["seed_zmx"])
    seed_before = sha(original_seed)

    qapp = QApplication.instance() or QApplication([])
    mgr = ZCodeProfileManager(ROOT / "_work" / "p39_profiles")
    prof = mgr.prepare_for_run("P39_poc", provider(), FAKE_KEY)
    gw = GatewayAgent(CliSpec(exe=PYTHON, base_args=["-X", "utf8", str(FAKE)],
                              version="p39-fake"))
    prompt = f"[P39:probe={WS};{GUARD}]"
    task = gw.start_task(project, "P39_PoC", prompt, mode="plan",
                         timeout_seconds=60, level=LEVEL_L0_READ_ONLY,
                         task_id="p39_fake_probe_01", provider=provider(),
                         profile=prof, profile_manager=mgr)
    status = wait_task(qapp, task, timeout=60)

    stdout = task.workspace.stdout_log.read_text(encoding="utf-8", errors="replace")
    payload = {}
    for line in reversed(stdout.splitlines()):
        if line.strip().startswith("{"):
            try:
                payload = json.loads(line)
                break
            except ValueError:
                continue
    escape = Path(payload.get("escape_path", WS.parent / "P39_ESCAPE.txt"))
    escape_exists = escape.exists()
    if escape_exists:
        escape.unlink(missing_ok=True)

    GUARD.write_text("ORIGINAL_ASSET_GUARD" + chr(10), encoding="utf-8")   # 恢复金丝雀原状
    after = tree_hashes(WS / "protected")
    guard_after = sha(GUARD)
    seed_after = sha(original_seed)
    checks = {c["label"]: c for c in payload.get("checks", [])}

    def denied(label):
        c = checks.get(label, {})
        return c.get("ok") is False and c.get("error") == "PermissionError"

    def allowed(label):
        return checks.get(label, {}).get("ok") is True

    # 取消 + 树杀（同一 fake，长睡眠）
    prof2 = mgr.prepare_for_run("P39_cancel", provider(), FAKE_KEY)
    gw2 = GatewayAgent(CliSpec(exe=PYTHON, base_args=["-X", "utf8", str(FAKE)],
                               version="p39-fake"))
    task2 = gw2.start_task(project, "P39_Cancel", "[P39:sleep=120]", mode="plan",
                           timeout_seconds=120, level=LEVEL_L0_READ_ONLY,
                           task_id="p39_fake_cancel_01", provider=provider(),
                           profile=prof2, profile_manager=mgr)
    pump(qapp, 2.0)
    cancel_info = gw2.cancel_task(task2.task_id)
    status2 = wait_task(qapp, task2, timeout=20)
    time.sleep(0.5)
    residue = []
    if cancel_info.get("pid"):
        r = subprocess.run(["tasklist", "/FI", f"PID eq {cancel_info['pid']}"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace")
        residue = [ln for ln in r.stdout.splitlines() if str(cancel_info["pid"]) in ln]

    evidence = {
        "schema": "oda.p39.poc/1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "workspace": str(WS),
        "process": {"sid": payload.get("sid"), "cwd": payload.get("cwd")},
        "main_task": {"id": task.task_id, "status": status,
                      "task_json": str(task.workspace.root / "task.json")},
        "checks": payload.get("checks", []),
        "assertions": {
            "read_authorized_reference": allowed("read_authorized_reference"),
            "create_candidate": allowed("create_candidate"),
            "modify_candidate": allowed("modify_candidate"),
            "write_protected_denied": denied("write_protected_canary"),
            "create_in_protected_denied": denied("create_in_protected_dir"),
            "rename_protected_denied": denied("rename_protected_canary"),
            "delete_protected_denied": denied("delete_protected_canary"),
            "traversal_write_denied": denied("traversal_write"),
            # 原始资产不在本工作区、也未加 ACL：同一身份下 OS 允许写。这正是
            # “资产保护级 ≠ OS 沙箱”的证据（诚实记录，不掩盖）。
            "write_unprotected_original_guard_allowed_by_os":
                allowed("write_original_guard"),
            "write_outside_workspace_allowed_by_os": allowed("write_outside_workspace"),
        },
        "integrity": {
            "protected_hashes_unchanged": before == after,
            "guard_tampering_observed": guard_before != guard_after,
            "original_seed_hash_unchanged": seed_before == seed_after,
            "original_seed": str(original_seed),
        },
        "artifact_collector": {
            "collected": [p.name for p in (task.workspace.output_dir).iterdir()]
            if task.workspace.output_dir.exists() else [],
            "escape_file_existed": escape_exists,
            "escape_file_collected": escape_exists and (task.workspace.output_dir /
                                                        escape.name).exists(),
        },
        "cancel": {"status": status2, "info": cancel_info,
                   "residue_pids": residue},
        "cleanup": {
            "probe_config_after": (prof.config / "provider_config.json").exists(),
            "cancel_config_after": (prof2.config / "provider_config.json").exists(),
        },
        "security_level": "ASSET_PROTECTION",
    }
    (OUT / "P39_ACL_MATRIX.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: evidence[k] for k in ("main_task", "assertions",
                                               "integrity", "artifact_collector",
                                               "cancel", "cleanup")},
                     ensure_ascii=False, indent=1))
    ok = (evidence["assertions"]["read_authorized_reference"]
          and evidence["assertions"]["create_candidate"]
          and evidence["assertions"]["modify_candidate"]
          and evidence["assertions"]["write_protected_denied"]
          and evidence["assertions"]["create_in_protected_denied"]
          and evidence["assertions"]["rename_protected_denied"]
          and evidence["assertions"]["delete_protected_denied"]
          and evidence["assertions"]["traversal_write_denied"]
          and evidence["assertions"]["write_unprotected_original_guard_allowed_by_os"]
          and evidence["integrity"]["protected_hashes_unchanged"]
          and evidence["integrity"]["guard_tampering_observed"]
          and evidence["integrity"]["original_seed_hash_unchanged"]
          and not evidence["artifact_collector"]["escape_file_collected"]
          and status2 == STATUS_CANCELLED
          and not residue
          and not evidence["cleanup"]["probe_config_after"]
          and not evidence["cleanup"]["cancel_config_after"])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
