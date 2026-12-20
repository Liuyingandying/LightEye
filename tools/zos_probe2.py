# -*- coding: utf-8 -*-
"""ZOS-API 探针 2：变量状态 / 优化工具接口 / MTF operand 验证。"""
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
    tmp = scratch / "p4r1_probe2.zmx"
    shutil.copy2(SEED, tmp)
    system.LoadFile(str(tmp), False)
    lde = system.LDE
    solves = []
    for i in range(int(lde.NumberOfSurfaces)):
        s = lde.GetSurfaceAt(i)
        row = {"i": i, "radius": s.Radius, "thickness": s.Thickness,
               "glass": str(s.Material), "stop": bool(s.IsStop)}
        for cell_name in ("RadiusCell", "ThicknessCell", "ConicCell"):
            cell = getattr(s, cell_name)
            try:
                row[cell_name] = str(cell.Solve.Type)
            except Exception as exc:
                row[cell_name] = f"ERR {exc}"
        solves.append(row)

    mfe = system.MFE
    print("MFE methods:", [n for n in dir(mfe) if not n.startswith("_")])
    print("merit before:", mfe.CalculateMeritFunction())

    # 打开 Local Optimization 工具，观察接口（不运行）
    tool = system.Tools.OpenLocalOptimization()
    tool_info = {
        "type": str(type(tool)),
        "attrs": [n for n in dir(tool) if not n.startswith("_")],
    }
    for attr in ("Algorithm", "Cycles", "NumberOfCycles", "Status",
                 "IsRunning", "Progress", "MeritFunction"):
        try:
            tool_info[attr] = str(getattr(tool, attr))
        except Exception as exc:
            tool_info[attr] = f"ERR {exc}"
    try:
        tool.Close()
    except Exception:
        pass

    # MTF operands：先查枚举
    import ZOSAPI
    enum_names = [m for m in dir(ZOSAPI.Editors.MFE.MeritOperandType)
                  if "MTF" in m.upper()]
    print("MTF enum:", enum_names)

    # 添加 MTFT/MTFS 测试操作数（不保存）
    errors = []
    for typ in ("MTFT", "MTFS"):
        try:
            row = mfe.AddOperand()
            row.ChangeType(Z.enum(f"ZOSAPI.Editors.MFE.MeritOperandType.{typ}"))
            row.Target = 0.0
            row.Weight = 0.0
            # 常用布局：int1=wave, int2=field, double1=freq
            row.GetCellAt(2).IntegerValue = 2
            row.GetCellAt(3).IntegerValue = 3
            row.GetCellAt(4).DoubleValue = 50.0
            mfe.CalculateMeritFunction()
            errors.append({"type": typ, "value": row.Value,
                           "header": str(row.Header),
                           "cells": [str(row.GetCellAt(k).Value) for k in range(1, 9)]})
        except Exception as exc:
            errors.append({"type": typ, "error": f"{type(exc).__name__}: {exc}"})

    result = {
        "mode": str(system.Mode),
        "license": str(app.LicenseStatus),
        "solves": solves,
        "mfe_methods": [n for n in dir(mfe) if not n.startswith("_")],
        "merit_before": None,
        "tool": tool_info,
        "mtf_enum": enum_names,
        "mtf_probe": errors,
    }
    try:
        result["merit_before"] = float(mfe.CalculateMeritFunction())
    except Exception:
        pass
    (OUT / "zos_probe2.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("mode", "solves", "merit_before",
                                             "tool", "mtf_enum", "mtf_probe")},
                     ensure_ascii=False, indent=1, default=str)[:7000])
    Z.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
