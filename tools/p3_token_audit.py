# -*- coding: utf-8 -*-
"""P3 Token 审计（Phase B）——只读分析 ~/.zcode/cli/rollout 真实记录。

输出 docs/evidence/P3_TOKEN_AUDIT.md 所需的结构化数据（不调用模型）。

关键点（任务书 §B）:
* inputTokens / outputTokens 分开统计；
* cache read / cache write 单独统计；
* 每次请求的工具调用次数、工具定义数量、system 上下文长度；
* 请求之间的 messages 重复（同一上下文被重复提交）检测；
* 是否反复读取同一批文件（toolCalls 的 Read/Glob 参数）；
* AGENTS.md / Skill 标记检测；
* 模型请求数与 Gateway 任务数的对应关系（rollout session ↔ task.json）。

敏感信息：绝不打印 API Key/headers 内容；headers 只统计键名。
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ROLLOUT = Path.home() / ".zcode" / "cli" / "rollout"


def load_records():
    records = []
    for f in sorted(ROLLOUT.glob("model-io-*.jsonl")):
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            records.append(obj)
    return records


def audit(records: list[dict]) -> dict:
    sessions: dict[str, dict] = {}
    for obj in records:
        sid = obj.get("sessionId") or "?"
        sess = sessions.setdefault(sid, {
            "session_id": sid, "requests": [], "total_in": 0, "total_out": 0,
            "total_cache_read": 0, "total_cache_write": 0,
        })
        body = (obj.get("request") or {}).get("body") or {}
        resp = obj.get("response") or {}
        usage = resp.get("usage") or {}
        messages = body.get("messages") or []
        system = body.get("system") or ""
        tools = body.get("tools") or []
        # 上下文哈希：system + messages 的规范化 JSON（同哈希=同一上下文重复提交）
        ctx_blob = json.dumps({"s": system, "m": messages}, ensure_ascii=False,
                              sort_keys=True, default=str)
        re_reads = []
        for tc in resp.get("toolCalls") or []:
            name = tc.get("name") or (tc.get("function") or {}).get("name") or ""
            args = tc.get("arguments") or (tc.get("function") or {}).get("arguments")
            if name in ("Read", "Glob", "Grep"):
                try:
                    a = json.loads(args) if isinstance(args, str) else (args or {})
                except ValueError:
                    a = {}
                re_reads.append({"tool": name, "target": str(a.get("file_path") or a.get("path") or a.get("pattern") or "")[:120]})
        sess["requests"].append({
            "request_id": obj.get("requestId"),
            "started_at": obj.get("startedAt"),
            "duration_ms": obj.get("durationMs"),
            "model": (obj.get("model") or {}).get("modelId"),
            "provider": (obj.get("model") or {}).get("providerId"),
            "input_tokens": usage.get("inputTokens"),
            "output_tokens": usage.get("outputTokens"),
            "cache_read": usage.get("cacheReadTokens"),
            "cache_write": usage.get("cacheWriteTokens"),
            "n_messages": len(messages),
            "system_chars": len(str(system)),
            "n_tool_defs": len(tools),
            "n_tool_calls": len(resp.get("toolCalls") or []),
            "tool_reads": re_reads,
            "context_sha": hashlib.sha256(ctx_blob.encode("utf-8")).hexdigest()[:16],
            "agents_md_in_context": "AGENTS.md" in ctx_blob,
            "skill_markers": sorted(set(re.findall(r"<skill[^>]*name=\"([^\"]+)\"", ctx_blob)))[:10],
            "header_keys": sorted((resp.get("headers") or {}).keys())[:8],
        })
        sess["total_in"] += int(usage.get("inputTokens") or 0)
        sess["total_out"] += int(usage.get("outputTokens") or 0)
        sess["total_cache_read"] += int(usage.get("cacheReadTokens") or 0)
        sess["total_cache_write"] += int(usage.get("cacheWriteTokens") or 0)

    # 重复上下文与重复读取检测（按 session）
    for sess in sessions.values():
        seen: dict[str, int] = {}
        dup = []
        for r in sess["requests"]:
            seen[r["context_sha"]] = seen.get(r["context_sha"], 0) + 1
        sess["duplicate_contexts"] = {k: v for k, v in seen.items() if v > 1}
        targets: dict[str, int] = {}
        for r in sess["requests"]:
            for tr in r["tool_reads"]:
                key = f"{tr['tool']}:{tr['target']}"
                targets[key] = targets.get(key, 0) + 1
        sess["repeated_reads"] = {k: v for k, v in targets.items() if v > 1}
        sess["n_requests"] = len(sess["requests"])
        sess["avg_in"] = round(sess["total_in"] / max(1, sess["n_requests"]))
        sess["cache_ratio"] = round(sess["total_cache_read"] / max(1, sess["total_in"]), 3)
    return sessions


def gateway_tasks() -> list[dict]:
    tasks = []
    for p in REPO.glob("_work/**/AgentRuns/*/task.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        tasks.append({"task_id": d.get("task_id"), "status": d.get("final_status"),
                      "usage": d.get("token_usage"), "cli": d.get("cli_version"),
                      "mode": d.get("execution_mode"), "level": d.get("execution_level")})
    return tasks


def main() -> int:
    records = load_records()
    sessions = audit(records)
    out = {"sessions": sessions, "gateway_tasks": gateway_tasks(),
           "n_rollout_records": len(records)}
    target = REPO / "docs" / "evidence" / "p3_token_audit.json"
    target.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"records: {len(records)} | sessions: {len(sessions)} -> {target}")
    for sid, s in sessions.items():
        print(f"\n[{sid[:24]}] reqs={s['n_requests']} in={s['total_in']:,} out={s['total_out']:,} "
              f"cacheR={s['total_cache_read']:,} cacheW={s['total_cache_write']:,} "
              f"avg_in={s['avg_in']:,} cache_ratio={s['cache_ratio']}")
        for r in s["requests"]:
            print(f"  {r['started_at']} dur={r['duration_ms']}ms in={r['input_tokens']} "
                  f"out={r['output_tokens']} cacheR={r['cache_read']} msgs={r['n_messages']} "
                  f"tools_defs={r['n_tool_defs']} tool_calls={r['n_tool_calls']} "
                  f"sys={r['system_chars']}c ctx={r['context_sha']}")
        if s["duplicate_contexts"]:
            print("  DUPLICATE CONTEXTS:", s["duplicate_contexts"])
        if s["repeated_reads"]:
            print("  REPEATED READS:", s["repeated_reads"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
