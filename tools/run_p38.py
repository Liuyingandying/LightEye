# -*- coding: utf-8 -*-
"""P3-8 真实验收运行器：G0 多轮工具调用 + G1–G3 单次 Canary。

纪律：
* 真实 Provider（ODA 安全存储），不使用 Fake CLI 伪造结果；
* 每次运行前目录必须不存在（禁止覆盖/重试）；
* L0 plan + 固定拒绝清单；只允许 Read；
* 事后续：rollout 工具链、上游模型身份、skills 快照、清理、泄露扫描。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import app.config as cfg  # noqa: E402
from app.agent_gateway import (  # noqa: E402
    CliResolver, GatewayAgent, LEVEL_L0_READ_ONLY, STATUS_FAILED,
    STATUS_SUCCEEDED, build_child_environment,
)
from app.provider import provider_from_settings, resolve_api_key  # noqa: E402
from app.settings import SettingsStore  # noqa: E402
from app.zcode_profiles import MODEL_MATCH, ZCodeProfileManager  # noqa: E402

OUT = ROOT / "docs" / "evidence" / "P38"
PROFILE_ROOT = ROOT / "_work" / "p38_profiles"
RUN_ROOT = ROOT / "_work" / "p38_runs"
INPUT_ROOT = ROOT / "_work" / "p38_inputs"
SKILL_ARENA = ROOT.parent / "context_isolation_lab" / "skill_arena"

GROUPS = {
    "G0": {"skills": None,
           "prompt": ("请只回复：\nP38_CANARY_G0\n\n不要执行工具调用。\n"
                      "不要读取其他文件。\n不要修改任何文件。")},
    "G1": {"skills": SKILL_ARENA / "G1_optiai/run_01/.agents/skills",
           "prompt": ("请只回复：\nP38_CANARY_G1\n\n不要执行工具调用。\n"
                      "不要读取其他文件。\n不要修改任何文件。")},
    "G2": {"skills": SKILL_ARENA / "G2_ai_zemax/run_01/.agents/skills",
           "prompt": ("请只回复：\nP38_CANARY_G2\n\n不要执行工具调用。\n"
                      "不要读取其他文件。\n不要修改任何文件。")},
    "G3": {"skills": SKILL_ARENA / "G3_initial_design/run_01/.agents/skills",
           "prompt": ("请只回复：\nP38_CANARY_G3\n\n不要执行工具调用。\n"
                      "不要读取其他文件。\n不要修改任何文件。")},
}

MULTITURN_PROMPT = """严格按顺序执行以下步骤，不要猜测，不要并行：

1. 使用 Read 工具读取 input/index.txt。
2. 按照 index.txt 中写明的文件名，使用 Read 工具读取 input/ 目录下的该文件。
3. 只输出该文件中包含的唯一标记（MK- 开头的字符串），不要输出任何其他内容。

必须先后执行两次 Read 工具调用；不要使用除 Read 之外的任何工具。"""

MARKER = "MK-7f3a91c2b5e64d08"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_rollout(path: Path) -> dict:
    rows = []
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            resp = rec.get("response") or {}
            rows.append({
                "model_record_present": bool(rec.get("model")),
                "upstream_model_present": bool(resp.get("modelId")),
                "finish_reason": resp.get("finishReason"),
                "tool_calls": [{"name": tc.get("name"),
                                "input": tc.get("input")}
                               for tc in (resp.get("toolCalls") or [])],
                "text": resp.get("text") or "",
                "usage": resp.get("usage") or {},
            })
    reads = [tc for r in rows for tc in r["tool_calls"] if tc["name"] == "Read"]
    return {
        "requests": len(rows),
        "rows": rows,
        "read_calls": len(reads),
        "read_paths": [str((tc.get("input") or {}).get("file_path", "")) for tc in reads],
        "tool_call_sequence": [tc["name"] for r in rows for tc in r["tool_calls"]],
        "final_text": rows[-1]["text"] if rows else "",
        "upstream_model_records": sum(bool(r["upstream_model_present"]) for r in rows),
        "usage_total": {
            "inputTokens": sum(int((r["usage"] or {}).get("inputTokens") or 0) for r in rows),
            "outputTokens": sum(int((r["usage"] or {}).get("outputTokens") or 0) for r in rows),
            "modelRequestCount": len(rows),
        },
    }


def skills_snapshot(profile, cwd: Path) -> dict:
    """`skills list --json`（不建会话、不调用模型）。"""
    spec = CliResolver.resolve({})
    if not spec:
        return {"ok": False, "reason": "CLI 不可用"}
    env = build_child_environment(profile.env_vars())
    for key in ("ZCODE_BUILTIN_PROVIDER_CONFIG_FILE",
                "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE"):
        env.pop(key, None)          # 临时配置已清理；skills list 不需要 provider
    r = subprocess.run([spec.exe, *spec.base_args, "skills", "list", "--json"],
                       cwd=str(cwd), env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    names = []
    if r.returncode == 0:
        try:
            data = json.loads(r.stdout)
            items = data.get("skills") if isinstance(data, dict) else data
            for item in items or []:
                names.append(item.get("name") if isinstance(item, dict) else str(item))
        except ValueError:
            pass
    return {"ok": r.returncode == 0, "returncode": r.returncode,
            "count": len(names), "names": sorted(names),
            "stderr_tail": r.stderr[-500:]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("group", choices=sorted(GROUPS))
    ap.add_argument("--kind", choices=["canary", "multiturn"], default="canary")
    ap.add_argument("--task-id", required=True)
    args = ap.parse_args()
    group, kind = args.group, args.kind

    if group != "G0" and kind == "multiturn":
        print("BLOCKED: 多轮工具验证只用于 G0（其 Canary 由同一次运行承担）")
        return 2
    project_dir = RUN_ROOT / group / "project"
    run_dir = project_dir / "AgentRuns" / args.task_id
    if run_dir.exists():
        print(f"BLOCKED: {run_dir} 已存在（禁止覆盖/重试）")
        return 2

    settings = SettingsStore(Path(cfg.SETTINGS_FILE))
    provider = provider_from_settings(settings)
    api_key = resolve_api_key(settings)
    if provider is None or not api_key:
        print("BLOCKED: ODA Provider/凭据未配置")
        return 3

    OUT.mkdir(parents=True, exist_ok=True)
    manager = ZCodeProfileManager(PROFILE_ROOT)
    profile = manager.prepare_for_run(
        group, provider, api_key, provider_display_name=provider.provider_id)

    prompt = GROUPS[group]["prompt"]
    input_files: list[Path] = []
    if kind == "multiturn":
        prompt = MULTITURN_PROMPT
        INPUT_ROOT.mkdir(parents=True, exist_ok=True)
        index = INPUT_ROOT / "index.txt"
        payload = INPUT_ROOT / "payload.txt"
        index.write_text("payload.txt\n", encoding="utf-8")
        payload.write_text(f"唯一标记：{MARKER}\n", encoding="utf-8")
        input_files = [index, payload]

    skills_src = GROUPS[group]["skills"]
    app = QApplication.instance() or QApplication([])
    spec = CliResolver.resolve(settings.data)
    if not spec:
        print("BLOCKED: CLI 不可用")
        manager.cleanup(group)
        return 4
    gw = GatewayAgent(spec)
    started = datetime.now()
    task = gw.start_task(
        project_dir, f"P38_{group}", prompt, mode="plan", timeout_seconds=300,
        level=LEVEL_L0_READ_ONLY, task_id=args.task_id,
        input_files=input_files, provider=provider, profile=profile,
        profile_manager=manager, require_model_lock=True,
        skills_dir=skills_src,
    )
    loop = QEventLoop()
    gw.taskFinished.connect(lambda _tid: loop.quit())
    QTimer.singleShot(360 * 1000, loop.quit)
    loop.exec()
    elapsed = (datetime.now() - started).total_seconds()

    task_json = json.loads((run_dir / "task.json").read_text(encoding="utf-8"))
    stdout = (run_dir / "logs" / "stdout.log").read_text(
        encoding="utf-8", errors="replace")
    stderr = (run_dir / "logs" / "stderr.log").read_text(
        encoding="utf-8", errors="replace")
    rollout_files = sorted((profile.home / ".zcode" / "cli" / "rollout")
                           .glob("model-io-*.jsonl"), key=lambda p: p.stat().st_mtime)
    rollout = parse_rollout(rollout_files[-1]) if rollout_files else {}
    skills = skills_snapshot(profile, run_dir)

    marker_ok = MARKER in (rollout.get("final_text") or "")
    sequential = (rollout.get("read_calls") == 2
                  and len(rollout.get("tool_call_sequence") or []) == 2)
    paths = [p.replace("\\", "/").lower() for p in rollout.get("read_paths") or []]
    order_ok = sequential and len(paths) == 2 and paths[0].endswith("input/index.txt") \
        and paths[1].endswith("input/payload.txt")

    evidence = {
        "schema": "oda.p38.run/1",
        "group": group,
        "kind": kind,
        "task_id": args.task_id,
        "executed_at": started.astimezone().isoformat(timespec="seconds"),
        "elapsed_seconds": round(elapsed, 1),
        "final_status": task_json.get("final_status"),
        "exit_code": task_json.get("exit_code"),
        "execution_mode": task_json.get("execution_mode"),
        "execution_level": task_json.get("execution_level"),
        "disallowed_tools": task_json.get("disallowed_tools"),
        "provider_configured": bool(task_json.get("provider")),
        "profile_group": task_json.get("profile_group"),
        "profile_paths": profile.to_json(),
        "require_model_lock": task_json.get("require_model_lock"),
        "model_check": {
            "status": (task_json.get("model_check") or {}).get("status"),
            "verified": (task_json.get("model_check") or {}).get("status") == "MODEL_MATCH",
        },
        "child_env_keys": task_json.get("child_env_keys"),
        "skills_staged": task_json.get("skills_staged"),
        "skills_snapshot": skills,
        "token_usage": task_json.get("token_usage"),
        "summary": task_json.get("summary"),
        "profile_cleanup": task_json.get("profile_cleanup"),
        "rollout": rollout,
        "prompt_sha256": sha(prompt),
        "response_text": (task_json.get("summary") or {}).get("response")
                         or (rollout.get("final_text") if rollout else ""),
        "marker": MARKER if kind == "multiturn" else "",
        "marker_found": marker_ok if kind == "multiturn" else None,
        "sequential_two_reads": sequential if kind == "multiturn" else None,
        "read_order_ok": order_ok if kind == "multiturn" else None,
        "key_leak_scan": {
            "task_json": bool(api_key) and api_key in (run_dir / "task.json").read_text(
                encoding="utf-8"),
            "stdout": bool(api_key) and api_key in stdout,
            "stderr": bool(api_key) and api_key in stderr,
        },
        "temp_config_exists_after": (profile.config / "provider_config.json").exists(),
        "task_json_path": str(run_dir / "task.json"),
        "stdout_path": str(run_dir / "logs" / "stdout.log"),
    }
    name = f"run_{group}_{kind}.json"
    (OUT / name).write_text(json.dumps(evidence, ensure_ascii=False, indent=1),
                            encoding="utf-8")
    print(f"{group}/{kind}: {evidence['final_status']} exit={evidence['exit_code']} "
          f"elapsed={evidence['elapsed_seconds']}s")
    print("  model_check:", evidence["model_check"])
    print("  requests:", rollout.get("requests"), "reads:", rollout.get("read_calls"),
          "final:", (rollout.get("final_text") or "")[:60].replace("\n", " "))
    print("  skills loaded:", skills.get("count"), "names:", skills.get("names"))
    print("  cleanup ok:", not evidence["temp_config_exists_after"],
          "| key leak:", evidence["key_leak_scan"])
    ok = evidence["final_status"] == STATUS_SUCCEEDED
    if kind == "multiturn":
        ok = ok and marker_ok and order_ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
