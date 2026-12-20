# -*- coding: utf-8 -*-
"""ZOS-API 探针 3：变量设置 / 优化工具参数 / MTF operand 单元格类型。"""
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


def cell_info(cell):
    info = {"type": str(cell.GetType().Name), "value": str(getattr(cell, "Value", ""))}
    for attr in ("DoubleValue", "IntegerValue", "IsValid"):
        try:
            info[attr] = str(getattr(cell, attr))
        except Exception as exc:
            info[attr] = f"ERR {type(exc).__name__}"
    return info


def main() -> int:
    app, system = Z.connect("standalone", verbose=True)
    scratch = Path(Z.scratch_root())
    tmp = scratch / "p4r1_probe3.zmx"
    shutil.copy2(SEED, tmp)
    system.LoadFile(str(tmp), False)
    lde = system.LDE
    out = {"solves": [], "tool_docs": {}, "mtf": []}

    # --- 变量设置测试（不保存） ---
    tests = [(1, "RadiusCell"), (1, "ThicknessCell"), (6, "RadiusCell"),
             (6, "ThicknessCell"), (4, "ConicCell")]
    for i, cname in tests:
        cell = getattr(lde.GetSurfaceAt(i), cname)
        row = {"surface": i, "cell": cname,
               "solve_before": str(getattr(cell.Solve, "GetType", lambda: None)()),
               "solve_str": str(cell.Solve)}
        try:
            cell.MakeSolveVariable()
            row["after_make_variable"] = str(cell.Solve)
            row["is_variable"] = True
        except Exception as exc:
            row["after_make_variable"] = f"ERR {type(exc).__name__}: {exc}"
            row["is_variable"] = False
        out["solves"].append(row)

    tool = system.Tools.OpenLocalOptimization()
    for attr in ("RunAndWaitWithTimeout", "RunAndWaitForCompletion", "Run", "WaitWithTimeout"):
        fn = getattr(tool, attr, None)
        out["tool_docs"][attr] = str(getattr(fn, "__doc__", ""))[:500]
    cycles_test = {}
    for val in (5, "5", "Automatic"):
        try:
            tool.Cycles = val
            cycles_test[str(val)] = str(tool.Cycles)
        except Exception as exc:
            cycles_test[str(val)] = f"ERR {type(exc).__name__}: {exc}"
    out["cycles_test"] = cycles_test
    out["tool_initial_merit"] = str(tool.InitialMeritFunction)
    out["tool_variables"] = str(tool.Variables)
    tool.Close()

    # --- MTF operand 测试 ---
    mfe = system.MFE
    row = mfe.AddOperand()
    row.ChangeType(Z.enum("ZOSAPI.Editors.MFE.MeritOperandType.MTFT"))
    out["mtf_row_type"] = str(type(row))
    for k in range(1, 9):
        out["mtf"].append({"cell": k, **cell_info(row.GetCellAt(k))})
    # 逐个尝试正确赋值方式
    attempts = []
    for k in (2, 3, 4, 5):
        for kind, v in (("IntegerValue", 1), ("DoubleValue", 50.0)):
            try:
                setattr(row.GetCellAt(k), kind, v)
                attempts.append({"cell": k, "kind": kind, "ok": True,
                                 "value": str(row.GetCellAt(k).Value)})
            except Exception as exc:
                attempts.append({"cell": k, "kind": kind, "ok": False,
                                 "error": f"{type(exc).__name__}: {exc}"})
    out["mtf_attempts"] = attempts
    try:
        mfe.CalculateMeritFunction()
        out["mtf_value"] = str(row.Value)
    except Exception as exc:
        out["mtf_value"] = f"ERR {type(exc).__name__}: {exc}"

    result = out
    (OUT / "zos_probe3.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=1, default=str)[:8000])
    Z.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
