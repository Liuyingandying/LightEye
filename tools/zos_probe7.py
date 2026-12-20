# -*- coding: utf-8 -*-
"""探针 7：判定 MTFT cell4 语义（current plane vs best focus）。"""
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
OUT = ROOT / "docs" / "evidence" / "P4_R1"


def probe(model: Path, tag: str) -> list:
    app, system = Z.connect("standalone", verbose=True)
    scratch = Path(Z.scratch_root())
    tmp = scratch / f"p4r1_probe7_{tag}.zmx"
    shutil.copy2(model, tmp)
    system.LoadFile(str(tmp), False)
    mfe = system.MFE
    rows = []
    for c4 in (0, 1, 2):
        row = mfe.AddOperand()
        row.ChangeType(Z.enum("ZOSAPI.Editors.MFE.MeritOperandType.MTFT"))
        row.GetCellAt(2).IntegerValue = 2
        row.GetCellAt(3).IntegerValue = 3
        row.GetCellAt(4).IntegerValue = c4
        row.GetCellAt(5).DoubleValue = 50.0
        row.Weight = 0.0
        mfe.CalculateMeritFunction()
        rows.append({"model": tag, "cell4": c4, "value": float(row.Value)})
        mfe.RemoveOperandAt(int(mfe.NumberOfOperands))
    Z.close()
    return rows


def main() -> int:
    allrows = []
    allrows += probe(R1 / "seed/seed_copy.zmx", "seed")
    allrows += probe(R1 / "optimization_B/mtf_target.zmx", "B")
    (OUT / "zos_probe7.json").write_text(json.dumps({"rows": allrows}, indent=1),
                                        encoding="utf-8")
    for r in allrows:
        print(r)
    return 0


if __name__ == "__main__":
    sys.exit(main())
