# -*- coding: utf-8 -*-
"""P4-R5 Phase C：候选的 Merit 项 vs 独立单色评价（同一 ZOS 会话）。"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "resources" / "copilot"))
from core import zos_session as Z  # noqa: E402
from core import analyses as AN  # noqa: E402


def add(mfe, typ, ints=None, doubles=None, weight=0.0, target=0.0):
    row = mfe.AddOperand()
    row.ChangeType(Z.enum(f"ZOSAPI.Editors.MFE.MeritOperandType.{typ}"))
    row.Weight = weight
    row.Target = target
    for k, v in (ints or {}).items():
        row.GetCellAt(int(k)).IntegerValue = int(v)
    for k, v in (doubles or {}).items():
        row.GetCellAt(int(k)).DoubleValue = float(v)
    return row


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zmx", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    with Z.ModelWorkspace(args.zmx, mode="standalone") as ws:
        s = ws.system
        wls = s.SystemData.Wavelengths
        orig = [float(wls.GetWavelength(i).Weight)
                for i in range(1, int(wls.NumberOfWavelengths) + 1)]
        for i in range(1, int(wls.NumberOfWavelengths) + 1):
            wls.GetWavelength(i).Weight = 1.0 if i == 2 else 0.0
        mtf_doc = AN.mtf(s, max_freq=100.0)
        spot = AN.spot(s, ray_density=6)
        indep = []
        for fi in range(3):
            f = mtf_doc["fields"][fi]
            pt = [(fq, t) for fq, t in zip(f["freq_lpmm"], f["T"]) if fq >= 50]
            ps = [(fq, t) for fq, t in zip(f["freq_lpmm"], f["S"]) if fq >= 50]
            indep.append({"field": fi + 1,
                          "mtf50_T": min(pt, key=lambda x: x[0])[1] if pt else None,
                          "mtf50_S": min(ps, key=lambda x: x[0])[1] if ps else None,
                          "rms_um": spot["fields"][fi]["per_wavelength"][1]["rms_um"]})
        mfe = s.MFE
        mtf_vals = []
        for field in (1, 2, 3):
            for typ in ("MTFT", "MTFS"):
                row = add(mfe, typ, ints={2: 0, 3: 2, 4: field},
                          doubles={5: 50.0})
                mfe.CalculateMeritFunction()
                mtf_vals.append(float(row.Value))
                mfe.RemoveOperandAt(int(mfe.NumberOfOperands))
        # 现有 TRAC/RMS 项
        trac_err = 0.0
        trac_sse = 0.0
        n_trac = 0
        for i in range(1, int(mfe.NumberOfOperands) + 1):
            row = mfe.GetOperandAt(i)
            if str(row.Type) == "TRAC":
                e = (float(row.Value) - float(row.Target)) ** 2
                trac_err += float(row.Weight) * e
                trac_sse += e
                n_trac += 1
        dist_row = mfe.AddOperand()
        dist_row.ChangeType(Z.enum("ZOSAPI.Editors.MFE.MeritOperandType.DIST"))
        dist_row.Weight = 0.0
        dist_row.Target = 0.0
        mfe.CalculateMeritFunction()
        dist_value = float(dist_row.Value)
        mfe.RemoveOperandAt(int(mfe.NumberOfOperands))
        for i, w in enumerate(orig, start=1):
            wls.GetWavelength(i).Weight = w
        doc = {"schema": "oda.p4r5.merit_validate/1",
               "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
               "zmx": str(Path(args.zmx).resolve()),
               "independent": indep,
               "merit": {
                   "mtf_operands": mtf_vals,
                   "mtf_error": sum((1 - v) ** 2 for v in mtf_vals),
                   "worst_mtf_operand": min(mtf_vals),
                   "trac_error": trac_err, "trac_sse": trac_sse,
                   "dist_operand": dist_value, "n_trac": n_trac,
               },
               "original_unchanged": ws.original_unchanged()}
    out = Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"zmx": Path(args.zmx).name,
                      "worst_mtf_indep": min(x["mtf50_T"] for x in indep),
                      "worst_rms": max(x["rms_um"] for x in indep),
                      "mtf_error": doc["merit"]["mtf_error"],
                      "trac_error": doc["merit"]["trac_error"],
                      "trac_sse": doc["merit"]["trac_sse"],
                      "dist_op": doc["merit"]["dist_operand"]},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
