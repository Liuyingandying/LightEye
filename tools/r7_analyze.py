# -*- coding: utf-8 -*-
"""P4-R7：局部敏感度、内部/外部排序相关（有效候选）。"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_R7" / "run_01"
WV = ROOT / "_work" / "merit_val"
OUT = ROOT / "docs" / "evidence" / "P4_R7"
TAGS = ["base", "S1_R_plus", "S1_R_minus", "S2_R_plus", "S2_R_minus",
        "S5_R_plus", "S5_R_minus", "S6_T_plus", "S6_T_minus"]


def rank(xs):
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0] * len(xs)
    for pos, i in enumerate(order):
        r[i] = pos + 1
    return r


def spearman(a, b):
    ra, rb = rank(a), rank(b)
    n = len(a)
    return 1 - 6 * sum((x - y) ** 2 for x, y in zip(ra, rb)) / (n * (n * n - 1))


def kendall(a, b):
    n = len(a)
    c = d = 0
    for i in range(n):
        for j in range(i + 1, n):
            s = (a[i] - a[j]) * (b[i] - b[j])
            if s > 0:
                c += 1
            elif s < 0:
                d += 1
    return (c - d) / (c + d) if c + d else 0.0


def main() -> int:
    rows = []
    for tag in TAGS:
        u = json.loads((RUN / "evaluations" / tag / "unified.json").read_text(encoding="utf-8"))
        mi = json.loads((WV / f"{tag}.json").read_text(encoding="utf-8"))
        m = u["metrics"]
        rows.append({
            "tag": tag,
            "valid": u["hard_constraints"]["passed"],
            "zemax": {"rms": m["rms_worst_um"]["value"],
                      "mtf": m["mtf50_T_worst"]["value"],
                      "dist": m["distortion_pct"]["value"],
                      "opd": m["opd_rms_waves"]["value"]},
            "optiland": {"rms": m["rms_worst_um"].get("optiland"),
                         "mtf": m["mtf50_T_worst"].get("optiland"),
                         "dist": m["distortion_pct"].get("optiland")},
            "internal": {"mtf_error": mi["merit"]["mtf_error"],
                         "trac_sse": mi["merit"]["trac_sse"],
                         "dist_operand": mi["merit"]["dist_operand"]},
        })
    valid = [r for r in rows if r["valid"]]
    corr = {}
    for name, ik, ek in (("mtf", "mtf_error", "mtf"),
                         ("rms", "trac_sse", "rms"),
                         ("distortion", "dist_operand", "dist")):
        a = [r["internal"][ik] for r in valid]
        b = [r["zemax"][ek] for r in valid]
        diffs = [abs(x - y) for x, y in zip(a, b)]
        corr[name] = {"n": len(valid), "spearman": round(spearman(a, b), 4),
                      "kendall": round(kendall(a, b), 4),
                      "mae": round(sum(diffs) / len(diffs), 6),
                      "inversions": sum(1 for i in range(len(a)) for j in range(i + 1, len(a))
                                        if (a[i] - a[j]) * (b[i] - b[j]) < 0)}
    # 引擎方向一致性（有效候选，相对 base）
    base = next(r for r in rows if r["tag"] == "base")
    direction = []
    for r in valid:
        if r["tag"] == "base":
            continue
        zm = (r["zemax"]["mtf"] - base["zemax"]["mtf"]) > 0
        om = (r["optiland"]["mtf"] - base["optiland"]["mtf"]) > 0
        zr = (r["zemax"]["rms"] - base["zemax"]["rms"]) > 0
        orr = (r["optiland"]["rms"] - base["optiland"]["rms"]) > 0
        direction.append({"tag": r["tag"], "mtf_same_sign": zm == om,
                          "rms_same_sign": zr == orr})
    # 有限差分敏感度（每 +1% 相对变化），仅两侧均有效的变量
    sens = {}
    by_tag = {r["tag"]: r for r in rows}
    for v in ("S1_R", "S2_R", "S5_R", "S6_T"):
        p, m = by_tag[f"{v}_plus"], by_tag[f"{v}_minus"]
        if not (p["valid"] and m["valid"]):
            sens[v] = {"valid": False,
                       "reason": "one or both perturbed candidates violate hard constraints"}
            continue
        sens[v] = {
            "valid": True,
            "d_rms_per_pct": round((p["zemax"]["rms"] - m["zemax"]["rms"]) / 1.0, 4),
            "d_mtf_per_pct": round((p["zemax"]["mtf"] - m["zemax"]["mtf"]) / 1.0, 6),
            "d_dist_per_pct": round((p["zemax"]["dist"] - m["zemax"]["dist"]) / 1.0, 6),
            "d_internal_mtf_per_pct": round(
                (p["internal"]["mtf_error"] - m["internal"]["mtf_error"]) / 1.0, 6),
            "d_internal_rms_per_pct": round(
                (p["internal"]["trac_sse"] - m["internal"]["trac_sse"]) / 1.0, 6),
        }
    doc = {
        "schema": "oda.p4r7.local_calibration/1",
        "baseline": "iter3_balanced",
        "candidates_total": len(rows),
        "valid_candidates": len(valid),
        "invalid_candidates": [r["tag"] for r in rows if not r["valid"]],
        "rows": rows,
        "correlations": corr,
        "engine_direction": direction,
        "sensitivity_per_1pct": sens,
        "note": "n=7 有效候选；|ρ|≥0.8 仅作参考，不外推为普遍相关",
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "local_analysis.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1),
                                             encoding="utf-8")
    print(json.dumps({k: doc[k] for k in ("valid_candidates", "invalid_candidates",
                                          "correlations", "sensitivity_per_1pct")},
                     ensure_ascii=False, indent=1))
    print("direction:", direction)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
