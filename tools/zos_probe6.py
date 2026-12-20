# -*- coding: utf-8 -*-
"""探针 6：检查 B 候选内部的 MFE/MTF operand 与独立测量的关系。"""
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
B = R1 / "optimization_B/mtf_target.zmx"
OUT = ROOT / "docs" / "evidence" / "P4_R1"


def main() -> int:
    app, system = Z.connect("standalone", verbose=True)
    scratch = Path(Z.scratch_root())
    tmp = scratch / "p4r1_probe6.zmx"
    shutil.copy2(B, tmp)
    system.LoadFile(str(tmp), False)
    mfe = system.MFE
    out = {"mfe_n": int(mfe.NumberOfOperands), "types": {}, "merit": None,
           "mtf_rows": []}
    for i in range(1, int(mfe.NumberOfOperands) + 1):
        t = str(mfe.GetOperandAt(i).Type)
        out["types"][t] = out["types"].get(t, 0) + 1
    out["merit"] = str(mfe.CalculateMeritFunction())
    # 对每个 MTF 行读取其参数与当前值
    for i in range(1, int(mfe.NumberOfOperands) + 1):
        row = mfe.GetOperandAt(i)
        if str(row.Type) in ("MTFT", "MTFS"):
            out["mtf_rows"].append({
                "i": i, "type": str(row.Type), "weight": str(row.Weight),
                "target": str(row.Target),
                "cells": {k: str(row.GetCellAt(k).Value) for k in range(2, 7)},
                "value": str(row.Value)})
    (OUT / "zos_probe6.json").write_text(json.dumps(out, ensure_ascii=False,
                                                    indent=1), encoding="utf-8")
    print(json.dumps({"mfe_n": out["mfe_n"], "types": out["types"],
                      "merit": out["merit"], "mtf_rows": out["mtf_rows"][:20]},
                     ensure_ascii=False, indent=1)[:5000])
    Z.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
