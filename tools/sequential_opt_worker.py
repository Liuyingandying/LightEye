# -*- coding: utf-8 -*-
"""Real OpticStudio/ZOS-API sequential optimization worker for ODA Harness.

Runs a robust multi-stage local optimization on a copy of a sequential ZMX:
  1. ZOS default Merit Function (RMS Wavefront via SEQOptimizationWizard2)
  2. Manufacturability / geometry constraints (CTGT/CTLT/MXSD/TTHI/REAY)
  3. Real FFT-MTF polish (MTFT/MTFS operands) with the same constraints
  4. Real ZOS-API evaluation -> JSON metrics (+ optional contract checks)

The source ZMX is never modified.  All outputs go into ``--out-dir``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COPILOT = ROOT / "resources" / "copilot"
if COPILOT.exists() and str(COPILOT) not in sys.path:
    sys.path.insert(0, str(COPILOT))
from core import zos_session as Z  # noqa: E402
from core import analyses as A  # noqa: E402


def _log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class PausedByUser(Exception):
    """Raised at a cooperative safe point when ODA requests a pause."""


def _pause_flag_path():
    raw = os.environ.get("ODA_PAUSE_FLAG", "").strip()
    return Path(raw) if raw else None


def _check_pause(where: str = "safe point") -> None:
    """Never overwrite a final candidate after the user pressed Pause."""
    p = _pause_flag_path()
    if p is not None and p.exists():
        raise PausedByUser(where)


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _enum_opt(suffix: str, kind: str = "OptimizationCycles"):
    try:
        return Z.enum(f"ZOSAPI.Tools.Optimization.{kind}.{suffix}")
    except Exception:
        return None


def _add(mfe, typ, ints=None, doubles=None, target=0.0, weight=0.0):
    row = mfe.AddOperand()
    row.ChangeType(Z.enum(f"ZOSAPI.Editors.MFE.MeritOperandType.{typ}"))
    for k, v in (ints or {}).items():
        row.GetCellAt(int(k)).IntegerValue = int(v)
    for k, v in (doubles or {}).items():
        row.GetCellAt(int(k)).DoubleValue = float(v)
    row.Target = float(target)
    row.Weight = float(weight)
    return row


def _mf_value(system, typ, ints=None, doubles=None):
    mfe = system.MFE
    n0 = int(mfe.NumberOfOperands)
    row = _add(mfe, typ, ints, doubles, 0.0, 0.0)
    try:
        mfe.CalculateMeritFunction()
        v = float(row.Value)
    except Exception:
        v = float("nan")
    try:
        mfe.RemoveOperandAt(n0 + 1)
    except Exception:
        pass
    return v


def _clear_mfe(mfe):
    """Remove user operands but keep row 1 (ZOS refuses to remove last row)."""
    n = int(mfe.NumberOfOperands)
    for i in range(n, 1, -1):
        mfe.RemoveOperandAt(i)


def _setup(system, args):
    system.UpdateMode = Z.enum("ZOSAPI.LensUpdateMode.AllWindows")
    # The contract and all reported metrics are in millimetres.  Imported
    # legacy Zemax samples may use inches; normalise the lens-unit label
    # before touching fields/thicknesses so ZOS-API wavelengths and analyses
    # are interpreted in the same mm unit system.
    try:
        if str(system.SystemData.Units.LensUnits) != "Millimeters":
            system.SystemData.Units.LensUnits = Z.enum(
                "ZOSAPI.SystemData.ZemaxSystemUnits.Millimeters")
    except Exception:
        pass
    system.SystemData.MaterialCatalogs.AddCatalog("CDGM")
    # wavelengths
    wl = system.SystemData.Wavelengths
    if args.wavelengths.strip():
        want = [float(x) for x in args.wavelengths.split(",") if x.strip()]
        while int(wl.NumberOfWavelengths) > len(want):
            wl.RemoveWavelength(int(wl.NumberOfWavelengths))
        while int(wl.NumberOfWavelengths) < len(want):
            wl.AddWavelength(0.587, 1.0)
        for i, nm in enumerate(want, 1):
            w = wl.GetWavelength(i)
            w.Wavelength = float(nm) / 1000.0
            w.Weight = 1.0
    if args.fnum and args.fnum > 0:
        system.SystemData.Aperture.ApertureType = Z.enum(
            "ZOSAPI.SystemData.ZemaxApertureType.ImageSpaceFNum")
        system.SystemData.Aperture.ApertureValue = float(args.fnum)
    if args.wd and args.wd > 0:
        fld = system.SystemData.Fields
        fld.SetFieldType(Z.enum("ZOSAPI.SystemData.FieldType.ObjectHeight"))
        angles = [float(x) for x in args.field_angles.split(",") if x.strip()]
        while int(fld.NumberOfFields) > len(angles):
            fld.RemoveField(int(fld.NumberOfFields))
        while int(fld.NumberOfFields) < len(angles):
            fld.AddField(0.0, 0.0, 1.0)
        for i, a in enumerate(angles, 1):
            f = fld.GetField(i)
            f.X = 0.0
            f.Y = float(args.wd) * math.tan(math.radians(float(a)))
            f.Weight = 1.0
        system.LDE.GetSurfaceAt(0).Thickness = float(args.wd)


def _geometry(system):
    n = int(system.LDE.NumberOfSurfaces)
    last_img = n - 1
    glass_s, air_s = [], []
    for i in range(1, last_img):
        mat = str(system.LDE.GetSurfaceAt(i).Material or "").strip()
        if mat and mat.upper() not in ("MIRROR",):
            glass_s.append(i)
        elif i != 1:
            air_s.append(i)
    return last_img, glass_s, air_s


def _signed_reay_target(system, last_img, magnitude):
    val = _mf_value(system, "REAY", {2: last_img, 3: 3},
                    {4: 0.0, 5: 1.0, 6: 0.0, 7: 0.0})
    sgn = -1.0 if (isinstance(val, float) and val == val and val < 0) else 1.0
    if not (isinstance(val, float) and val == val) or abs(val) < 1e-9:
        sgn = -1.0  # finite conjugate real image is inverted for positive object height
    return sgn * abs(float(magnitude))


def _add_constraints(system, mfe, args, last_img, glass_s, air_s, weight):
    for i in glass_s:
        _add(mfe, "CTGT", {2: i, 3: 0}, target=float(args.glass_min), weight=weight)
        _add(mfe, "CTLT", {2: i, 3: 0}, target=float(args.glass_max), weight=weight)
    for i in air_s:
        if i == last_img - 1:
            lo, hi = float(args.bfl_min), float(args.bfl_max)
        else:
            lo, hi = float(args.air_min), float(args.air_max)
        _add(mfe, "CTGT", {2: i, 3: 0}, target=lo, weight=weight)
        _add(mfe, "CTLT", {2: i, 3: 0}, target=hi, weight=weight)
    _add(mfe, "TTHI", {2: 1, 3: last_img}, target=float(args.track_target),
         weight=float(args.track_weight))
    _add(mfe, "MXSD", {2: 1, 3: last_img}, target=float(args.max_sd),
         weight=weight)
    tgt = _signed_reay_target(system, last_img, args.reay_target)
    _add(mfe, "REAY", {2: last_img, 3: 3}, {4: 0.0, 5: 1.0, 6: 0.0, 7: 0.0},
         target=tgt, weight=float(args.reay_weight))
    return tgt


def _make_variables(system, last_img):
    radii = []
    for i in range(2, last_img):
        su = system.LDE.GetSurfaceAt(i)
        try:
            rv = float(su.RadiusCell.Value)
            if abs(rv) > 1e-9 and abs(rv) < 1e9:
                radii.append(i)
        except Exception:
            pass
    thick = list(range(2, last_img))
    for i in radii:
        system.LDE.GetSurfaceAt(i).RadiusCell.MakeSolveVariable()
    for i in thick:
        system.LDE.GetSurfaceAt(i).ThicknessCell.MakeSolveVariable()
    return radii, thick


def _run_lo(system, args, label):
    tool = system.Tools.OpenLocalOptimization()
    try:
        tool.Algorithm = Z.enum("ZOSAPI.Tools.Optimization.OptimizationAlgorithm.DampedLeastSquares")
    except Exception:
        pass
    cyc = _enum_opt(f"Fixed_{int(args.cycles)}_Cycles")
    if cyc is not None:
        tool.Cycles = cyc
    t0 = time.time()
    try:
        status = str(tool.RunAndWaitWithTimeout(float(args.timeout)))
    except Exception as exc:  # noqa: BLE001
        status = f"ERR {type(exc).__name__}: {exc}"
    elapsed = round(time.time() - t0, 1)
    succ = bool(getattr(tool, "Succeeded", False))
    merit = float(getattr(tool, "CurrentMeritFunction", 0.0) or 0.0)
    nvars = int(getattr(tool, "Variables", 0) or 0)
    try:
        tool.Close()
    except Exception:
        pass
    _log(f"[{label}] status={status} succeeded={succ} "
         f"merit={merit:.6g} vars={nvars} elapsed={elapsed}s")
    return {"label": label, "status": status, "succeeded": succ,
            "merit": merit, "elapsed_s": elapsed}


def _stage_cfg(stage, args):
    import copy
    a = copy.copy(args)
    if stage == "wavefront":
        a.constraint_weight = 100.0
        a.track_weight = 2.0
        a.reay_weight = 500.0
        a.reay_target = 0.875
    elif stage == "mtf":
        a.constraint_weight = 100.0
        a.track_weight = 2.0
        a.reay_weight = 5000.0
        a.reay_target = 0.88
    elif stage == "mtf_refine":
        a.constraint_weight = float(args.constraint_weight)
        a.track_weight = float(args.track_weight)
        a.reay_weight = 5000.0
        a.reay_target = 0.88
    return a


def _stage_wavefront(system, args):
    mfe = system.MFE
    wiz = mfe.SEQOptimizationWizard2
    try:
        wiz.Criterion = Z.enum("ZOSAPI.Wizards.CriterionTypes.Wavefront")
        wiz.Type = Z.enum("ZOSAPI.Wizards.OptimizationTypes.RMS")
        wiz.Reference = Z.enum("ZOSAPI.Wizards.ReferenceTypes.Centroid")
        wiz.UseAllFields = True
        wiz.Rings = 3
    except Exception as exc:  # noqa: BLE001
        _log("wizard setting warning:", exc)
    wiz.Apply()
    last_img, glass_s, air_s = _geometry(system)
    _add_constraints(system, mfe, args, last_img, glass_s, air_s, float(args.constraint_weight))
    _make_variables(system, last_img)
    _log("wavefront MFE operands:", int(mfe.NumberOfOperands),
         "merit:", mfe.CalculateMeritFunction())
    return _run_lo(system, args, "wavefront")


def _stage_mtf(system, args, label):
    mfe = system.MFE
    _clear_mfe(mfe)
    last_img, glass_s, air_s = _geometry(system)
    _add_constraints(system, mfe, args, last_img, glass_s, air_s, float(args.constraint_weight))
    spec = []
    for part in args.mtf_weights.split(","):
        if part.strip():
            fq, wt = part.split(":")
            spec.append((float(fq), float(wt)))
    nfields = int(system.SystemData.Fields.NumberOfFields)
    for f in range(1, nfields + 1):
        for fq, wt in spec:
            for typ in ("MTFT", "MTFS"):
                _add(mfe, typ, {2: 0, 3: 0, 4: f}, {5: fq}, target=1.0, weight=wt)
    _make_variables(system, last_img)
    _log(f"{label} MFE operands:", int(mfe.NumberOfOperands),
         "merit:", mfe.CalculateMeritFunction())
    return _run_lo(system, args, label)


def _eval_surfaces(system):
    rows = []
    n = int(system.LDE.NumberOfSurfaces)
    for i in range(n):
        su = system.LDE.GetSurfaceAt(i)
        def fl(v):
            try:
                f = float(v)
                return f if math.isfinite(f) else None
            except Exception:
                return None
        try:
            cat = str(su.MaterialCatalog or "")
        except Exception:
            cat = ""
        rows.append({
            "index": i, "type": str(su.Type),
            "radius": fl(su.RadiusCell.Value),
            "thickness": fl(su.ThicknessCell.Value),
            "material": str(su.Material or ""),
            "material_catalog": cat,
            "semi_diameter": fl(su.SemiDiameterCell.Value),
            "is_stop": bool(su.IsStop),
        })
    return rows


def _evaluate(system, args, contract=None):
    last_img = int(system.LDE.NumberOfSurfaces) - 1
    surfaces = _eval_surfaces(system)
    lens_surfs = [s for s in surfaces[1:last_img] if s["index"] >= 1]
    max_sd = max((s["semi_diameter"] or 0.0) for s in lens_surfs)
    track = sum((s["thickness"] or 0.0) for s in surfaces[1:last_img + 1]
                if s["index"] >= 1 and s["index"] < last_img)
    glasses = sorted({(s["material"], s["material_catalog"]) for s in surfaces
                      if s["material"]})
    aspheres = [s["index"] for s in surfaces
                if "standard" not in s["type"].lower()]
    # MTF
    mtf_doc = A.mtf(system, max_freq=80.0)
    mtf_at = {}
    for fq in (20, 30, 40, 50):
        rows = A.mtf_at(mtf_doc, float(fq))
        mtf_at[str(int(fq))] = rows
    fc = A.field_curvature_distortion(system)
    ast = A.astigmatism_report(fc)
    first_series = fc["series"][0] if fc.get("series") else {}
    def last(key):
        v = first_series.get(key) or []
        return v[-1] if isinstance(v, list) and v else None
    reay = _mf_value(system, "REAY", {2: last_img, 3: 3},
                     {4: 0.0, 5: 1.0, 6: 0.0, 7: 0.0})
    dist = _mf_value(system, "DIST", {2: 0, 3: 3, 4: 0})
    efl = _mf_value(system, "EFFL", {3: 3})
    wfno = _mf_value(system, "WFNO", {3: 3})
    image_h = abs(float(reay)) if isinstance(reay, float) and reay == reay else None
    max_astig = None
    if ast.get("per_wavelength"):
        max_astig = max(abs(r.get("max_astigmatism_mm") or 0.0)
                        for r in ast["per_wavelength"])
    out = {
        "schema": "oda.sequential_metrics/1",
        "lens_units": str(system.SystemData.Units.LensUnits),
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "evaluation": "real ZOS-API 2024 R1 (OpticStudio)",
        "efl_mm": efl, "working_fno": wfno,
        "image_height_mm": image_h,
        "distortion_pct": dist,
        "max_astigmatism_mm": max_astig,
        "mtf_at_lpmm": mtf_at,
        "field_curve_distortion": fc,
        "astigmatism": ast,
        "surfaces": surfaces,
        "n_surfaces": len(surfaces),
        "n_glass_elements": sum(1 for s in surfaces if s["material"]),
        "glasses": [{"material": m, "catalog": c} for m, c in glasses],
        "all_glasses_domestic": bool(glasses) and all(
            ("CDGM" in (c or "").upper()) for _, c in glasses),
        "aspheres_or_nonstandard": aspheres,
        "max_semi_diameter_mm": max_sd,
        "max_diameter_mm": 2.0 * max_sd,
        "total_track_mm": track,
        "stop_surface": int(system.LDE.StopSurface),
        "field_type": str(system.SystemData.Fields.GetFieldType()),
        "fields": [{"x": float(system.SystemData.Fields.GetField(i).X),
                    "y": float(system.SystemData.Fields.GetField(i).Y),
                    "weight": float(system.SystemData.Fields.GetField(i).Weight)}
                   for i in range(1, int(system.SystemData.Fields.NumberOfFields) + 1)],
        "wavelengths_nm": [round(float(system.SystemData.Wavelengths.GetWavelength(i).Wavelength)
                                 * 1000.0, 4)
                           for i in range(1, int(system.SystemData.Wavelengths.NumberOfWavelengths) + 1)],
        "aperture": [str(system.SystemData.Aperture.ApertureType),
                     float(system.SystemData.Aperture.ApertureValue)],
    }
    # contract checks (only for keys present in contract parameters)
    checks = []
    params = (contract or {}).get("parameters") or {}
    def cnum(key):
        cell = params.get(key)
        if not isinstance(cell, dict):
            return None
        try:
            return float(cell.get("value"))
        except (TypeError, ValueError):
            return None
    if contract:
        # MTF at contract frequency (worst T/S over all fields)
        fq = cnum("mtf_freq_lp_mm") or 50.0
        req = cnum("mtf_min")
        if req is not None:
            # evaluate exactly at contract frequency
            rows = A.mtf_at(mtf_doc, fq)
            worst = min(min(float(r["T"]), float(r["S"])) for r in rows
                        if r.get("T") is not None and r.get("S") is not None)
            checks.append({"key": "mtf_min", "target": f"{req}@{fq:g}",
                           "measured": round(worst, 4),
                           "status": "PASS" if worst >= req else "FAIL"})
        dist_req = cnum("distortion_max_pct")
        if dist_req is not None and dist == dist:
            checks.append({"key": "distortion_max_pct", "target": dist_req,
                           "measured": round(abs(float(dist)), 3),
                           "status": "PASS" if abs(float(dist)) <= dist_req else "FAIL"})
        for key, val, mode in (
                ("image_height_mm", image_h, "ge"),
                ("track_max_mm", track, "le"),
                ("max_diameter_mm", 2.0 * max_sd, "le")):
            reqv = cnum(key)
            if reqv is not None and val is not None:
                ok = (val >= reqv) if mode == "ge" else (val <= reqv)
                checks.append({"key": key, "target": reqv,
                               "measured": round(float(val), 4),
                               "status": "PASS" if ok else "FAIL"})
        diag = cnum("sensor_diagonal_mm")
        if diag is not None and image_h is not None:
            need = diag / 2.0
            checks.append({"key": "cover_sensor_diagonal", "target": round(need, 4),
                           "measured": round(image_h, 4),
                           "status": "PASS" if image_h >= need else "FAIL"})
        checks.append({"key": "domestic_glass_only", "target": True,
                       "measured": out["all_glasses_domestic"],
                       "status": "PASS" if out["all_glasses_domestic"] else "FAIL"})
    out["contract_checks"] = checks
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--contract", default="")
    ap.add_argument("--wd", type=float, default=30.0)
    ap.add_argument("--fnum", type=float, default=3.8)
    ap.add_argument("--field-angles", default="0,35,50")
    ap.add_argument("--wavelengths", default="486.1327,546.074,587.5618,656.2725")
    ap.add_argument("--glass-min", type=float, default=0.15)
    ap.add_argument("--glass-max", type=float, default=1.5)
    ap.add_argument("--air-min", type=float, default=0.03)
    ap.add_argument("--air-max", type=float, default=2.5)
    ap.add_argument("--bfl-min", type=float, default=0.3)
    ap.add_argument("--bfl-max", type=float, default=4.0)
    ap.add_argument("--max-sd", type=float, default=2.2)
    ap.add_argument("--track-target", type=float, default=14.0)
    ap.add_argument("--track-weight", type=float, default=200.0)
    ap.add_argument("--constraint-weight", type=float, default=200000.0)
    ap.add_argument("--reay-target", type=float, default=0.88)
    ap.add_argument("--reay-weight", type=float, default=5000.0)
    ap.add_argument("--mtf-weights", default="20:30,30:25,40:15,50:6")
    ap.add_argument("--cycles", type=int, default=50)
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--stages", default="wavefront,mtf,mtf")
    ap.add_argument("--no-setup", action="store_true")
    args = ap.parse_args()

    seed = Path(args.seed).resolve()
    outdir = Path(args.out_dir).resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    contract = None
    if args.contract:
        try:
            contract = json.loads(Path(args.contract).read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            _log("contract read warning:", exc)
    report = {"schema": "oda.sequential_opt/1",
              "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
              "seed": str(seed), "seed_sha256": _sha(seed), "args": vars(args),
              "stages": [], "stages_done": []}
    t0 = time.time()
    try:
        with Z.ModelWorkspace(str(seed)) as ws:
            s = ws.system
            if not args.no_setup:
                _setup(s, args)
            _check_pause("before stages")
            stages = [x.strip() for x in args.stages.split(",") if x.strip()]
            for idx, st in enumerate(stages, 1):
                _check_pause(f"before stage {st}")
                st_args = _stage_cfg(st, args)
                if st == "wavefront":
                    info = _stage_wavefront(s, st_args)
                elif st in ("mtf", "mtf_refine"):
                    info = _stage_mtf(s, st_args, f"{st}{idx}")
                else:
                    raise SystemExit(f"unknown stage: {st}")
                report["stages"].append(info)
                _check_pause(f"before saving stage {st}")
                stage_path = outdir / f"stage{idx}_{st}.zmx"
                ws.save_as(str(stage_path))
                report["stages_done"].append(str(stage_path))
                _check_pause(f"before evaluating stage {st}")
                metrics_i = _evaluate(s, args, contract=None)
                _log(f"[{st}] effl={metrics_i.get('efl_mm')} "
                     f"imgH={metrics_i.get('image_height_mm')} "
                     f"dist={metrics_i.get('distortion_pct')} "
                     f"mtf20={metrics_i['mtf_at_lpmm'].get('20')}")
                (outdir / f"stage{idx}_{st}_metrics.json").write_text(
                    json.dumps(metrics_i, ensure_ascii=False, indent=1), encoding="utf-8")
            _check_pause("before final save")
            final_path = outdir / "final_design.zmx"
            ws.save_as(str(final_path))
            _check_pause("before final evaluation")
            metrics = _evaluate(s, args, contract=contract)
            metrics["final_design"] = str(final_path)
            metrics["final_design_sha256"] = _sha(final_path)
            metrics["original_unchanged"] = ws.original_unchanged()
            (outdir / "zemax_metrics.json").write_text(
                json.dumps(metrics, ensure_ascii=False, indent=1), encoding="utf-8")
            report["final_design"] = str(final_path)
            report["final_sha256"] = metrics["final_design_sha256"]
            report["original_unchanged"] = ws.original_unchanged()
            _log("FINAL", json.dumps({
                "efl_mm": metrics.get("efl_mm"),
                "working_fno": metrics.get("working_fno"),
                "image_height_mm": metrics.get("image_height_mm"),
                "distortion_pct": metrics.get("distortion_pct"),
                "max_astigmatism_mm": metrics.get("max_astigmatism_mm"),
                "max_diameter_mm": metrics.get("max_diameter_mm"),
                "total_track_mm": metrics.get("total_track_mm"),
                "glasses": metrics.get("glasses"),
                "all_glasses_domestic": metrics.get("all_glasses_domestic"),
                "contract_checks": metrics.get("contract_checks"),
            }, ensure_ascii=False))
            _log("MTF", json.dumps(metrics.get("mtf_at_lpmm", {}), ensure_ascii=False))
    except PausedByUser as exc:
        report["elapsed_s"] = round(time.time() - t0, 1)
        report["paused"] = True
        report["pause_safe_point"] = str(exc)
        (outdir / "paused.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        _log("PAUSED at", exc, "— 已保留现有最终设计与阶段检查点")
        return 75
    report["elapsed_s"] = round(time.time() - t0, 1)
    (outdir / "opt_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    _log("saved", outdir / "final_design.zmx", "sha", report["final_sha256"])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        try:
            Z.close()
        except Exception:
            pass
