# -*- coding: utf-8 -*-
"""P4-R3：采样收敛 + 同采样跨引擎对照。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from mtf_compare import GRID, field_map, interp, mtf50

ROOT = Path(__file__).resolve().parent.parent
W = ROOT / "_work"
OUT = ROOT / "docs" / "evidence" / "P4_R3"


def curves(doc):
    out = {}
    for deg, row in field_map(doc).items():
        zt = "freq_lpmm" in row
        ft = row["freq_lpmm"] if zt else row["freq_lpmm_t"]
        fs = row["freq_lpmm"] if zt else row["freq_lpmm_s"]
        out[deg] = {
            "T": [interp(ft, row["T"], x) for x in GRID],
            "S": [interp(fs, row["S"], x) for x in GRID],
        }
    return out


def compare(zdoc, odoc):
    zc, oc = curves(zdoc), curves(odoc)
    flat = []
    for deg in (0.0, 14.0, 20.0):
        for c in ("T", "S"):
            a, b = zc[deg][c], oc[deg][c]
            d = [abs(x - y) for x, y in zip(a, b)]
            fz, fo = mtf50(GRID, a), mtf50(GRID, b)
            flat.append({"field": deg, "cmp": c,
                         "mae": sum(d) / len(d), "max_abs": max(d),
                         "mtf50_rel_pct": (abs(fo - fz) / fz * 100
                                           if fz and fo else None)})
    return {
        "mae_mean": sum(x["mae"] for x in flat) / len(flat),
        "max_abs": max(x["max_abs"] for x in flat),
        "mtf50_rel_pct_max": max((x["mtf50_rel_pct"] or 0) for x in flat),
    }


def convergence(curve_sets, ref_key, label):
    ref = curve_sets[ref_key]
    rows = []
    for key, cur in curve_sets.items():
        if key == ref_key:
            continue
        deltas50, deltas50f = [], []
        for deg in ref:
            for c in ("T", "S"):
                a = interp(GRID, ref[deg][c], 50.0)
                b = interp(GRID, cur[deg][c], 50.0)
                deltas50.append(abs(a - b))
                fz, fo = mtf50(GRID, ref[deg][c]), mtf50(GRID, cur[deg][c])
                if fz and fo:
                    deltas50f.append(abs(fo - fz) / fz * 100)
        rows.append({"variant": key, "max_delta_at_50lpmm": max(deltas50),
                     "max_mtf50_rel_pct": max(deltas50f) if deltas50f else None})
    return {"engine": label, "reference": ref_key, "rows": rows}


def main() -> int:
    zemax = {s: json.loads((W / f"zemax_seed_mono{'' if s == 256 else '_S_' + str(s) + 'x' + str(s)}.json")
                           .read_text(encoding="utf-8"))
             for s in (64, 128, 256)}
    opti = {s: json.loads((W / f"optiland_seed_mono{'' if s == 128 else '_' + str(s)}.json")
                          .read_text(encoding="utf-8"))
            for s in (64, 128, 256)}
    pairs = {}
    for s in (64, 128, 256):
        pairs[str(s)] = compare(zemax[s], opti[s])
    doc = {
        "schema": "oda.p4r3.sampling/1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "cross_engine_same_sampling": pairs,
        "zemax_convergence": convergence(
            {str(k): curves(v) for k, v in zemax.items()}, "256", "Zemax"),
        "optiland_convergence": convergence(
            {str(k): curves(v) for k, v in opti.items()}, "256", "Optiland"),
        "note": "同采样配对：Zemax S_64/128/256x256 对 Optiland 64/128/256 rays；"
                "收敛参考均取 256",
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "sampling_report.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(doc, ensure_ascii=False, indent=1)[:4000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
