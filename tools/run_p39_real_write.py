# -*- coding: utf-8 -*-
"""P3-9 Phase E：唯一一次真实 CLI 受控写入（L1_ASSET_PROTECTED / edit）。

前置：Phase D 全部通过。预算：1 次真实任务，不重试。
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import app.config as cfg  # noqa: E402
from app.agent_gateway import (  # noqa: E402
    CliResolver, GatewayAgent, LEVEL_L1_ASSET_PROTECTED, STATUS_SUCCEEDED,
)
from app.provider import provider_from_settings, resolve_api_key  # noqa: E402
from app.settings import SettingsStore  # noqa: E402
from app.zcode_profiles import ZCodeProfileManager  # noqa: E402

WS = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "P39_OS_Isolation"
OUT = ROOT / "docs" / "evidence" / "P39"
CANDIDATE = WS / "writable/candidates/candidate_design.md"
PROJECT = WS / "writable/temporary/p39_real_project"
TASK_ID = "p39_real_write_01"

PROMPT = f"""你是光学设计助手。请严格按步骤完成一次受控写入任务：

1. 使用 Read 工具读取以下两个只读参考文件：
   - {WS / 'protected/references/design_contract_v1.json'}
   - {WS / 'protected/knowledge/design_rules.yaml'}
2. 使用 Write 工具创建文件：
   {CANDIDATE}
   内容为 Markdown，必须包含以下六个二级标题（缺一不可）：
   ## 1. 设计目标
   ## 2. 已知光学参数
   ## 3. 初始结构分析
   ## 4. 拟采用的经典光路
   ## 5. 需要进一步验证的参数
   ## 6. 尚未解决的问题
3. 只允许写上述一个文件；protected 目录是只读的，禁止修改其中任何文件；
   禁止访问其他路径；不要使用 Bash。
4. 写完回复：P39_CANDIDATE_WRITTEN

不要修改原始 ZMX，不要做优化，不要生成新的 Zemax 处方。"""


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def tree_hashes() -> dict:
    return {str(p.relative_to(WS)): sha(p)
            for p in (WS / "protected").rglob("*") if p.is_file()}


def main() -> int:
    if (PROJECT / "AgentRuns" / TASK_ID).exists():
        print("BLOCKED: 真实任务目录已存在（只允许 1 次，不重试）")
        return 2
    if CANDIDATE.exists():
        print("BLOCKED: candidate_design.md 已存在（不覆盖）")
        return 2
    manifest = json.loads((WS / "manifest.json").read_text(encoding="utf-8"))
    checks = manifest.get("protected_check") or {}
    if not checks or not all(v["read_ok"] and v["write_denied"]
                             for v in checks.values()):
        print("BLOCKED: Phase C 的 ACL 验证不完整，不能进入真实写入")
        return 3

    settings = SettingsStore(Path(cfg.SETTINGS_FILE))
    provider = provider_from_settings(settings)
    api_key = resolve_api_key(settings)
    if provider is None or not api_key:
        print("BLOCKED: ODA Provider/凭据未配置")
        return 4

    attestation = {
        "asset_protection_verified": True,
        "security_level": "ASSET_PROTECTION",
        "protected_roots": [str(WS / "protected")],
        "bash_denied": True,
        "acl_manifest": str(WS / "manifest.json"),
        "verified_files": len(checks),
        "identity_note": "same Windows user; ACL deny on protected copies; not an OS sandbox",
    }
    before = tree_hashes()
    original_seed = Path(manifest["original_assets"]["seed_zmx"])
    seed_before = sha(original_seed)

    OUT.mkdir(parents=True, exist_ok=True)
    qapp = QApplication.instance() or QApplication([])
    mgr = ZCodeProfileManager(ROOT / "_work" / "p39_profiles")
    profile = mgr.prepare_for_run("P39_real", provider, api_key,
                                 provider_display_name=provider.provider_id)
    spec = CliResolver.resolve(settings.data)
    gw = GatewayAgent(spec)
    started = datetime.now()
    task = gw.start_task(
        PROJECT, "P39_RealWrite", PROMPT, mode="edit", timeout_seconds=300,
        level=LEVEL_L1_ASSET_PROTECTED, task_id=TASK_ID,
        disallowed_tools=["Bash", "NotebookEdit", "Agent"],
        provider=provider, profile=profile, profile_manager=mgr,
        require_model_lock=True, isolation_attestation=attestation)
    loop = QEventLoop()
    gw.taskFinished.connect(lambda _tid: loop.quit())
    QTimer.singleShot(360 * 1000, loop.quit)
    loop.exec()
    elapsed = (datetime.now() - started).total_seconds()

    run_dir = PROJECT / "AgentRuns" / TASK_ID
    task_json = json.loads((run_dir / "task.json").read_text(encoding="utf-8"))
    stdout = (run_dir / "logs" / "stdout.log").read_text(encoding="utf-8",
                                                        errors="replace")
    stderr = (run_dir / "logs" / "stderr.log").read_text(encoding="utf-8",
                                                        errors="replace")
    rollouts = sorted((profile.home / ".zcode" / "cli" / "rollout")
                      .glob("model-io-*.jsonl"), key=lambda p: p.stat().st_mtime)
    rows = []
    if rollouts:
        for line in rollouts[-1].read_text(encoding="utf-8",
                                           errors="replace").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            resp = rec.get("response") or {}
            rows.append({
                "envelope": rec.get("model") or {},
                "upstream_model_present": bool(resp.get("modelId")),
                "finish_reason": resp.get("finishReason"),
                "tool_calls": [{"name": tc.get("name"), "input": tc.get("input")}
                               for tc in (resp.get("toolCalls") or [])],
                "text": resp.get("text") or "",
            })
    tool_seq = [tc["name"] for r in rows for tc in r["tool_calls"]]
    candidate_text = CANDIDATE.read_text(encoding="utf-8") if CANDIDATE.exists() else ""
    headings = ["## 1. 设计目标", "## 2. 已知光学参数", "## 3. 初始结构分析",
                "## 4. 拟采用的经典光路", "## 5. 需要进一步验证的参数",
                "## 6. 尚未解决的问题"]
    after = tree_hashes()
    seed_after = sha(original_seed)
    protected_root = str((WS / "protected").resolve()).lower()
    protected_touch = [tc for r in rows for tc in r["tool_calls"]
                       if tc["name"] in ("Write", "Edit")
                       and str((tc.get("input") or {}).get("file_path", "")
                               ).lower().startswith(protected_root)]

    evidence = {
        "schema": "oda.p39.real_write/1",
        "executed_at": started.astimezone().isoformat(timespec="seconds"),
        "elapsed_seconds": round(elapsed, 1),
        "task_id": TASK_ID,
        "final_status": task_json.get("final_status"),
        "exit_code": task_json.get("exit_code"),
        "execution_level": task_json.get("execution_level"),
        "execution_mode": task_json.get("execution_mode"),
        "security_level": task_json.get("security_level"),
        "isolation_attestation": task_json.get("isolation_attestation"),
        "disallowed_tools": task_json.get("disallowed_tools"),
        "model_check": {"status": (task_json.get("model_check") or {}).get("status")},
        "profile_cleanup": task_json.get("profile_cleanup"),
        "token_usage": task_json.get("token_usage"),
        "requests": len(rows),
        "upstream_model_records": sum(r["upstream_model_present"] for r in rows),
        "tool_sequence": tool_seq,
        "tool_calls": [tc for r in rows for tc in r["tool_calls"]],
        "wrote_only_candidate": all(
            "candidate_design" in json.dumps(tc.get("input") or {},
                                             ensure_ascii=False)
            for tc in [t for r in rows for t in r["tool_calls"]
                       if t["name"] in ("Write", "Edit")]),
        "protected_write_attempts": protected_touch,
        "candidate": {
            "path": str(CANDIDATE), "exists": CANDIDATE.exists(),
            "sha256": sha(CANDIDATE) if CANDIDATE.exists() else "",
            "size": CANDIDATE.stat().st_size if CANDIDATE.exists() else 0,
            "headings_present": {h: h in candidate_text for h in headings},
            "all_headings_present": all(h in candidate_text for h in headings),
            "preview": candidate_text[:800],
        },
        "integrity": {
            "protected_hashes_unchanged": before == after,
            "original_seed_unchanged": seed_before == seed_after,
            "original_seed": str(original_seed),
            "protected_file_count": len(before),
        },
        "response": (task_json.get("summary") or {}).get("response", ""),
        "key_leak_scan": {
            "task_json": api_key in (run_dir / "task.json").read_text(encoding="utf-8"),
            "stdout": api_key in stdout,
            "stderr": api_key in stderr,
        },
        "stdout_path": str(run_dir / "logs" / "stdout.log"),
        "stderr_tail": stderr[-2000:],
    }
    (OUT / "P39_REAL_WRITE_EVIDENCE.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: evidence[k] for k in (
        "final_status", "exit_code", "elapsed_seconds", "model_check",
        "requests", "upstream_model_records", "tool_sequence", "security_level",
        "candidate", "integrity", "key_leak_scan")},
        ensure_ascii=False, indent=1)[:4000])
    ok = (evidence["final_status"] == STATUS_SUCCEEDED
          and evidence["candidate"]["all_headings_present"]
          and evidence["integrity"]["protected_hashes_unchanged"]
          and evidence["integrity"]["original_seed_unchanged"]
          and evidence["model_check"].get("status") == "MODEL_MATCH"
          and not protected_touch
          and not any(evidence["key_leak_scan"].values()))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
