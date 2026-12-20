# -*- coding: utf-8 -*-
"""Create an ODA analysis bundle using the real Optiland open-source engine.

Produces the same version-directory layout as the Zemax ingest pipeline
(model.zmx, osd.json, analyses.json, metrics.json, prescription.txt, log.txt,
plus engine.json) so ODA's existing imaging-analysis pages can display
open-source results without Zemax.  Every file records engine provenance.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import optiland_backend as B  # noqa: E402


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _write(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def _mtf_curves(optic, max_freq: float = 100.0):
    from optiland.mtf import FFTMTF, GeometricMTF
    try:
        m = FFTMTF(optic, fields="all", wavelength="primary",
                   num_rays=128, max_freq=max_freq)
        kind = "fft_mtf"
        note = "Optiland FFTMTF (primary wavelength, open-source engine)"
    except Exception as exc1:  # noqa: BLE001
        try:
            m = GeometricMTF(optic, fields="all", wavelength="primary",
                             num_rays=64, max_freq=max_freq)
            kind = "geometric_mtf"
            note = f"Optiland GeometricMTF (FFT unavailable: {type(exc1).__name__}: {exc1})"
        except Exception as exc2:  # noqa: BLE001
            return {"kind": "mtf_unavailable", "fields": [],
                    "engine_note": f"FFT failed: {exc1}; Geometric failed: {exc2}"}
    coords = []
    try:
        coords = B._physical_fields(optic)
    except Exception:
        pass
    fields = []
    for i in range(len(m.mtf)):
        ft = np.asarray(m.freq_tang[i], dtype=float)
        T = np.asarray(m.mtf[i][0], dtype=float)
        S = np.asarray(m.mtf[i][1], dtype=float)
        grid = np.linspace(0.0, max_freq, 81)
        c = coords[i] if i < len(coords) else (0.0, 0.0)
        fields.append({
            "series_index": i,
            "description": f"视场 {i + 1}: y={float(c[1]):.4g} ({'角度 deg' if 'angle' in B._field_type_to_str(optic) else '高度 mm'})",
            "labels": ["子午", "弧矢"],
            "freq_lpmm": [round(float(x), 4) for x in grid],
            "T": [round(float(np.interp(x, ft, T)), 5) for x in grid],
            "S": [round(float(np.interp(x, ft, S)), 5) for x in grid],
            "field_x": float(c[0]), "field_y": float(c[1]),
        })
    return {"kind": kind, "x_label": "spatial frequency (lp/mm)", "y_label": "MTF",
            "max_freq_lpmm": max_freq, "sample_size": "optiland",
            "engine_note": note, "fields": fields}


def build_bundle(zmx: Path, out_dir: Path, osd_in: Path | None = None,
                 mtf_freq: float = 50.0, contract: dict | None = None) -> dict:
    started = time.time()
    zmx = Path(zmx).resolve()
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    metric_copy = out_dir / "model.zmx"
    shutil.copy2(zmx, metric_copy)
    optic = B.load_optic(zmx, osd_in)
    metrics = B.analyze_optic(optic, zmx, mtf_freq=mtf_freq, contract=contract, num_rays=128,
                              include_points=True)
    osd_in_doc = None
    if osd_in and Path(osd_in).exists():
        try:
            osd_in_doc = json.loads(Path(osd_in).read_text(encoding="utf-8"))
        except Exception:
            osd_in_doc = None
    g = metrics
    fields_osd = []
    max_y = max((abs(float(f["y"])) for f in g.get("fields") or []), default=0.0) or 1.0
    for i, f in enumerate(g.get("fields") or []):
        fields_osd.append({
            "index": i + 1, "x": f.get("x", 0.0), "y": f.get("y", 0.0),
            "weight": f.get("weight", 1.0),
            "type": ("Angle" if g.get("field_type") == "angle" else "ObjectHeight"),
            "normalized_y": round(abs(float(f.get("y", 0.0))) / max_y, 6),
        })
    waves_osd = []
    for i, w in enumerate(g.get("wavelengths") or []):
        waves_osd.append({"index": i + 1, "nm": round(float(w["um"]) * 1000.0, 4),
                          "weight": float(w.get("weight", 1.0)),
                          "primary": bool(w.get("is_primary"))})
    zpos = []
    acc = 0.0
    for s in g.get("surfaces") or []:
        zpos.append(round(acc, 6))
        length = float(s.get("thickness") or 0.0)
        if math.isfinite(length):
            acc += length
    surfaces_osd = []
    for i, s in enumerate(g.get("surfaces") or []):
        r = s.get("radius")
        is_plane = r is None
        mat = s.get("material") or ""
        surfaces_osd.append({
            "index": i, "type": "Standard",
            "comment": "", "is_stop": bool(s.get("is_stop")),
            "radius": (None if is_plane else float(r)), "is_plane": is_plane,
            "thickness": (float(s.get("thickness") or 0.0)
                          if math.isfinite(float(s.get("thickness") or 0.0)) else None),
            "material": mat,
            "semi_diameter": s.get("semi_diameter"),
            "conic": 0.0,
            "solve": {"radius": "Fixed", "thickness": "Fixed", "semi_diameter": "Fixed"},
            "global": {"R": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
                       "offset": [0.0, 0.0, round(zpos[i], 6)]},
            "asphere": None, "paraxial": None,
            "aperture": {"type": "None", "value": 0.0},
            "glass": ({"name": mat, "catalog": (s.get("catalog") or "")} if mat else None),
        })
    elements = []
    for i, s in enumerate(g.get("surfaces") or []):
        if s.get("material") and i + 1 < len(g.get("surfaces") or []):
            elements.append({
                "segment_index": len(elements), "first_surface": i,
                "last_surface": i + 1, "material": s.get("material"),
                "catalog": s.get("catalog") or "",
                "thickness": float(s.get("thickness") or 0.0),
                "semi_diameter": s.get("semi_diameter") or 0.0,
                "comment": "", "cemented_before": False,
                "cemented_after": False, "cement_group": len(elements),
            })
    eng = metrics.get("engine") or B.engine_info()
    osd = {
        "schema_version": "oda.osd/1",
        "generated_at": _now(),
        "source": {"file": str(zmx), "sha256": metrics.get("source_sha256", ""),
                   "title": "", "zemax_version": "", "api_version": ""},
        "system": {
            "aperture": {"type": g["aperture"]["type"], "value": g["aperture"]["value"],
                         "apodization": "Uniform"},
            "fields": fields_osd, "wavelengths": waves_osd,
            "stop_surface": g.get("stop_surface"),
            "units": {"length": "mm", "wavelength": "nm", "system": "Optiland"},
            "field_type": g.get("field_type", "angle"),
            "first_order": {"efl_mm": g.get("efl_mm"), "working_fno": g.get("working_fno"),
                            "magnification": g.get("magnification"),
                            "image_height_mm": g.get("image_height_mm")},
        },
        "surfaces": surfaces_osd, "elements": elements,
        "cemented_groups": [],
        "geometry": {"total_track_mm": g.get("total_track_mm"),
                     "z_positions": zpos,
                     "max_semi_diameter": g.get("max_semi_diameter_mm")},
        "diagnostics": {"engine": eng, "provenance": metrics.get("provenance"),
                        "note": "Generated by Optiland open-source backend; not Zemax ingest."},
    }
    curves = _mtf_curves(optic, max_freq=max(100.0, float(mtf_freq) * 1.5))
    fcd_series = []
    try:
        from optiland.analysis import Distortion
        dist_obj = Distortion(optic)
        max_field_abs = float(optic.fields.max_field)
        for wi, arr in enumerate(dist_obj.data):
            vals = np.asarray(arr, dtype=float).ravel()
            n = len(vals)
            if n == 0:
                continue
            heights = (max_field_abs * np.linspace(1e-10, 1, n)).round(6).tolist()
            wl_um = (float(optic.wavelengths[wi].value)
                     if wi < len(optic.wavelengths) else None)
            fcd_series.append({
                "series_index": wi,
                "description": f"Optiland Distortion ({wl_um} µm, {dist_obj.distortion_type})",
                "labels": ["畸变 %"],
                "height_mm": heights,  # Legacy consumer key. Use field_unit for labels.
                "field_coordinate": "physical",
                "field_unit": "deg" if g.get("field_type") == "angle" else "mm",
                "tangential_shift_mm": [],
                "sagittal_shift_mm": [],
                "real_height_mm": [],
                "ref_height_mm": [],
                "distortion_pct": [round(float(x), 6) for x in vals],
            })
    except Exception as exc:  # noqa: BLE001
        fcd_series = []
        fcd_err = f"{type(exc).__name__}: {exc}"
    else:
        fcd_err = ""
    spot = g.get("spot") or {}
    spot_ana = {
        "kind": "spot", "fields": [], "error": spot.get("error", ""),
        "point_sampling": {
            "engine": "Optiland SpotDiagram", "reference": "field_centroid",
            "num_rings": spot.get("num_rings"), "wave_index_base": 1,
        },
    }
    for f in spot.get("fields", []):
        per_wl = [{**pw, "geo_um": pw.get("geom_um")}
                  for pw in f.get("per_wavelength", [])]
        spot_ana["fields"].append({"field": f["field_index"] + 1,
                                   "rms_um": f.get("rms_um"), "per_wavelength": per_wl})
    ana = {
        "images": {}, "timings": {"total": metrics.get("elapsed_s")},
        "mtf": curves,
        "fcd": {"kind": "field_curvature_distortion",
                "series": fcd_series,
                "error": fcd_err,
                "summary": {"max_distortion_pct": g.get("distortion_pct"),
                            "note": "Distortion curve is real Optiland Distortion output; field curvature shift is not provided by this open-source bundle."}},
        "spot": spot_ana,
        "ray_fan": {"kind": "ray_fan", "series": []},
        "wavefront": {"kind": "wavefront_map", "grids": [],
                      "header": [f"Optiland OPD RMS = {g.get('wavefront', {}).get('opd_rms_waves')} waves (on-axis, primary wavelength)",
                                 "engine: Optiland (open-source); not Zemax FFTR"]},
        "encircled_energy": {"kind": "encircled_energy", "series": []},
        "astigmatism": {"per_wavelength": []},
        "engine": eng, "provenance": metrics.get("provenance"),
    }
    contract_checks = metrics.get("contract_checks") or []
    # Real mid-frequency MTF derived from the Optiland curve tables (if available).
    mtf_mid = None
    try:
        fields_curves = curves.get("fields") or []
        vals = []
        for fc in fields_curves:
            ft = fc.get("freq_lpmm") or []
            tt = fc.get("T") or []
            if ft and tt:
                vals.append(float(np.interp(50.0, ft, tt)))
        if vals:
            mtf_mid = round(min(vals), 5)
    except Exception:
        mtf_mid = None
    metrics_out = {
        "schema": "oda.optiland_bundle_metrics/1",
        "engine": eng,
        "provenance": metrics.get("provenance"),
        "source_file": str(zmx), "sha256": metrics.get("source_sha256"),
        "contract_checks": contract_checks,
        "contract_checks_status": (
            "PASS" if contract_checks and all(c.get("status") == "PASS" for c in contract_checks)
            else ("FAIL" if any(c.get("status") == "FAIL" for c in contract_checks)
                  else ("UNVERIFIED" if contract_checks else "NO_CONTRACT"))),
        "efl_mm": g.get("efl_mm"), "working_fno": g.get("working_fno"),
        "image_height_mm": g.get("image_height_mm"),
        "first_order": {"efl": g.get("efl_mm"), "working_fno": g.get("working_fno"),
                        "pmag": g.get("magnification"), "enpd": g.get("enpd")},
        "distortion_pct": g.get("distortion_pct"),
        "distortion_max_pct": g.get("distortion_pct"),
        "max_distortion_pct": (abs(float(g["distortion_pct"])) if g.get("distortion_pct") is not None else None),
        "max_astigmatism_mm": None,
        "max_diameter_mm": g.get("max_diameter_mm"),
        "max_semi_diameter_mm": g.get("max_semi_diameter_mm"),
        "total_track_mm": g.get("total_track_mm"),
        "n_surfaces": g.get("n_surfaces"),
        "n_glass_elements": g.get("n_glass_elements"),
        "n_elements": g.get("n_glass_elements"),
        "glasses": [x.get("material") for x in g.get("glasses") or []],
        "glass_details": g.get("glasses"),
        "lens_units": "mm",
        "aperture": osd["system"]["aperture"],
        "field_heights": [f["y"] for f in fields_osd],
        "wavelengths_nm": [w["nm"] for w in waves_osd],
        "rms_worst_um": g.get("rms_worst_um"),
        "spot_worst_rms_um": g.get("rms_worst_um"),
        "mtf_mid_worst_T": mtf_mid,
        "wavefront_rms_waves": (g.get("wavefront") or {}).get("opd_rms_waves"),
        "timings": {"total": metrics.get("elapsed_s")},
        "engine_provenance": metrics.get("provenance"),
        "note": "Real Optiland open-source computation; not Zemax/OpticStudio output.",
    }
    _write(out_dir / "osd.json", osd)
    _write(out_dir / "analyses.json", ana)
    _write(out_dir / "metrics.json", metrics_out)
    _write(out_dir / "engine.json", {"engine": eng, "provenance": metrics.get("provenance")})
    lines = ["Optiland open-source prescription (mm, refractive indices at primary wavelength)",
             "surface  radius(mm)        thickness(mm)   material        semi_diameter(mm)"]
    for i, s in enumerate(g.get("surfaces") or []):
        r = "INF" if s.get("radius") is None else f"{float(s['radius']):.6f}"
        lines.append(f"{i:>4d}  {r:>14s}  {float(s.get('thickness') or 0):12.6f}  "
                     f"{(s.get('material') or 'AIR'):14s}  "
                     f"{(s.get('semi_diameter') if s.get('semi_diameter') is not None else 0):10.5f}")
    (out_dir / "prescription.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out_dir / "log.txt").write_text(
        f"Optiland bundle generated at {_now()}\nengine: {eng}\nelapsed_s: {round(time.time() - started, 2)}\n",
        encoding="utf-8")
    return {"bundle": str(out_dir), "engine": eng, "metrics": metrics_out}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zmx", required=True)
    ap.add_argument("--osd", default="")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--mtf-freq", type=float, default=50.0)
    ap.add_argument("--contract", default="")
    args = ap.parse_args()
    contract = None
    if args.contract:
        contract = json.loads(Path(args.contract).read_text(encoding="utf-8"))
    res = build_bundle(Path(args.zmx), Path(args.out_dir),
                       Path(args.osd) if args.osd else None, args.mtf_freq,
                       contract=contract)
    print(json.dumps({"ok": True, "bundle": res["bundle"],
                      "engine": res["engine"]["id"],
                      "efl_mm": res["metrics"].get("efl_mm"),
                      "rms_worst_um": res["metrics"].get("rms_worst_um")},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
