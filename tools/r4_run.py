# -*- coding: utf-8 -*-
"""P4-R4 闭环编排：基线 → 恢复测试 → 超过 Seed 尝试 → LLM 策略 → 决策。"""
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
from app.optimization_supervisor import OptimizationSupervisor  # noqa: E402
from app.optimization_strategy import offline_strategy  # noqa: E402

R1 = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_R1"
R2 = ROOT.parent.parent / "experiments" / "phase4_r2_oss"
CONDA = Path(sys.executable)
OPTI_PY = R2 / "_work" / "optiland_venv" / "Scripts" / "python.exe"


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--skip-llm", action="store_true")
    args = ap.parse_args()
    sup = OptimizationSupervisor(R1 / "seed/seed_copy.zmx", CONDA, OPTI_PY,
                                 copilot_root=ROOT / "resources" / "copilot",
                                 optiland_script=ROOT / "tools" / "optiland_eval.py")
    run = sup.new_run(args.run_id)
    summary = {"schema": "oda.p4r4.run/1", "run_id": args.run_id,
               "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
               "seed": str(R1 / "seed/seed_copy.zmx"), "steps": {}}

    # 0) Seed 基线
    seed_eval = sup.evaluate(run, run / "input/seed.zmx", "seed")
    seed_u = seed_eval["unified"]
    summary["steps"]["seed"] = {"unified": seed_eval["unified_path"],
                                "verdict": seed_u["verdict"],
                                "overall_status": seed_u["overall_status"],
                                "metrics": {k: v["value"] for k, v in seed_u["metrics"].items()}}

    # A) 恢复能力：受控扰动 → 优化
    variables = ["S1_R", "S2_R", "S3_R", "S4_R", "S5_R", "S6_R", "S6_T"]
    perturb = {"S2_R": 8.0, "S5_R": -4.0}
    pert_rep = sup.optimizer_worker(run, run / "input/seed.zmx", "perturbed",
                                    "perturb", variables, perturb)
    pert_eval = sup.evaluate(run, run / "candidates/perturbed.zmx", "perturbed",
                             baseline=seed_u)
    rec_rep = sup.optimizer_worker(run, run / "candidates/perturbed.zmx",
                                   "recovered", "optimize", variables)
    rec_eval = sup.evaluate(run, run / "candidates/recovered.zmx", "recovered",
                            baseline=seed_u)
    rec_dec = sup.decide(rec_eval, pert_eval["unified"]["metrics"],
                         seed_u["metrics"], recovery_only=True)
    sup.save_decision(run, "recovered", rec_dec)
    summary["steps"]["recovery"] = {
        "perturb": {"report": str(run / "reports/optimizer_perturbed.json"),
                    "changes": pert_rep["variables"],
                    "rms": pert_eval["unified"]["metrics"]["rms_worst_um"]["value"]},
        "optimize": {"report": str(run / "reports/optimizer_recovered.json"),
                     "status": rec_rep.get("run_status"),
                     "elapsed_s": rec_rep.get("elapsed_s")},
        "decision": rec_dec,
        "unified": rec_eval["unified_path"],
    }

    # B) 超过 Seed 尝试（同一验证变量集）
    b_rep = sup.optimizer_worker(run, run / "input/seed.zmx", "seed_to_b",
                                 "optimize", variables)
    b_eval = sup.evaluate(run, run / "candidates/seed_to_b.zmx", "seed_to_b",
                          baseline=seed_u)
    b_dec = sup.decide(b_eval, seed_u["metrics"], seed_u["metrics"], recovery_only=False)
    sup.save_decision(run, "seed_to_b", b_dec)
    summary["steps"]["beyond_seed"] = {
        "optimize": {"report": str(run / "reports/optimizer_seed_to_b.json"),
                     "status": b_rep.get("run_status"),
                     "merit_before": b_rep.get("merit_initial"),
                     "merit_after": b_rep.get("merit_final"),
                     "elapsed_s": b_rep.get("elapsed_s")},
        "decision": b_dec,
        "unified": b_eval["unified_path"],
    }

    # C) LLM 策略 → 执行 → 评价
    if not args.skip_llm:
        strategy_path = run / "reports/llm_strategy.json"
        llm_report = run / "reports/llm_strategy_request.json"
        r = subprocess.run([str(CONDA), "-X", "utf8",
                            str(ROOT / "tools/r4_llm_strategy.py"),
                            "--out", str(strategy_path),
                            "--report", str(llm_report),
                            "--task-prefix", f"p4r4_{args.run_id}_strategy"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=900)
        if r.returncode == 0 and strategy_path.exists():
            strategy = json.loads(strategy_path.read_text(encoding="utf-8"))
            ai_rep = sup.optimizer_worker(run, run / "input/seed.zmx",
                                          "candidate_ai", "optimize",
                                          strategy["variable_set"])
            ai_eval = sup.evaluate(run, run / "candidates/candidate_ai.zmx",
                                   "candidate_ai", baseline=seed_u)
            ai_dec = sup.decide(ai_eval, seed_u["metrics"], seed_u["metrics"],
                                recovery_only=False)
            sup.save_decision(run, "candidate_ai", ai_dec, strategy=strategy)
            summary["steps"]["llm"] = {
                "strategy": strategy, "request_report": str(llm_report),
                "optimize": {"report": str(run / "reports/optimizer_candidate_ai.json"),
                             "status": ai_rep.get("run_status"),
                             "elapsed_s": ai_rep.get("elapsed_s")},
                "decision": ai_dec, "unified": ai_eval["unified_path"],
            }
        else:
            summary["steps"]["llm"] = {
                "error": f"rc={r.returncode}",
                "stderr": (r.stderr or r.stdout)[-1500:],
                "request_report": str(llm_report)}

    summary["finished_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    summary["optimizations_used"] = sup.optimizations
    summary["hashes"] = {str(p.relative_to(run)): sha(p)
                         for p in run.rglob("*") if p.is_file()}
    (run / "run_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    (ARENA_OUT := run / "reports" / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: summary["steps"].get(k, {}).get("decision")
                      for k in ("recovery", "beyond_seed", "llm")},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
