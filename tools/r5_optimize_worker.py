# -*- coding: utf-8 -*-
"""P4-R5 多目标优化 worker（ZOS-API Local Optimization）。

策略映射（经 Phase C 验证的 MTF operand 布局：sampling/ wave / field / freq）：
  mtf_priority : MTF weight 10, TRAC scale 1000
  balance      : MTF weight 10, TRAC scale 10000
  rms_priority : MTF weight 1,  TRAC scale 50000
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "resources" / "copilot"))
from core import zos_session as Z  # noqa: E402

VARS = {
    "S1_R": (1, "RadiusCell"), "S2_R": (2, "RadiusCell"),
    "S3_R": (3, "RadiusCell"), "S4_R": (4, "RadiusCell"),
    "S5_R": (5, "RadiusCell"), "S6_R": (6, "RadiusCell"),
    "S6_T": (6, "ThicknessCell"),
}
PROFILES = {
    "mtf_priority": {"mtf_weight": 10.0, "trac_scale": 1000.0,
                     "constraint_scale": 10000.0, "mnea_target": 0.55,
                     "dist_weight": 10000.0, "efl_scale": 10000.0},
    "balance": {"mtf_weight": 10.0, "trac_scale": 10000.0,
                "constraint_scale": 10000.0, "mnea_target": 0.55,
                "dist_weight": 10000.0, "efl_scale": 10000.0},
    "rms_priority": {"mtf_weight": 1.0, "trac_scale": 50000.0,
                     "constraint_scale": 10000.0, "mnea_target": 0.55,
                     "dist_weight": 10000.0, "efl_scale": 10000.0},
}
CONSTRAINT_TYPES = {"MNCA", "MXCA", "MNEA", "MXEA", "MNCG", "MXCG", "MNEG", "MXEG"}


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def mtf_error(mfe, weight, fields=(1, 2, 3)):
    total = 0.0
    vals = []
    for field in fields:
        for typ in ("MTFT", "MTFS"):
            row = mfe.AddOperand()
            row.ChangeType(Z.enum(f"ZOSAPI.Editors.MFE.MeritOperandType.{typ}"))
            row.GetCellAt(2).IntegerValue = 0
            row.GetCellAt(3).IntegerValue = 2
            row.GetCellAt(4).IntegerValue = field
            row.GetCellAt(5).DoubleValue = 50.0
            row.Target = 1.0
            row.Weight = weight
            mfe.CalculateMeritFunction()
            vals.append(float(row.Value))
            mfe.RemoveOperandAt(int(mfe.NumberOfOperands))
    return sum((1.0 - v) ** 2 for v in vals), vals


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zmx", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--mode", choices=sorted(PROFILES), required=True)
    ap.add_argument("--variables", default=",".join(VARS))
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--report", required=True)
    ap.add_argument("--mnea-target", type=float)
    ap.add_argument("--constraint-scale", type=float)
    ap.add_argument("--efl-scale", type=float)
    ap.add_argument("--seed", help="规范 MFE 的 Seed ZMX（用于重置累积操作数）")
    args = ap.parse_args()
    out = Path(args.out)
    if out.exists():
        raise SystemExit(f"BLOCKED: 输出已存在：{out}")
    var_ids = [v.strip() for v in args.variables.split(",") if v.strip()]
    bad = [v for v in var_ids if v not in VARS]
    if bad:
        raise SystemExit(f"BLOCKED: 非白名单变量：{bad}")
    prof = dict(PROFILES[args.mode])
    if args.mnea_target is not None:
        prof["mnea_target"] = args.mnea_target
    if args.constraint_scale is not None:
        prof["constraint_scale"] = args.constraint_scale
    if args.efl_scale is not None:
        prof["efl_scale"] = args.efl_scale
    t0 = time.time()
    report = {"schema": "oda.p4r5.optimizer/1", "mode": args.mode,
              "profile": prof, "input_zmx": str(Path(args.zmx).resolve()),
              "input_sha256": sha(Path(args.zmx))}
    canonical = None
    if args.seed:
        with Z.ModelWorkspace(args.seed, mode="standalone") as sw:
            canonical = []
            for i in range(1, int(sw.system.MFE.NumberOfOperands) + 1):
                r = sw.system.MFE.GetOperandAt(i)
                canonical.append((str(r.Type), float(r.Weight), float(r.Target)))
    with Z.ModelWorkspace(args.zmx, mode="standalone") as ws:
        s = ws.system
        if canonical:
            mfe0 = s.MFE
            while int(mfe0.NumberOfOperands) > len(canonical):
                mfe0.RemoveOperandAt(int(mfe0.NumberOfOperands))
            if int(mfe0.NumberOfOperands) != len(canonical):
                raise SystemExit("BLOCKED: MFE 行数少于 Seed 规范")
            for i, (typ, w, tgt) in enumerate(canonical, start=1):
                row = mfe0.GetOperandAt(i)
                if str(row.Type) != typ:
                    raise SystemExit(f"BLOCKED: MFE 行序不一致 @{i}")
                row.Weight = w
                row.Target = tgt
        # 变量
        for vid in var_ids:
            surf, cell = VARS[vid]
            getattr(s.LDE.GetSurfaceAt(surf), cell).MakeSolveVariable()
        for i in (1, 2, 3, 4, 5):
            s.LDE.GetSurfaceAt(i).ThicknessCell.MakeSolveFixed()
        before = {vid: float(getattr(s.LDE.GetSurfaceAt(VARS[vid][0]),
                                     VARS[vid][1]).Value) for vid in var_ids}
        # 现有 TRAC 与工程约束缩放（保留 EFFL）
        n_trac = 0
        n_constraint = 0
        for i in range(1, int(s.MFE.NumberOfOperands) + 1):
            row = s.MFE.GetOperandAt(i)
            typ = str(row.Type)
            if typ == "TRAC":
                row.Weight = float(row.Weight) * prof["trac_scale"]
                n_trac += 1
            elif typ == "EFFL":
                row.Weight = float(row.Weight) * float(prof.get("efl_scale", 1.0))
            elif typ in CONSTRAINT_TYPES:
                row.Weight = float(row.Weight) * prof["constraint_scale"]
                if typ == "MNEA":
                    row.Target = float(prof["mnea_target"])
                n_constraint += 1
        # MTF operand（正确布局）
        for field in (1, 2, 3):
            for typ in ("MTFT", "MTFS"):
                row = s.MFE.AddOperand()
                row.ChangeType(Z.enum(f"ZOSAPI.Editors.MFE.MeritOperandType.{typ}"))
                row.GetCellAt(2).IntegerValue = 0
                row.GetCellAt(3).IntegerValue = 2
                row.GetCellAt(4).IntegerValue = field
                row.GetCellAt(5).DoubleValue = 50.0
                row.Target = 1.0
                row.Weight = prof["mtf_weight"]
        # 畸变约束（DIST 为百分数，target 0）
        row = s.MFE.AddOperand()
        row.ChangeType(Z.enum("ZOSAPI.Editors.MFE.MeritOperandType.DIST"))
        row.Target = 0.0
        row.Weight = float(prof["dist_weight"])
        mfe = s.MFE
        report["merit_initial"] = float(mfe.CalculateMeritFunction())
        report["mtf_error_initial"], report["mtf_values_initial"] = mtf_error(
            mfe, prof["mtf_weight"])
        report["n_trac_scaled"] = n_trac
        report["n_constraints_scaled"] = n_constraint
        tool = s.Tools.OpenLocalOptimization()
        try:
            status = str(tool.RunAndWaitWithTimeout(args.timeout))
        except Exception as exc:  # noqa: BLE001
            status = f"ERROR {type(exc).__name__}: {exc}"
        report["run_status"] = status
        report["succeeded"] = bool(getattr(tool, "Succeeded", False))
        report["merit_final"] = float(getattr(tool, "CurrentMeritFunction", 0.0) or 0.0)
        report["tool_variables"] = int(getattr(tool, "Variables", 0) or 0)
        try:
            tool.Close()
        except Exception:
            pass
        report["mtf_error_final"], report["mtf_values_final"] = mtf_error(
            mfe, prof["mtf_weight"])
        after = {vid: float(getattr(s.LDE.GetSurfaceAt(VARS[vid][0]),
                                    VARS[vid][1]).Value) for vid in var_ids}
        report["variables"] = {
            k: {"before": before[k], "after": after[k],
                "delta": after[k] - before[k],
                "rel_pct": (100.0 * (after[k] - before[k]) / before[k]
                            if abs(before[k]) > 1e-12 else None)}
            for k in before}
        saved = ws.save_as(str(out))
        report["saved"] = str(saved)
        report["original_unchanged"] = ws.original_unchanged()
    report["output_sha256"] = sha(out)
    report["elapsed_s"] = round(time.time() - t0, 1)
    report["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=1),
                                 encoding="utf-8")
    print(json.dumps({k: report[k] for k in (
        "mode", "run_status", "succeeded", "merit_initial", "merit_final",
        "mtf_error_initial", "mtf_error_final", "elapsed_s")}, ensure_ascii=False,
        indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
