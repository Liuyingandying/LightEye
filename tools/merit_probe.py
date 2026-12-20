# -*- coding: utf-8 -*-
"""P4-R5：Merit operand 语义校准 + 独立单色 MTF/RMS（同一 ZOS 会话）。"""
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
    if ints:
        for k, v in ints.items():
            row.GetCellAt(int(k)).IntegerValue = int(v)
    if doubles:
        for k, v in doubles.items():
            row.GetCellAt(int(k)).DoubleValue = float(v)
    return row


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zmx", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    with Z.ModelWorkspace(args.zmx, mode="standalone") as ws:
        system = ws.system
        wls = system.SystemData.Wavelengths
        orig = [float(wls.GetWavelength(i).Weight)
                for i in range(1, int(wls.NumberOfWavelengths) + 1)]
        for i in range(1, int(wls.NumberOfWavelengths) + 1):
            wls.GetWavelength(i).Weight = 1.0 if i == 2 else 0.0
        # 独立单色指标
        mtf_doc = AN.mtf(system, max_freq=100.0, sample_size="S_256x256")
        spot_doc = AN.spot(system, ray_density=6)
        indep = []
        for fi in range(3):
            f = mtf_doc["fields"][fi]
            pairs_t = [(fq, t) for fq, t in zip(f["freq_lpmm"], f["T"]) if fq >= 50]
            pairs_s = [(fq, t) for fq, t in zip(f["freq_lpmm"], f["S"]) if fq >= 50]
            ft = min(pairs_t, key=lambda x: x[0]) if pairs_t else (None, None)
            fs = min(pairs_s, key=lambda x: x[0]) if pairs_s else (None, None)
            rms = spot_doc["fields"][fi]["per_wavelength"][1]["rms_um"] \
                if len(spot_doc["fields"][fi]["per_wavelength"]) > 1 else None
            indep.append({"field": fi + 1, "mtf50_T": ft[1], "mtf50_S": fs[1],
                          "freq": ft[0], "rms_wave2_um": rms})
        # Operand 网格
        mfe = system.MFE
        rows = []
        for typ in ("MTFT", "MTFS", "GMTT", "GMTS"):
            for field in (1, 2, 3):
                for c4 in (0, 1, 2):
                    row = add(mfe, typ, ints={2: 2, 3: field, 4: c4},
                              doubles={5: 50.0})
                    mfe.CalculateMeritFunction()
                    rows.append({"type": typ, "field": field, "cell4": c4,
                                 "value": float(row.Value)})
                    mfe.RemoveOperandAt(int(mfe.NumberOfOperands))
        # RSCE：wave/field 语义
        rsce = []
        for field in (1, 2, 3):
            row = add(mfe, "RSCE", ints={2: 2, 3: field})
            mfe.CalculateMeritFunction()
            rsce.append({"field": field, "value": float(row.Value)})
            mfe.RemoveOperandAt(int(mfe.NumberOfOperands))
        # MECS/MECT：两种候选布局
        mec = []
        for typ in ("MECS", "MECT"):
            for layout in ({"3": 3, "4": 2, "5": 50.0}, {"2": 2, "3": 3, "5": 50.0}):
                row = add(mfe, typ, ints={k: int(v) for k, v in layout.items() if k != "5"},
                          doubles={"5": 50.0} if "5" in layout else None)
                mfe.CalculateMeritFunction()
                mec.append({"type": typ, "layout": layout, "value": float(row.Value)})
                mfe.RemoveOperandAt(int(mfe.NumberOfOperands))
        for i, w in enumerate(orig, start=1):
            wls.GetWavelength(i).Weight = w
        doc = {"schema": "oda.p4r5.operand_probe/1",
               "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
               "zmx": str(Path(args.zmx).resolve()), "independent": indep,
               "operands": rows, "rsce": rsce, "mecs_mect": mec,
               "original_unchanged": ws.original_unchanged()}
    out = Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"independent": indep, "rsce": rsce}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
