# -*- coding: utf-8 -*-
"""探针 5：MTFT/MTFS operand 参数语义网格（用真实测量值对照）。"""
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

R1 = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_R1"
SEED = R1 / "seed/seed_copy.zmx"
OUT = ROOT / "docs" / "evidence" / "P4_R1"


def main() -> int:
    app, system = Z.connect("standalone", verbose=True)
    scratch = Path(Z.scratch_root())
    tmp = scratch / "p4r1_probe5.zmx"
    shutil.copy2(SEED, tmp)
    system.LoadFile(str(tmp), False)
    mfe = system.MFE
    out = {"grid": []}
    for typ in ("MTFT", "MTFS"):
        for a in (1, 2, 3):
            for b in (1, 2, 3):
                row = mfe.AddOperand()
                row.ChangeType(Z.enum(f"ZOSAPI.Editors.MFE.MeritOperandType.{typ}"))
                row.GetCellAt(2).IntegerValue = a
                row.GetCellAt(3).IntegerValue = b
                row.GetCellAt(4).IntegerValue = 1
                row.GetCellAt(5).DoubleValue = 50.0
                row.Weight = 0.0
                mfe.CalculateMeritFunction()
                out["grid"].append({"type": typ, "cell2": a, "cell3": b,
                                    "value": float(row.Value)})
                mfe.RemoveOperandAt(int(mfe.NumberOfOperands))
    (OUT / "zos_probe5.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    for r in out["grid"]:
        print(r)
    Z.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
