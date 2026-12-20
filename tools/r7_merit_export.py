# -*- coding: utf-8 -*-
"""P4-R7：导出经过审核的 Merit Profile（不优化），并回读实际操作数。"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "resources" / "copilot"))
from core import zos_session as Z  # noqa: E402

PROFILES = {
    "mtf_worst": {"mtf_weight": 10.0, "trac_scale": 10000.0,
                  "constraint_scale": 10000.0, "mnea_target": 0.55,
                  "dist_weight": 10000.0, "efl_scale": 10000.0},
    "mtf_priority": {"mtf_weight": 10.0, "trac_scale": 1000.0,
                     "constraint_scale": 10000.0, "mnea_target": 0.55,
                     "dist_weight": 10000.0, "efl_scale": 10000.0},
    "balance": {"mtf_weight": 10.0, "trac_scale": 10000.0,
                "constraint_scale": 10000.0, "mnea_target": 0.55,
                "dist_weight": 10000.0, "efl_scale": 10000.0},
    "rms_priority": {"mtf_weight": 1.0, "trac_scale": 50000.0,
                     "constraint_scale": 10000.0, "mnea_target": 0.55,
                     "dist_weight": 10000.0, "efl_scale": 10000.0},
    # Microscope profiles keep the seed's native OPDX + manufacturing
    # constraints intact and never add the Cooke 50 lp/mm operands (the 100x
    # image-side cutoff is ~34 lp/mm).  They only tune MTF at the contract
    # frequency and optionally the working-distance thickness operand.
    "microscope_wavefront": {
        "kind": "microscope", "mtf_weight": 0.0, "mtf_freq": 20.0,
        "mtf_target": 1.0, "wd_weight": 0.0, "constraint_scale": 1.0},
    "microscope_mtf": {
        "kind": "microscope", "mtf_weight": 5.0, "mtf_freq": 20.0,
        "mtf_target": 1.0, "wd_weight": 0.0, "constraint_scale": 1.0},
    "microscope_balance": {
        "kind": "microscope", "mtf_weight": 2.0, "mtf_freq": 20.0,
        "mtf_target": 1.0, "wd_weight": 5.0, "constraint_scale": 1.0},
    "microscope_wd": {
        "kind": "microscope", "mtf_weight": 1.0, "mtf_freq": 20.0,
        "mtf_target": 1.0, "wd_weight": 20.0, "constraint_scale": 1.0},
}
CONSTRAINT_TYPES = {"MNCA", "MXCA", "MNEA", "MXEA", "MNCG", "MXCG", "MNEG", "MXEG"}


def sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _same_core(a: list[dict], b: list[dict]) -> bool:
    import math
    if len(a) != len(b):
        return False

    def eq(x, y):
        if isinstance(x, float) and isinstance(y, float) and math.isnan(x) and math.isnan(y):
            return True
        return x == y

    for x, y in zip(a, b):
        if (x["type"], round(x["weight"], 6) if not math.isnan(x["weight"]) else "nan",
                round(x["target"], 6) if not math.isnan(x["target"]) else "nan") !=            (y["type"], round(y["weight"], 6) if not math.isnan(y["weight"]) else "nan",
                round(y["target"], 6) if not math.isnan(y["target"]) else "nan"):
            return False
        if x["type"] in ("MTFT", "MTFS"):
            for k in ("3", "4", "5"):
                if x["cells"].get(k) != y["cells"].get(k):
                    return False
    return True


def dump(mfe) -> list[dict]:
    rows = []
    for i in range(1, int(mfe.NumberOfOperands) + 1):
        row = mfe.GetOperandAt(i)
        cells = {}
        for k in range(2, 7):
            try:
                cells[str(k)] = str(row.GetCellAt(k).Value)
            except Exception:
                cells[str(k)] = ""
        rows.append({"index": i, "type": str(row.Type),
                     "weight": float(row.Weight), "target": float(row.Target),
                     "cells": cells})
    return rows


def apply_profile(system, profile: str, *, mtf_freq: float | None = None,
                  mtf_target: float | None = None,
                  wd_target: float | None = None,
                  mtf_weight: float | None = None,
                  wd_weight: float | None = None,
                  constraint_scale: float | None = None) -> dict:
    prof = dict(PROFILES[profile])
    if mtf_weight is not None:
        prof["mtf_weight"] = float(mtf_weight)
    if wd_weight is not None:
        prof["wd_weight"] = float(wd_weight)
    if constraint_scale is not None:
        prof["constraint_scale"] = float(constraint_scale)
    mfe = system.MFE
    if prof.get("kind") == "microscope":
        # Idempotent: a previous round's candidate may already carry these
        # profile-added operands.  Native seed operands remain untouched
        # except the explicitly scaled native constraints below.
        removed = 0
        for i in range(int(mfe.NumberOfOperands), 0, -1):
            try:
                typ = str(mfe.GetOperandAt(i).Type)
            except Exception:
                continue
            if typ in ("MTFT", "MTFS", "TTHI"):
                mfe.RemoveOperandAt(i)
                removed += 1
        n_mtf = 0
        freq = float(mtf_freq if mtf_freq is not None else prof.get("mtf_freq", 20.0))
        target = float(mtf_target if mtf_target is not None else prof.get("mtf_target", 1.0))
        n_fields = 4
        try:
            n_fields = int(system.SystemData.Fields.NumberOfFields)
        except Exception:
            pass
        cscale = float(prof.get("constraint_scale", 1.0))
        n_constraints_scaled = 0
        if cscale != 1.0:
            for i in range(1, int(mfe.NumberOfOperands) + 1):
                row = mfe.GetOperandAt(i)
                typ = str(row.Type)
                if typ in ("CTGT", "CTLT", "ETGT", "PMAG", "REAY"):
                    row.Weight = float(row.Weight) * cscale
                    n_constraints_scaled += 1
        if float(prof.get("mtf_weight", 0.0)) > 0:
            for field in range(1, max(1, n_fields) + 1):
                for typ in ("MTFT", "MTFS"):
                    row = mfe.AddOperand()
                    row.ChangeType(Z.enum(f"ZOSAPI.Editors.MFE.MeritOperandType.{typ}"))
                    row.GetCellAt(2).IntegerValue = 0
                    # Wave = 0: all model wavelengths with model weights, so
                    # the merit function is polychromatic like the contract
                    # MTF metric (no single-wavelength-only optimisation).
                    row.GetCellAt(3).IntegerValue = 0
                    row.GetCellAt(4).IntegerValue = field
                    row.GetCellAt(5).DoubleValue = freq
                    row.Target = target
                    row.Weight = float(prof["mtf_weight"])
                    n_mtf += 1
        wd_added = False
        if float(prof.get("wd_weight", 0.0)) > 0 and wd_target is not None:
            row = mfe.AddOperand()
            row.ChangeType(Z.enum("ZOSAPI.Editors.MFE.MeritOperandType.TTHI"))
            row.GetCellAt(2).IntegerValue = 1
            row.GetCellAt(3).IntegerValue = 2
            row.Target = float(wd_target)
            row.Weight = float(prof["wd_weight"])
            wd_added = True
        return {"mode": "microscope", "profile": profile,
                "removed_previous_profile_operands": removed,
                "n_mtft_mtfs": n_mtf, "mtf_freq": freq, "mtf_target": target,
                "mtf_weight": float(prof.get("mtf_weight", 0.0)),
                "wd_operand_added": wd_added, "wd_target": wd_target,
                "wd_weight": float(prof.get("wd_weight", 0.0)),
                "constraint_scale": cscale,
                "n_constraints_scaled": n_constraints_scaled,
                "constraint_operand_types": ["CTGT", "CTLT", "ETGT", "PMAG", "REAY"],
                "merit_overrides_applied": {
                    "mtf_weight": mtf_weight, "mtf_target": mtf_target,
                    "wd_weight": wd_weight, "constraint_scale": constraint_scale},
                "note": "Native OPDX/CTGT/CTLT/ETGT/PMAG/REAY operands preserved; "
                        "MTF operands use all wavelengths (wave=0)"}
    n_trac = n_constraint = 0
    for i in range(1, int(mfe.NumberOfOperands) + 1):
        row = mfe.GetOperandAt(i)
        typ = str(row.Type)
        if typ == "TRAC":
            row.Weight = float(row.Weight) * prof["trac_scale"]
            n_trac += 1
        elif typ == "EFFL":
            row.Weight = float(row.Weight) * prof["efl_scale"]
        elif typ in CONSTRAINT_TYPES:
            row.Weight = float(row.Weight) * prof["constraint_scale"]
            if typ == "MNEA":
                row.Target = prof["mnea_target"]
            n_constraint += 1
    fields = (3,) if profile == "mtf_worst" else (1, 2, 3)
    for field in fields:
        for typ in ("MTFT", "MTFS"):
            row = mfe.AddOperand()
            row.ChangeType(Z.enum(f"ZOSAPI.Editors.MFE.MeritOperandType.{typ}"))
            row.GetCellAt(2).IntegerValue = 0
            row.GetCellAt(3).IntegerValue = 2
            row.GetCellAt(4).IntegerValue = field
            row.GetCellAt(5).DoubleValue = 50.0
            row.Target = 1.0
            row.Weight = prof["mtf_weight"]
    row = mfe.AddOperand()
    row.ChangeType(Z.enum("ZOSAPI.Editors.MFE.MeritOperandType.DIST"))
    row.Target = 0.0
    row.Weight = prof["dist_weight"]
    return {"n_trac_scaled": n_trac, "n_constraints_scaled": n_constraint}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zmx", required=True)
    ap.add_argument("--profile", choices=sorted(PROFILES), required=True)
    ap.add_argument("--out-zmx", required=True)
    ap.add_argument("--out-json", required=True)
    ap.add_argument("--seed", required=True)
    ap.add_argument("--mtf-freq", type=float, default=None)
    ap.add_argument("--mtf-target", type=float, default=None)
    ap.add_argument("--wd-target", type=float, default=None)
    ap.add_argument("--mtf-weight", type=float, default=None)
    ap.add_argument("--wd-weight", type=float, default=None)
    ap.add_argument("--constraint-scale", type=float, default=None)
    args = ap.parse_args()
    if Path(args.out_zmx).exists() or Path(args.out_json).exists():
        raise SystemExit("BLOCKED: 输出已存在（不覆盖）")
    meta = {}
    # 先读取 Seed 的规范 MFE（106 行），用于清除 iter3 中累积的旧 MTF/DIST 并恢复原始权重
    with Z.ModelWorkspace(args.seed, mode="standalone") as sw:
        canonical = []
        for i in range(1, int(sw.system.MFE.NumberOfOperands) + 1):
            r = sw.system.MFE.GetOperandAt(i)
            canonical.append({"type": str(r.Type), "weight": float(r.Weight),
                              "target": float(r.Target)})
    with Z.ModelWorkspace(args.zmx, mode="standalone") as ws:
        mfe = ws.system.MFE
        while int(mfe.NumberOfOperands) > len(canonical):
            mfe.RemoveOperandAt(int(mfe.NumberOfOperands))
        if int(mfe.NumberOfOperands) != len(canonical):
            raise SystemExit("BLOCKED: 目标 MFE 行数少于 Seed 规范行数")
        for i, c in enumerate(canonical, start=1):
            row = mfe.GetOperandAt(i)
            if str(row.Type) != c["type"]:
                raise SystemExit(f"BLOCKED: MFE 行序不一致 @{i}: {row.Type} != {c['type']}")
            row.Weight = c["weight"]
            row.Target = c["target"]
        meta = apply_profile(ws.system, args.profile, mtf_freq=args.mtf_freq,
                             mtf_target=args.mtf_target, wd_target=args.wd_target,
                             mtf_weight=args.mtf_weight, wd_weight=args.wd_weight,
                             constraint_scale=args.constraint_scale)
        operands = dump(ws.system.MFE)
        saved = ws.save_as(args.out_zmx)
        meta["original_unchanged"] = ws.original_unchanged()
    # 回读保存后的文件，确认 MFE 实际内容
    with Z.ModelWorkspace(args.out_zmx, mode="standalone") as ws:
        reloaded = dump(ws.system.MFE)
    effective = dict(PROFILES[args.profile])
    if args.mtf_weight is not None:
        effective["mtf_weight"] = float(args.mtf_weight)
    if args.wd_weight is not None:
        effective["wd_weight"] = float(args.wd_weight)
    if args.constraint_scale is not None:
        effective["constraint_scale"] = float(args.constraint_scale)
    if args.mtf_freq is not None and args.profile.startswith("microscope_"):
        effective["mtf_freq"] = float(args.mtf_freq)
    if args.mtf_target is not None and args.profile.startswith("microscope_"):
        effective["mtf_target"] = float(args.mtf_target)
    spec = {
        "schema": "oda.merit_profile/1",
        "profile": args.profile,
        "parameters": effective,
        "source_zmx": str(Path(args.zmx).resolve()),
        "source_sha256": sha_bytes(Path(args.zmx).read_bytes()),
        "merit_zmx": str(Path(args.out_zmx).resolve()),
        "merit_zmx_sha256": sha_bytes(Path(args.out_zmx).read_bytes()),
        "operands_pre_save": operands,
        "operands": reloaded,
        "operand_count": len(reloaded),
        "n_mtft_mtfs": sum(1 for r in reloaded if r["type"] in ("MTFT", "MTFS")),
        "n_trac": sum(1 for r in reloaded if r["type"] == "TRAC"),
        "n_dist": sum(1 for r in reloaded if r["type"] == "DIST"),
        "reload_operand_count": len(reloaded),
        "reload_matches": _same_core(reloaded, operands),
        "meta": meta,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    spec["merit_function_sha256"] = sha_bytes(
        json.dumps(spec["operands"], ensure_ascii=False, sort_keys=True).encode("utf-8"))
    out = Path(args.out_json); out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"profile": args.profile, "operands": len(operands),
                      "mtft_mtfs": spec["n_mtft_mtfs"], "trac": spec["n_trac"],
                      "dist": spec["n_dist"], "reload_matches": spec["reload_matches"],
                      "merit_sha": spec["merit_function_sha256"][:16]},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
