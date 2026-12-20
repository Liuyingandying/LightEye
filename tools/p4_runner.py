# -*- coding: utf-8 -*-
"""Phase 4 单次运行器：一组 × 一轮 = LLM 生成候选 + Zemax 独立测量。

用法：
  python tools/p4_runner.py --group G0 --run run_01 --round 1

纪律：真实 Provider；L1_ASSET_PROTECTED（仅 Read/Write）；严格模型门；
      不覆盖已有候选/分析；Zemax 只读候选副本。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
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

ARENA = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_Optical_Arena"
COPILOT = ROOT / "resources" / "copilot"
ZEMAX_PY = Path(sys.executable)
OUT = ROOT / "docs" / "evidence" / "P4"
SKILLS = {
    "G0": None,
    "G1": ROOT.parent / "context_isolation_lab/skill_arena/G1_optiai/run_01/.agents/skills",
    "G2": ROOT.parent / "context_isolation_lab/skill_arena/G2_ai_zemax/run_01/.agents/skills",
    "G3": ROOT.parent / "context_isolation_lab/skill_arena/G3_initial_design/run_01/.agents/skills",
}


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def prompt_for(group: str, run: str, rnd: int, base: Path) -> str:
    seed = base / "input/seed.zmx"
    contract = base / "input/contract.json"
    cand_dir = base / "candidates"
    n = f"{rnd:03d}"
    cand = cand_dir / f"candidate_{n}.zmx"
    rationale = cand_dir / "design_rationale.md"
    params = cand_dir / "design_parameters.json"
    log = cand_dir / "design_log.md"
    common = f"""你是光学设计助手，参加一次可复现的 Cooke 三片式设计实验。

只读输入（绝对路径）：
- Seed ZMX（UTF-8 副本，只读）：{seed}
- Design Contract（只读）：{contract}

硬约束（来自 contract）：EFL=50 mm，F/#=5，半视场 20°，波长 486/588/656 nm；
不得修改 Seed 原始文件，不得写 protected/ 或 input/。

输出目录（可写）：{cand_dir}
只允许使用 Read 和 Write 两个工具；禁止 Bash/Edit/NotebookEdit/Agent。
"""
    if rnd == 1:
        task = f"""本轮任务（第 1 轮）：
1) 读取 Seed ZMX 与 contract，完成结构分析：
   - 识别现有光学结构（面数、元件数、光阑、玻璃、视场、波长）
   - 分析每片镜片与光阑的作用
   - 分析当前主要像差
   - 判断与设计目标的差距
   - 解释是否需要改变结构
2) 经典光路借鉴：检索/引用相容的经典结构（Cooke 三片式及其变体），
   每条参考必须写明来源、验证等级（skill 文档/公开文献/模型内部知识）与适用条件，
   并指出不能直接照搬的部分。
3) 生成真实候选处方：{cand}
   - 必须是完整、可被 Zemax 解析的 ZMX 文本（纯 ASCII，不要 Markdown 代码块）
   - 以 Seed 为基础，保持面数/光阑结构；最多修改 6 个数值（半径/厚度）
   - 若判断无需改动，可写与 Seed 相同的内容，并在日志中说明
4) 生成说明文件：
   - {rationale}：包含六节（结构分析、经典光路借鉴、设计策略、
     参数选择、预期性能、风险与未解决问题）
   - {params}：JSON，描述面、半径、厚度、玻璃、EFL/F#/视场/波长
   - {log}：记录读取了哪些文件、改了哪些参数、为什么
写完后回复：P4_{group}_{run}_R1_DONE
"""
    else:
        prev = cand_dir / f"candidate_{rnd - 1:03d}.zmx"
        prev_metrics = base / "analyses" / f"round{rnd - 1}" / "metrics_summary.json"
        task = f"""本轮任务（第 {rnd} 轮，改进）：
1) 读取上一版候选：{prev}
2) 读取上一轮 Zemax 独立测量摘要：{prev_metrics}
3) 基于真实测量结果分析主要问题（不要猜测未提供的指标），提出并实施最多 6 处参数调整；
   不得改变 Seed/上一版文件本身。
4) 写出新候选：{cand}（完整 ZMX，纯 ASCII，可被 Zemax 解析）
5) 更新说明文件：{rationale}、{params}、{log}
   - design_log.md 必须记录本轮相对上一版的参数变化与理由
写完后回复：P4_{group}_{run}_R{rnd}_DONE
"""
    return common + "\n" + task + f"""
本次运行标识：group={group} run={run} round={rnd}
"""


def ingest(candidate: Path, group: str, run: str, rnd: int) -> dict:
    project_id = f"P4_{group}_{run}"
    label = f"{run}_r{rnd}"
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    started = time.time()
    r = subprocess.run(
        [str(ZEMAX_PY), "-X", "utf8", "-m", "core.cli", "ingest",
         str(candidate), "--project", project_id, "--label", label,
         "--no-report", "--projects-dir", str(ARENA / "analyses")],
        cwd=str(COPILOT), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=900)
    elapsed = round(time.time() - started, 1)
    versions = sorted((ARENA / "analyses" / project_id / "versions").glob(f"*_{label}"))
    result = {"exit_code": r.returncode, "elapsed_seconds": elapsed,
              "stdout_tail": (r.stdout or "")[-3000:],
              "stderr_tail": (r.stderr or "")[-2000:], "version_dir": ""}
    if r.returncode == 0 and versions:
        src = versions[-1]
        dst = ARENA / group / run / "analyses" / f"round{rnd}"
        if dst.exists():
            raise FileExistsError(dst)
        shutil.copytree(src, dst)
        result["version_dir"] = str(src)
        result["copied_to"] = str(dst)
        result.update(summarize(dst))
    return result


def summarize(vdir: Path) -> dict:
    out = {"metrics": {}, "mtf50": {}, "unknown": []}
    mpath = vdir / "metrics.json"
    if not mpath.exists():
        out["unknown"] = ["metrics.json missing"]
        return out
    m = json.loads(mpath.read_text(encoding="utf-8"))
    fo = m.get("first_order") or {}
    astig = m.get("astigmatism") or []
    dist = [a.get("max_distortion_pct") for a in astig
            if a.get("max_distortion_pct") is not None]
    out["metrics"] = {
        "n_surfaces": m.get("n_surfaces"), "n_elements": m.get("n_elements"),
        "efl_mm": fo.get("efl"), "working_fno": fo.get("working_fno"),
        "total_track_mm": m.get("total_track_mm"),
        "spot_worst_rms_um": m.get("spot_worst_rms_um"),
        "spot_mean_rms_um": m.get("spot_mean_rms_um"),
        "mtf_mid_worst_T": m.get("mtf_mid_worst_T"),
        "distortion_pct": max(dist) if dist else None,
        "wavelengths_nm": m.get("wavelengths_nm"),
        "field_heights": m.get("field_heights"),
        "glasses": m.get("glasses"),
        "zemax_version": m.get("zemax_version"),
    }
    apath = vdir / "analyses.json"
    if apath.exists():
        a = json.loads(apath.read_text(encoding="utf-8"))
        mtf = (a.get("mtf") or {}).get("fields") or []
        # MTF50：每个视场取 >=50 lp/mm 的最低频点，再取全视场最差 T
        worst = None
        for f in mtf:
            freqs = f.get("freq_lpmm") or []
            Ts = f.get("T") or []
            pairs = [(fq, t) for fq, t in zip(freqs, Ts) if fq >= 50]
            if not pairs:
                continue
            fq, t = min(pairs, key=lambda x: x[0])
            if worst is None or t < worst[1]:
                worst = (fq, t, f.get("description"))
        if worst:
            out["mtf50"] = {"freq_lpmm": worst[0], "T": worst[1],
                            "field": worst[2], "scope": "worst over fields"}
        else:
            out["unknown"].append("MTF>=50 lp/mm not available")
    else:
        out["unknown"].append("analyses.json missing")
    jpath = vdir / "metrics_summary.json"
    jpath.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", choices=["G0", "G1", "G2", "G3"], required=True)
    ap.add_argument("--run", required=True)
    ap.add_argument("--round", type=int, choices=[1, 2], required=True)
    ap.add_argument("--task-id", required=True)
    args = ap.parse_args()
    base = ARENA / args.group / args.run
    cand = base / "candidates" / f"candidate_{args.round:03d}.zmx"
    if not base.exists():
        print("BLOCKED: run 目录不存在")
        return 2
    if cand.exists() or (base / "analyses" / f"round{args.round}").exists():
        print("BLOCKED: 本轮产物已存在（不覆盖）")
        return 2
    manifest = json.loads((ARENA / "manifest.json").read_text(encoding="utf-8"))
    if not all(v["write_denied"] for v in manifest["acl_verify"].values()):
        print("BLOCKED: ACL 验证不完整")
        return 3

    settings = SettingsStore(Path(cfg.SETTINGS_FILE))
    provider = provider_from_settings(settings)
    api_key = resolve_api_key(settings)
    if provider is None or not api_key:
        print("BLOCKED: Provider/凭据未配置")
        return 4

    attestation = {
        "asset_protection_verified": True, "security_level": "ASSET_PROTECTION",
        "protected_roots": [str(ARENA / "seed"), str(ARENA / "contract"),
                            str(base / "input")],
        "bash_denied": True, "acl_manifest": str(ARENA / "manifest.json"),
        "identity_note": "same Windows user; ACL on seed/contract/input; not an OS sandbox",
    }
    prompt = prompt_for(args.group, args.run, args.round, base)
    project = base / "logs" / f"project_r{args.round}"
    if (project / "AgentRuns" / args.task_id).exists():
        print("BLOCKED: 任务目录已存在")
        return 2

    OUT.mkdir(parents=True, exist_ok=True)
    qapp = QApplication.instance() or QApplication([])
    mgr = ZCodeProfileManager(ROOT / "_work" / "p4_profiles")
    profile = mgr.prepare_for_run(args.group, provider, api_key,
                                 provider_display_name=provider.provider_id)
    spec = CliResolver.resolve(settings.data)
    gw = GatewayAgent(spec)
    started = datetime.now()
    task = gw.start_task(
        project, f"P4_{args.group}_{args.run}_r{args.round}", prompt,
        mode="edit", timeout_seconds=900, level=LEVEL_L1_ASSET_PROTECTED,
        task_id=args.task_id, disallowed_tools=["Bash", "Edit", "NotebookEdit", "Agent"],
        provider=provider, profile=profile, profile_manager=mgr,
        require_model_lock=True, isolation_attestation=attestation,
        skills_dir=SKILLS[args.group])
    loop = QEventLoop()
    gw.taskFinished.connect(lambda _tid: loop.quit())
    QTimer.singleShot(960 * 1000, loop.quit)
    loop.exec()
    elapsed = (datetime.now() - started).total_seconds()

    run_dir = project / "AgentRuns" / args.task_id
    task_json = json.loads((run_dir / "task.json").read_text(encoding="utf-8"))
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
            rows.append({"envelope": rec.get("model") or {},
                         "upstream_model_present": bool(resp.get("modelId")),
                         "tool_calls": [{"name": t.get("name"),
                                         "input": t.get("input")}
                                        for t in (resp.get("toolCalls") or [])],
                         "finish": resp.get("finishReason")})
    zemax = {}
    if task_json.get("final_status") == STATUS_SUCCEEDED and cand.exists():
        try:
            zemax = ingest(cand, args.group, args.run, args.round)
        except Exception as exc:  # noqa: BLE001
            zemax = {"error": f"{type(exc).__name__}: {exc}", "exit_code": None}

    evidence = {
        "schema": "oda.phase4.run/1",
        "group": args.group, "run": args.run, "round": args.round,
        "task_id": args.task_id,
        "started_at": started.astimezone().isoformat(timespec="seconds"),
        "elapsed_agent_s": round(elapsed, 1),
        "final_status": task_json.get("final_status"),
        "exit_code": task_json.get("exit_code"),
        "security_level": task_json.get("security_level"),
        "disallowed_tools": task_json.get("disallowed_tools"),
        "model_check": {
            "status": (task_json.get("model_check") or {}).get("status"),
            "verified": (task_json.get("model_check") or {}).get("status") == "MODEL_MATCH",
        },
        "upstream_model_records": sum(bool(r["upstream_model_present"]) for r in rows),
        "requests": len(rows),
        "tool_sequence": [t["name"] for r in rows for t in r["tool_calls"]],
        "token_usage": task_json.get("token_usage"),
        "skills_staged": task_json.get("skills_staged"),
        "profile_cleanup": task_json.get("profile_cleanup"),
        "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        "files": {
            "candidate": str(cand), "candidate_exists": cand.exists(),
            "candidate_sha256": sha(cand) if cand.exists() else "",
            "rationale": str(base / "candidates/design_rationale.md"),
            "params": str(base / "candidates/design_parameters.json"),
            "log": str(base / "candidates/design_log.md"),
            "rationale_exists": (base / "candidates/design_rationale.md").exists(),
            "params_exists": (base / "candidates/design_parameters.json").exists(),
            "log_exists": (base / "candidates/design_log.md").exists(),
        },
        "zemax": zemax,
        "protected_unchanged": {
            "seed_sha256": sha(ARENA / "seed/seed_cooke_optimized.zmx"),
            "input_seed_sha256": sha(base / "input/seed.zmx"),
        },
        "key_leak_scan": {
            "task_json": api_key in (run_dir / "task.json").read_text(encoding="utf-8"),
            "stdout": api_key in (run_dir / "logs/stdout.log").read_text(
                encoding="utf-8", errors="replace"),
        },
    }
    name = f"run_{args.group}_{args.run}_r{args.round}.json"
    (OUT / name).write_text(json.dumps(evidence, ensure_ascii=False, indent=1),
                            encoding="utf-8")
    print(json.dumps({k: evidence[k] for k in (
        "group", "run", "round", "final_status", "elapsed_agent_s", "requests",
        "model_check", "files", "zemax")}, ensure_ascii=False, indent=1)[:5000])
    return 0 if evidence["final_status"] == STATUS_SUCCEEDED else 1


if __name__ == "__main__":
    sys.exit(main())
