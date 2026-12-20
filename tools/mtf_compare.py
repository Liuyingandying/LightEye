# -*- coding: utf-8 -*-
"""P4-R3：Zemax vs Optiland 单色 MTF 全曲线对照（预注册判据）。"""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

# 预先注册的通过判据（在看到结果前固定）
PASS = {"mae": 0.03, "max_abs": 0.08, "mtf50_rel_pct": 10.0}
GRID = [float(x) for x in range(0, 101, 1)]


def interp(freqs, vals, x):
    if not freqs:
        return None
    if x <= freqs[0]:
        return vals[0]
    if x >= freqs[-1]:
        return vals[-1]
    for i in range(1, len(freqs)):
        if freqs[i] >= x:
            x0, x1 = freqs[i - 1], freqs[i]
            y0, y1 = vals[i - 1], vals[i]
            if x1 == x0:
                return y1
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return vals[-1]


def mtf50(freqs, vals):
    for i in range(1, len(freqs)):
        if vals[i] <= 0.5 <= vals[i - 1]:
            x0, x1, y0, y1 = freqs[i - 1], freqs[i], vals[i - 1], vals[i]
            if y1 == y0:
                return x1
            return x0 + (0.5 - y0) * (x1 - x0) / (y1 - y0)
    return None


def field_map(doc, key="fields"):
    out = {}
    for f in doc[key]:
        deg = f.get("field_deg")
        if deg is None:
            desc = f.get("description", "")
            deg = float(desc.split("：")[1].split(" ")[0]) if "：" in desc else None
        out[round(float(deg), 3)] = f
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zemax", required=True)
    ap.add_argument("--optiland", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    z = json.loads(Path(args.zemax).read_text(encoding="utf-8"))
    o = json.loads(Path(args.optiland).read_text(encoding="utf-8"))
    zf, of = field_map(z), field_map(o)
    fields = []
    for deg in (0.0, 14.0, 20.0):
        zrow, orow = zf[deg], of[deg]
        zT = [interp(zrow["freq_lpmm"], zrow["T"], x) for x in GRID]
        zS = [interp(zrow["freq_lpmm"], zrow["S"], x) for x in GRID]
        oT = [interp(orow["freq_lpmm_t"], orow["T"], x) for x in GRID]
        oS = [interp(orow["freq_lpmm_s"], orow["S"], x) for x in GRID]
        row = {"field_deg": deg}
        for name, a, b in (("T", zT, oT), ("S", zS, oS)):
            diffs = [abs(x - y) for x, y in zip(a, b)]
            f50z, f50o = mtf50(GRID, a), mtf50(GRID, b)
            row[name] = {
                "mae": sum(diffs) / len(diffs),
                "max_abs": max(diffs),
                "at_50_zemax": interp(GRID, a, 50.0),
                "at_50_optiland": interp(GRID, b, 50.0),
                "mtf50_zemax": f50z, "mtf50_optiland": f50o,
                "mtf50_rel_pct": (None if not f50z or not f50o
                                  else abs(f50o - f50z) / f50z * 100),
                "mae_pass": sum(diffs) / len(diffs) <= PASS["mae"],
                "max_pass": max(diffs) <= PASS["max_abs"],
                "mtf50_pass": (None if not f50z or not f50o
                               else abs(f50o - f50z) / f50z * 100
                               <= PASS["mtf50_rel_pct"]),
            }
        fields.append(row)
    flat = [row[c] for row in fields for c in ("T", "S")]
    passed = all(x["mae_pass"] and x["max_pass"]
                 and (x["mtf50_pass"] is not False) for x in flat)
    doc = {
        "schema": "oda.p4r3.mtf_correlation/1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "grid_lpmm": [GRID[0], GRID[-1], 1.0],
        "criteria_pre_registered": PASS,
        "zemax": {"source": args.zemax, "mode": z.get("mode"),
                  "sample_size": z.get("sample_size")},
        "optiland": {"source": args.optiland, "mode": o.get("mode"),
                     "num_rays": o.get("num_rays"), "wavelength_um": 0.55},
        "fields": fields,
        "summary": {
            "mae_mean": sum(x["mae"] for x in flat) / len(flat),
            "max_abs": max(x["max_abs"] for x in flat),
            "mtf50_rel_pct_max": max((x["mtf50_rel_pct"] or 0) for x in flat),
            "passed": passed,
        },
    }
    out = Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(doc["summary"], ensure_ascii=False, indent=1))
    for row in fields:
        print(row["field_deg"], "T", {k: round(row["T"][k], 4) if isinstance(row["T"][k], float) else row["T"][k]
                                      for k in ("mae", "max_abs", "mtf50_rel_pct")},
              "S", {k: round(row["S"][k], 4) if isinstance(row["S"][k], float) else row["S"][k]
                    for k in ("mae", "max_abs", "mtf50_rel_pct")})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
