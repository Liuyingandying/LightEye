# -*- coding: utf-8 -*-
"""P4-R5 收尾：候选归档 + Supervisor 决策 + run_summary。"""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
import sys
sys.path.insert(0, str(ROOT))
from app.optimization_supervisor import OptimizationSupervisor  # noqa: E402

R5 = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_R5"
RUN = R5 / "run_02"
WORK = ROOT / "_work"


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main() -> int:
    seed = json.loads((RUN / "evaluations/seed/unified.json").read_text(encoding="utf-8"))
    candidates = {
        "mtf_seed": WORK / "opt/mtf_seed.zmx",
        "mtf_seed_c": WORK / "opt/mtf_seed_c.zmx",
        "balance_seed": WORK / "opt/balance_seed.zmx",
        "ai_balance": WORK / "opt/ai_balance.zmx",
        "iter2_balance": WORK / "opt/iter2_balance.zmx",
        "iter3_balanced": WORK / "opt/iter3_balanced.zmx",
    }
    summary = {"schema": "oda.p4r5.run/1", "run": str(RUN),
               "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
               "candidates": {}}
    for tag, src in candidates.items():
        dst = RUN / "candidates" / f"{tag}.zmx"
        if not dst.exists():
            shutil.copy2(src, dst)
        u = json.loads((RUN / "evaluations" / tag / "unified.json").read_text(encoding="utf-8"))
        dec = OptimizationSupervisor.decide(
            {"unified": u}, seed["metrics"], seed["metrics"], recovery_only=False)
        sup = OptimizationSupervisor(ROOT.parent.parent / "ODA_Workspace/Experiments/Phase4_R1/seed/seed_copy.zmx",
                                     sys.executable,
                                     ROOT.parent.parent / "experiments/phase4_r2_oss/_work/optiland_venv/Scripts/python.exe")
        # 直接写决策（避免再次构造 supervisor 的开销）
        p = RUN / "reports" / f"decision_{tag}.json"
        if p.exists():
            summary["candidates"][tag] = {
                "zmx": str(dst), "sha256": sha(dst),
                "metrics": {k: u["metrics"][k]["value"] for k in (
                    "rms_worst_um", "mtf50_T_worst", "distortion_pct",
                    "opd_rms_waves", "efl_mm", "f_number")},
                "mtf_status": u["metrics"]["mtf50_T_worst"]["status"],
                "hard_constraints": u["hard_constraints"],
                "comparison_to_seed": u["comparison_to_baseline"],
                "decision": json.loads(p.read_text(encoding="utf-8"))["decision"],
                "unified": str(RUN / "evaluations" / tag / "unified.json")}
            continue
        p.write_text(json.dumps({"schema": "oda.p4r5.decision/1", "tag": tag,
                                 "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                                 "decision": dec}, ensure_ascii=False, indent=1), encoding="utf-8")
        summary["candidates"][tag] = {
            "zmx": str(dst), "sha256": sha(dst),
            "metrics": {k: u["metrics"][k]["value"] for k in (
                "rms_worst_um", "mtf50_T_worst", "distortion_pct",
                "opd_rms_waves", "efl_mm", "f_number")},
            "mtf_status": u["metrics"]["mtf50_T_worst"]["status"],
            "hard_constraints": u["hard_constraints"],
            "comparison_to_seed": u["comparison_to_baseline"],
            "decision": dec,
            "unified": str(RUN / "evaluations" / tag / "unified.json"),
        }
    # LLM 策略归档
    for name in ("strategy.json", "request.json"):
        src = WORK / "llm" / name
        if src.exists():
            shutil.copy2(src, RUN / "reports" / f"llm_{name}")
    summary["llm"] = json.loads((WORK / "llm/request.json").read_text(encoding="utf-8"))
    summary["optimizations_used"] = 6
    summary["finished_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    summary["hashes"] = {str(p.relative_to(RUN)): sha(p)
                         for p in RUN.rglob("*") if p.is_file()}
    (RUN / "run_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: {"decision": v["decision"]["decision"],
                          "rms": v["metrics"]["rms_worst_um"],
                          "mtf": v["metrics"]["mtf50_T_worst"],
                          "dist": v["metrics"]["distortion_pct"],
                          "hard": v["hard_constraints"]["passed"]}
                      for k, v in summary["candidates"].items()},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
