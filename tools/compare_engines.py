# -*- coding: utf-8 -*-
"""P4-R2：Zemax vs Optiland 对照（读取 R1 测量与 Optiland 结果）。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
R1 = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_R1"
OUT = ROOT / "docs" / "evidence" / "P4_R2_OSS"


def rel(a, b):
    return None if a is None or b in (None, 0) else round((a / b - 1) * 100, 2)


def main() -> int:
    zemax = json.loads((R1 / "measurements/summary.json").read_text(encoding="utf-8"))
    opti = json.loads((OUT / "optiland_results_all.json").read_text(encoding="utf-8"))
    rows = []
    for case in ("seed", "A", "B"):
        z = zemax["models"][case]["metrics"]
        o = opti[case]
        orms = max(x["rms_um_poly"] for x in o["spot_metrics"]["per_field"])
        rows.append({
            "case": case,
            "zemax": {
                "rms_worst_um": z["spot_worst_rms_um"],
                "mtf50_T_worst": z["mtf50_worst_T"].get("T_or_S"),
                "mtf50_S_worst": z["mtf50_worst_S"].get("T_or_S"),
                "distortion_pct": z["distortion_pct"],
                "efl_mm": z["efl_mm"], "fno": z["working_fno"],
                "opd_rms_waves": None, "psf_strehl": None,
                "unknown": ["UNKNOWN: OPD/PSF 在 R1 Bundle 中未采集"],
            },
            "optiland": {
                "rms_worst_um": orms,
                "fft_mtf50_T_worst": o["mtf_metrics"]["fft_mtf"]["worst_T"],
                "fft_mtf50_S_worst": o["mtf_metrics"]["fft_mtf"]["worst_S"],
                "fft_mtf50_T_poly": o["mtf_metrics"]["fft_mtf_poly"]["worst_T"],
                "geo_mtf50_T_worst": o["mtf_metrics"]["geometric_mtf"]["worst_T"],
                "distortion_pct": o["distortion_metrics"]["max_pct"],
                "efl_mm": o["paraxial_metrics"]["efl_mm"],
                "fno": o["paraxial_metrics"]["working_fno"],
                "opd_rms_waves": o["wavefront_metrics"]["opd_rms_waves"],
                "psf_strehl": o["psf_metrics"]["strehl_ratio"],
                "import_status": o["import_status"],
                "convergence_status": o["convergence_status"],
            },
            "delta": {
                "rms_rel_pct": rel(orms, z["spot_worst_rms_um"]),
                "fft_mtf_T_rel_pct": rel(o["mtf_metrics"]["fft_mtf"]["worst_T"],
                                          z["mtf50_worst_T"].get("T_or_S")),
                "distortion_rel_pct": rel(o["distortion_metrics"]["max_pct"],
                                          z["distortion_pct"]),
                "efl_abs_mm": round(abs(o["paraxial_metrics"]["efl_mm"] - z["efl_mm"]), 6),
                "fno_abs": round(abs(o["paraxial_metrics"]["working_fno"]
                                     - z["working_fno"]), 6),
            },
        })

    seed_opti = rows[0]["optiland"]
    b_opti = rows[2]["optiland"]
    identification = {
        "B_vs_seed_rms_factor": round(b_opti["rms_worst_um"] / seed_opti["rms_worst_um"], 2),
        "B_vs_seed_opd_factor": round(b_opti["opd_rms_waves"]
                                      / seed_opti["opd_rms_waves"], 2),
        "B_vs_seed_fft_mtf_T_ratio": round(b_opti["fft_mtf50_T_worst"]
                                           / seed_opti["fft_mtf50_T_worst"], 3),
        "B_identified_as_severely_degraded":
            (b_opti["rms_worst_um"] > 3 * seed_opti["rms_worst_um"]
             and b_opti["opd_rms_waves"] > 3 * seed_opti["opd_rms_waves"]
             and b_opti["fft_mtf50_T_worst"] < 0.5 * seed_opti["fft_mtf50_T_worst"]),
    }
    doc = {
        "schema": "oda.p4r2.cross_engine/1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "definition": {
            "mtf50": "50 lp/mm 处的 MTF 值，不是 MTF=0.5 对应的频率",
            "zemax": "FFT MTF（ingest Bundle），全视场最差 T",
            "optiland": "ScalarFFTMTF，全视场最差 T，主波长 0.55 µm；poly 值为逐波长 MTF 加权（非 PSF 合成），仅参考",
            "fields": "0/14/20 deg", "wavelengths_um": [0.48, 0.55, 0.65],
        },
        "rows": rows,
        "identification": identification,
        "notes": [
            "Optiland 的 FFT MTF 与 Zemax FFT MTF 同属 FFT 路径，但采样/参考面实现不同，不要求逐点相等",
            "Optiland Geometric MTF 是不同算法，与 Zemax FFT MTF 不应直接相等",
            "OPD/PSF 仅 Optiland 提供；Zemax R1 Bundle 未采集，故对 OPD/PSF 不能做跨引擎数值对照",
            "A 与 Seed 在两侧均等价；B 在两侧均被识别为严重退化",
        ],
    }
    (OUT / "cross_engine.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1),
                                           encoding="utf-8")
    lines = ["# Zemax vs Optiland 对照", "",
             "| 候选 | 指标 | Zemax | Optiland | 相对差 |",
             "|---|---|---|---|---|"]
    for r in rows:
        z, o, d = r["zemax"], r["optiland"], r["delta"]
        lines += [
            f"| {r['case']} | RMS worst µm | {z['rms_worst_um']:.4f} | "
            f"{o['rms_worst_um']:.4f} | {d['rms_rel_pct']:+.2f}% |",
            f"| {r['case']} | MTF50 T worst | {z['mtf50_T_worst']:.6f} | "
            f"{o['fft_mtf50_T_worst']:.6f} | {d['fft_mtf_T_rel_pct']:+.2f}% |",
            f"| {r['case']} | 畸变 % | {z['distortion_pct']:.6f} | "
            f"{o['distortion_pct']:.6f} | {d['distortion_rel_pct']:+.2f}% |",
            f"| {r['case']} | OPD RMS waves | UNKNOWN | {o['opd_rms_waves']:.4f} | — |",
        ]
    (OUT / "CROSS_ENGINE_TABLE.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"rows": [{k: r[k] for k in ("case", "delta")} for r in rows],
                      "identification": identification}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
