# -*- coding: utf-8 -*-
"""P4-R6 收尾：候选决策（与 iter3 基线比较）+ 证据归档。"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.optimization_supervisor import OptimizationSupervisor  # noqa: E402

R5 = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_R5" / "run_02"
R6 = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_R6" / "run_01"
WORK = ROOT / "_work"
EVID = ROOT / "docs/evidence/P4_R6"


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main() -> int:
    EVID.mkdir(parents=True, exist_ok=True)
    # 基线 iter3 的统一结果（复用 R5 真实测量，不重复采集）
    base_src = R5 / "evaluations/iter3_balanced"
    base_dst = R6 / "evaluations/iter3_balanced"
    if not base_dst.exists():
        shutil.copytree(base_src, base_dst)
    base_u = json.loads((base_dst / "unified.json").read_text(encoding="utf-8"))
    cand_u = json.loads((R6 / "evaluations/candidate_r6/unified.json").read_text(encoding="utf-8"))
    dec = OptimizationSupervisor.decide(
        {"unified": cand_u}, base_u["metrics"], base_u["metrics"],
        recovery_only=False)
    dec["baseline_is"] = "iter3_balanced"
    dec["candidate_is"] = "candidate_r6 (LLM strategy)"
    if dec["decision"] == "REJECT":
        dec["reason"] = ("候选退回 Seed 水平：MTF −25.9%、畸变 +875%（相对 iter3），"
                         "保留 iter3_balanced")
    p = R6 / "reports/decision_candidate_r6.json"
    if p.exists():
        raise SystemExit(f"BLOCKED: 决策已存在 {p}")
    p.write_text(json.dumps({"schema": "oda.p4r6.decision/1",
                             "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                             "decision": dec}, ensure_ascii=False, indent=1),
                 encoding="utf-8")
    # 候选与策略归档
    shutil.copy2(WORK / "opt/candidate_r6.zmx", R6 / "candidates/candidate_r6.zmx")
    shutil.copy2(WORK / "llm/strategy.json", R6 / "reports/llm_strategy.json")
    shutil.copy2(WORK / "llm/request.json", R6 / "reports/llm_request.json")
    shutil.copy2(WORK / "opt/candidate_r6_report.json", R6 / "reports/optimizer_candidate_r6.json")
    # 证据副本
    (EVID / "artifacts").mkdir(exist_ok=True)
    for name in ("candidate_r6.zmx",):
        shutil.copy2(R6 / "candidates" / name, EVID / "artifacts" / name)
    for name in ("llm_strategy.json", "llm_request.json",
                 "optimizer_candidate_r6.json", "decision_candidate_r6.json"):
        shutil.copy2(R6 / "reports" / name, EVID / "artifacts" / name)
    for tag in ("iter3_balanced", "candidate_r6"):
        src = R6 / "evaluations" / tag / "unified.json"
        shutil.copy2(src, EVID / f"unified_{tag}.json")
    # summary
    def metrics(u):
        return {k: u["metrics"][k]["value"] for k in (
            "rms_worst_um", "mtf50_T_worst", "distortion_pct", "opd_rms_waves",
            "efl_mm", "f_number")}
    summary = {
        "schema": "oda.p4r6.run/1",
        "baseline": "iter3_balanced",
        "baseline_zmx_sha256": sha(R6 / "input/iter3_balanced.zmx"),
        "candidate_zmx_sha256": sha(R6 / "candidates/candidate_r6.zmx"),
        "baseline_metrics": metrics(base_u),
        "candidate_metrics": metrics(cand_u),
        "candidate_hard_constraints": cand_u["hard_constraints"],
        "candidate_mtf_status": cand_u["metrics"]["mtf50_T_worst"]["status"],
        "comparison_to_iter3": cand_u["comparison_to_baseline"],
        "decision": dec,
        "optimization": json.loads((WORK / "opt/candidate_r6_report.json").read_text(encoding="utf-8")),
        "llm": json.loads((WORK / "llm/request.json").read_text(encoding="utf-8")),
        "strategy": json.loads((WORK / "llm/strategy.json").read_text(encoding="utf-8")),
        "optimizations_used": 1,
        "llm_requests_used": len(json.loads((WORK / "llm/request.json").read_text(encoding="utf-8"))["attempts"]),
        "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    summary["hashes"] = {str(x.relative_to(R6)): sha(x)
                         for x in R6.rglob("*") if x.is_file()}
    (R6 / "run_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                         encoding="utf-8")
    shutil.copy2(R6 / "run_summary.json", EVID / "artifacts/run_summary.json")
    print(json.dumps({"decision": dec["decision"], "reason": dec["reason"],
                      "baseline": summary["baseline_metrics"],
                      "candidate": summary["candidate_metrics"]},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
