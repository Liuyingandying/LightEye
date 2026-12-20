# -*- coding: utf-8 -*-
"""Phase 4-R1 对比：硬约束门禁 + Pareto + 正对照判定。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "evidence" / "P4_R1"


def pct(a, b):
    return None if a is None or b in (None, 0) else round((a / b - 1) * 100, 6)


def main() -> int:
    meas = json.loads((OUT / "measurements.json").read_text(encoding="utf-8"))["models"]
    optA = json.loads((OUT / "optimize_A.json").read_text(encoding="utf-8"))
    optB = json.loads((OUT / "optimize_B.json").read_text(encoding="utf-8"))
    probe7 = json.loads((OUT / "zos_probe7.json").read_text(encoding="utf-8"))

    seed = meas["seed"]
    rows = []
    for name, label in (("seed", "Seed"), ("A", "RMS 优化 A"),
                        ("B", "MTF 优化 B")):
        m = meas[name]["metrics"]
        rows.append({
            "name": label, "key": name, "valid": meas[name]["valid"],
            "rms_um": m["spot_worst_rms_um"],
            "mtf50_T": m["mtf50_worst_T"].get("T_or_S"),
            "mtf50_S": m["mtf50_worst_S"].get("T_or_S"),
            "distortion_pct": m["distortion_pct"],
            "efl_mm": m["efl_mm"], "working_fno": m["working_fno"],
            "edge_min_mm": m["edge_min_mm"],
            "constraints": meas[name]["constraints"],
            "unknown": meas[name]["unknown"],
        })

    base = rows[0]
    for r in rows[1:]:
        r["vs_seed_pct"] = {
            "rms": pct(r["rms_um"], base["rms_um"]),
            "mtf50_T": pct(r["mtf50_T"], base["mtf50_T"]),
            "distortion": pct(r["distortion_pct"], base["distortion_pct"]),
        }

    # Pareto（仅对有效候选；越小越好 RMS/畸变，越大越好 MTF）
    valid_rows = [r for r in rows if r["valid"]]
    dominance = []
    for a in valid_rows:
        for b in valid_rows:
            if a is b:
                continue
            better_or_equal = (a["rms_um"] <= b["rms_um"] + 1e-6
                               and a["mtf50_T"] >= b["mtf50_T"] - 1e-9
                               and a["distortion_pct"] <= b["distortion_pct"] + 1e-9)
            strictly = (a["rms_um"] < b["rms_um"] - 1e-6
                        or a["mtf50_T"] > b["mtf50_T"] + 1e-9
                        or a["distortion_pct"] < b["distortion_pct"] - 1e-9)
            if better_or_equal and strictly:
                dominance.append({"dominates": a["key"], "dominated": b["key"]})

    result = {
        "schema": "oda.p4r1.pareto/1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "objective_directions": {"rms_um": "min", "mtf50_T": "max",
                                 "distortion_pct": "min"},
        "rows": rows,
        "hard_gate": {r["key"]: {"valid": r["valid"],
                                 "failures": [k for k, v in r["constraints"].items()
                                              if not v]}
                      for r in rows},
        "pareto": {
            "valid_set": [r["key"] for r in valid_rows],
            "dominance_pairs": dominance,
            "any_candidate_dominates_seed": any(d["dominates"] in ("A", "B")
                                                and d["dominated"] == "seed"
                                                for d in dominance),
        },
        "optimizer": {
            "A": {"status": optA["result"]["run_status"],
                  "succeeded": optA["result"]["succeeded"],
                  "merit_before": optA["result"]["initial_merit"],
                  "merit_after": optA["result"]["current_merit"],
                  "elapsed_s": optA["result"]["elapsed_s"],
                  "changed_variables": [k for k, v in
                                        optA["result"]["variable_delta"].items()
                                        if abs(v["delta"]) > 1e-4]},
            "B": {"status": optB["result"]["run_status"],
                  "succeeded": optB["result"]["succeeded"],
                  "merit_before": optB["result"]["initial_merit"],
                  "merit_after": optB["result"]["current_merit"],
                  "elapsed_s": optB["result"]["elapsed_s"],
                  "changed_variables": [k for k, v in
                                        optB["result"]["variable_delta"].items()
                                        if abs(v["delta"]) > 1e-4],
                  "trac_zeroed": optB["mfe"].get("trac_zeroed"),
                  "mtf_operands_added": optB["mfe"].get("mtf_added")},
        },
        "merit_vs_independent": {
            "B_internal_mtf_at_field3_20deg": [r for r in probe7["rows"]
                                               if r["model"] == "B" and r["cell4"] == 1],
            "B_independent_mtf50_T": rows[2]["mtf50_T"],
            "B_independent_rms_um": rows[2]["rms_um"],
            "note": "内部 MTF operand 与独立全孔径 MTF 分析不一致；B 被判 INVALID",
        },
        "verdict": {
            "status": "OPTIMIZER_RUNNING_NO_IMPROVEMENT",
            "reason": "原生 Local Optimization 真实运行；A 在 Seed 已处局部最优处仅 1e-5 级变化，"
                      "独立测量与 Seed 等价；B 内部 merit 下降但独立 RMS/MTF 严重恶化，"
                      "且最小边厚 0.4007 mm < 0.5 mm 判 INVALID；无候选 Pareto 支配 Seed",
            "positive_control_passed": False,
        },
    }
    (OUT / "pareto.json").write_text(json.dumps(result, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
    lines = ["# P4-R1 Pareto 对比", "",
             "| 候选 | 有效 | RMS µm | MTF50 T | MTF50 S | 畸变 % | 最小边厚 mm |",
             "|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['name']} | {'YES' if r['valid'] else 'NO'} | "
                     f"{r['rms_um']:.4f} | {r['mtf50_T']:.4f} | {r['mtf50_S']:.4f} | "
                     f"{r['distortion_pct']:.4f} | {r['edge_min_mm']:.4f} |")
    (OUT / "pareto.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"rows": [{k: r[k] for k in ("key", "valid", "rms_um",
                                                  "mtf50_T", "distortion_pct")}
                              for r in rows],
                      "dominance": dominance, "verdict": result["verdict"]},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
