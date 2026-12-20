# -*- coding: utf-8 -*-
"""ZOS-API 探针 4：种子变量清单 / 约束 operand / MTF operand 语义校准。"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "resources" / "copilot"))
from core import zos_session as Z  # noqa: E402

SEED = (Path(__file__).resolve().parents[3] / "ODA_Workspace/Experiments/Phase4_Optical_Arena/seed/seed_cooke_optimized.zmx")
OUT = ROOT / "docs" / "evidence" / "P4_R1"


def main() -> int:
    app, system = Z.connect("standalone", verbose=True)
    scratch = Path(Z.scratch_root())
    tmp = scratch / "p4r1_probe4.zmx"
    shutil.copy2(SEED, tmp)
    system.LoadFile(str(tmp), False)
    lde = system.LDE
    out = {"variables": [], "mfe": [], "mtf_probe": []}
    for i in range(int(lde.NumberOfSurfaces)):
        s = lde.GetSurfaceAt(i)
        for cname in ("RadiusCell", "ThicknessCell", "ConicCell"):
            cell = getattr(s, cname)
            solve = str(cell.Solve)
            if solve != "Fixed":
                out["variables"].append({"surface": i, "cell": cname,
                                         "solve": solve, "value": str(cell.Value)})

    mfe = system.MFE
    for i in range(1, int(mfe.NumberOfOperands) + 1):
        row = mfe.GetOperandAt(i)
        typ = str(row.Type)
        if typ in ("DMFS", "EFFL") or "MN" in typ or "MX" in typ:
            cells = {}
            for k in range(1, 10):
                try:
                    cells[k] = str(row.GetCellAt(k).Value)
                except Exception:
                    cells[k] = ""
            out["mfe"].append({"i": i, "type": typ, "weight": str(row.Weight),
                               "target": str(row.Target), "cells": cells})

    # MTF 语义校准：wave2 field3 (20°) @50 lp/mm；MTFT/MTFS × cell4=0/1
    for typ in ("MTFT", "MTFS"):
        for c4 in (0, 1):
            row = mfe.AddOperand()
            row.ChangeType(Z.enum(f"ZOSAPI.Editors.MFE.MeritOperandType.{typ}"))
            row.GetCellAt(2).IntegerValue = 2
            row.GetCellAt(3).IntegerValue = 3
            row.GetCellAt(4).IntegerValue = c4
            row.GetCellAt(5).DoubleValue = 50.0
            row.Weight = 0.0
            mfe.CalculateMeritFunction()
            out["mtf_probe"].append({"type": typ, "cell4": c4,
                                     "value": str(row.Value)})
            mfe.RemoveOperandAt(int(mfe.NumberOfOperands))
    out["merit"] = str(mfe.CalculateMeritFunction())
    (OUT / "zos_probe4.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1, default=str)[:7000])
    Z.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
