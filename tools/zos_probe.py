# -*- coding: utf-8 -*-
"""ZOS-API 优化能力探针（只读；打开 Seed 副本，不保存、不优化）。"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "resources" / "copilot"))

from core import zos_session as Z  # noqa: E402

SEED = (Path(__file__).resolve().parents[3] / "ODA_Workspace/Experiments/Phase4_Optical_Arena/seed/seed_cooke_optimized.zmx")
OUT = ROOT / "docs" / "evidence" / "P4_R1"


def names(obj, filter_words=()):
    out = []
    for n in dir(obj):
        if n.startswith("_"):
            continue
        if filter_words and not any(w.lower() in n.lower() for w in filter_words):
            continue
        out.append(n)
    return out


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    result = {}
    app, system = Z.connect("standalone", verbose=True)
    result["license"] = str(app.LicenseStatus)
    result["is_valid_license"] = bool(app.IsValidLicenseForAPI)
    # 打开独立副本（load 到 scratch）
    import shutil
    scratch = Path(Z.scratch_root())
    tmp = scratch / "p4r1_probe.zmx"
    shutil.copy2(SEED, tmp)
    system.LoadFile(str(tmp), False)
    result["mode"] = str(system.Mode)
    result["n_surfaces"] = int(system.LDE.NumberOfSurfaces)
    result["seq_ok"] = "Sequential" in str(system.Mode)
    result["tools"] = names(system.Tools, ("optim", "merit", "wizard", "tool"))
    result["mfe_methods"] = names(system.MFE)
    result["mfe_n"] = int(system.MFE.NumberOfOperands)
    ops = []
    for i in range(1, int(system.MFE.NumberOfOperands) + 1):
        row = system.MFE.GetOperandAt(i)
        ops.append({"i": i, "type": str(row.Type), "weight": row.Weight,
                    "target": row.Target})
    result["mfe_operands"] = ops

    lde = system.LDE
    surf_info = []
    for i in range(int(lde.NumberOfSurfaces)):
        s = lde.GetSurfaceAt(i)
        cells = {}
        for cell_name in ("RadiusCell", "ThicknessCell", "ConicCell", "SemiDiameterCell"):
            try:
                cell = getattr(s, cell_name)
                cells[cell_name] = {
                    "methods": names(cell, ("solve", "value", "variable"))[:20],
                }
            except Exception as exc:
                cells[cell_name] = {"error": str(exc)}
        surf_info.append({"i": i, "type": str(s.Type),
                          "radius": s.Radius, "thickness": s.Thickness,
                          "material": str(s.Material), "stop": bool(s.IsStop),
                          "cells": cells})
    result["surfaces"] = surf_info

    # 系统数据/视场/波长
    sd = system.SystemData
    result["systemdata_methods"] = names(sd, ("field", "wavelength", "aperture"))[:40]
    result["fields"] = [
        {"i": i, "x": float(sd.Fields.GetField(i).X), "y": float(sd.Fields.GetField(i).Y),
         "weight": float(sd.Fields.GetField(i).Weight)}
        for i in range(1, int(sd.Fields.NumberOfFields) + 1)]
    result["wavelengths"] = [
        {"i": i, "um": float(sd.Wavelengths.GetWavelength(i).Wavelength),
         "weight": float(sd.Wavelengths.GetWavelength(i).Weight)}
        for i in range(1, int(sd.Wavelengths.NumberOfWavelengths) + 1)]
    result["aperture"] = {
        "type": str(sd.Aperture.ApertureType),
        "value": float(sd.Aperture.ApertureValue)}

    (OUT / "zos_probe.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: result[k] for k in (
        "license", "is_valid_license", "mode", "seq_ok", "n_surfaces", "tools",
        "mfe_n", "mfe_operands", "fields", "wavelengths", "aperture")},
        ensure_ascii=False, indent=1)[:6000])
    Z.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
