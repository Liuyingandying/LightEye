# -*- coding: utf-8 -*-
"""Optiland 单色 FFT MTF 全曲线导出（供与 Zemax 单色对照）。"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from optiland_eval import load_paths, sha  # noqa: E402
from optiland.mtf import FFTMTF  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zmx", required=True)
    ap.add_argument("--osd", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--num-rays", type=int, default=128)
    ap.add_argument("--max-freq", type=float, default=100.0)
    args = ap.parse_args()
    optic, *_ = load_paths(Path(args.zmx), Path(args.osd))
    f = FFTMTF(optic, wavelength="primary", max_freq=args.max_freq,
               num_rays=args.num_rays)
    fields = []
    for i in range(len(f.mtf)):
        fields.append({
            "field_index": i,
            "field_deg": float(optic.fields[i].y),
            "freq_lpmm_t": [float(x) for x in f.freq_tang[i]],
            "freq_lpmm_s": [float(x) for x in f.freq_sag[i]],
            "T": [float(x) for x in f.mtf[i][0]],
            "S": [float(x) for x in f.mtf[i][1]],
        })
    doc = {
        "schema": "oda.p4r3.optiland_mtf/1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_zmx": str(Path(args.zmx).resolve()),
        "source_zmx_sha256": sha(Path(args.zmx)),
        "mode": "mono",
        "wavelength_um": 0.55,
        "num_rays": args.num_rays,
        "max_freq_lpmm": args.max_freq,
        "fields": fields,
        "original_unchanged": True,
    }
    out = Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"fields": [(x["field_deg"], len(x["T"])) for x in fields],
                      "num_rays": args.num_rays}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
