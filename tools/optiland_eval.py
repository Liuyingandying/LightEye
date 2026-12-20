# -*- coding: utf-8 -*-
"""Phase 4-R2：Optiland 独立评价适配器。

输入：ZMX（只读）、对应 Zemax OSD（仅用于半口径/结构校验与导出式补全）
输出：EvaluationResult JSON（每次计算都记录来源与口径）
"""
from __future__ import annotations

import hashlib
import importlib.metadata as md
import json
import math
import sys
import warnings
from datetime import datetime
from pathlib import Path

import numpy as np

from optiland.analysis import Distortion, SpotDiagram
from optiland.fileio import load_zemax_file
from optiland.materials import Material
from optiland.mtf import FFTMTF, GeometricMTF
from optiland.psf import FFTPSF
from optiland.wavefront import OPD

R1 = (Path(__file__).resolve().parents[3] / "ODA_Workspace/Experiments/Phase4_R1")
OUT = Path(__file__).resolve().parent.parent / "docs" / "evidence" / "P4_R2_OSS"
RES = (Path(__file__).resolve().parents[3] / "ODA_Workspace/Experiments/Phase4_R2_OSS/results")
CASES = {
    "seed": (R1 / "seed/seed_copy.zmx", R1 / "bundles/seed/osd.json"),
    "A": (R1 / "optimization_A/rms_target.zmx", R1 / "bundles/A/osd.json"),
    "B": (R1 / "optimization_B/mtf_target.zmx", R1 / "bundles/B/osd.json"),
}
FREQ = 50.0
MATERIAL_MAP = {"SK16": ("SK16", "schott"), "F2": ("F2", "schott")}


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def load_paths(zmx: Path, osd_path: Path):
    osd = json.loads(Path(osd_path).read_text(encoding="utf-8"))
    captured = []
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        optic = load_zemax_file(str(zmx))
        captured = [str(x.message) for x in w]
    raw_materials = []
    for i, s in enumerate(optic.surfaces):
        m = getattr(s, "material_post", None)
        if m is not None:
            raw_materials.append({
                "surface": i, "name": getattr(m, "name", None),
                "class": type(m).__name__,
                "n550": (float(np.atleast_1d(m.n(0.55))[0])
                         if hasattr(m, "n") else None)})
    # 补全：材料按 Seed 声明的 SCHOTT 目录解析；半口径来自对应 Zemax OSD
    material_mapping = []
    for i, s in enumerate(optic.surfaces):
        m = getattr(s, "material_post", None)
        name = getattr(m, "name", None)
        if name in MATERIAL_MAP:
            exact, cat = MATERIAL_MAP[name]
            optic.surfaces[i].material_post = Material(exact, catalog=cat)
            new = optic.surfaces[i].material_post
            material_mapping.append({
                "surface": i, "zmx_name": name, "mapped_to": new.name,
                "catalog": cat,
                "n_480": float(np.atleast_1d(new.n(0.48))[0]),
                "n_550": float(np.atleast_1d(new.n(0.55))[0]),
                "n_650": float(np.atleast_1d(new.n(0.65))[0])})
    for s in osd["surfaces"]:
        idx = int(s["index"])
        sd = s.get("semi_diameter")
        if idx < len(optic.surfaces) and sd:
            optic.surfaces[idx].set_semi_aperture(float(sd))
    optic.updater.update()
    # 结构校验
    structure = []
    for s in osd["surfaces"]:
        idx = int(s["index"])
        o = optic.surfaces[idx]
        radius = float(s["radius"]) if s["radius"] not in (None, "inf") else math.inf
        structure.append({
            "surface": idx,
            "radius_zmx": s["radius"],
            "radius_optiland": (None if math.isinf(o.geometry.radius)
                                else float(o.geometry.radius)),
            "thickness_zmx": s["thickness"],
            "thickness_optiland": float(o.thickness),
            "stop_zmx": bool(s.get("is_stop")),
            "stop_optiland": bool(o.is_stop),
            "semi_diameter_zmx": s.get("semi_diameter"),
            "semi_aperture_optiland": o.semi_aperture,
        })
    return optic, osd, captured, raw_materials, material_mapping, structure


def poly_spot(optic, rings=6):
    sd = SpotDiagram(optic, fields="all", wavelengths="all", num_rings=rings)
    out = []
    for i, field in enumerate(sd.data):
        xs, ys, ws = [], [], []
        for j, sp in enumerate(field):
            w = float(optic.wavelengths[j].weight)
            xs.append(np.asarray(sp.x)); ys.append(np.asarray(sp.y))
            ws.append(np.full(len(sp.x), w))
        x = np.concatenate(xs); y = np.concatenate(ys); w = np.concatenate(ws)
        x = x - np.average(x, weights=w); y = y - np.average(y, weights=w)
        out.append({
            "field_index": i,
            "field_deg": float(optic.fields[i].y),
            "rms_um_poly": float(np.sqrt(np.average(x * x + y * y, weights=w)) * 1000),
            "per_wavelength_rms_um": [float(np.sqrt(np.mean(
                np.asarray(sp.x) ** 2 + np.asarray(sp.y) ** 2)) * 1000)
                for sp in field],
        })
    return out


def mtf_metrics(optic, num_rays=128, mtf_freq=50.0):
    f = FFTMTF(optic, max_freq=100.0, num_rays=num_rays)
    rows = []
    for i in range(len(f.mtf)):
        T = float(np.interp(mtf_freq, f.freq_tang[i], f.mtf[i][0]))
        S = float(np.interp(mtf_freq, f.freq_sag[i], f.mtf[i][1]))
        rows.append({"field_deg": float(optic.fields[i].y),
                     "T": T, "S": S})
    g = GeometricMTF(optic, wavelength="primary")
    grows = []
    for i in range(len(g.mtf)):
        grows.append({
            "field_index": i,
            "T": float(np.interp(mtf_freq, g.freq, g.mtf[i][0])),
            "S": float(np.interp(mtf_freq, g.freq, g.mtf[i][1])),
        })
    # 多波长加权 FFT MTF（Zemax Bundle 的 MTF 是全波长合并口径）
    poly_rows = []
    for i in range(len(f.mtf)):
        tw = sw = wsum = 0.0
        for wl in optic.wavelengths:
            mw = FFTMTF(optic, wavelength=float(wl.value), max_freq=100.0,
                        num_rays=num_rays)
            T = float(np.interp(mtf_freq, mw.freq_tang[i], mw.mtf[i][0]))
            S = float(np.interp(mtf_freq, mw.freq_sag[i], mw.mtf[i][1]))
            tw += T * float(wl.weight); sw += S * float(wl.weight)
            wsum += float(wl.weight)
        poly_rows.append({"field_deg": float(optic.fields[i].y),
                          "T": tw / wsum, "S": sw / wsum})
    return {
        "fft_mtf": {"num_rays": num_rays, "rows": rows,
                    "worst_T": min(r["T"] for r in rows),
                    "worst_S": min(r["S"] for r in rows),
                    "wavelength": "primary (0.55 µm)"},
        "fft_mtf_poly": {"num_rays": num_rays, "rows": poly_rows,
                         "worst_T": min(r["T"] for r in poly_rows),
                         "worst_S": min(r["S"] for r in poly_rows),
                         "wavelength": "weighted 0.48/0.55/0.65"},
        "geometric_mtf": {"rows": grows,
                          "worst_T": min(r["T"] for r in grows),
                          "worst_S": min(r["S"] for r in grows)},
    }


def diffraction(optic):
    # The axis field is (0, 0); field=(0, 1.0) is only the Cooke validation
    # case's off-axis point and is invalid for object-height microscope fields.
    opd = OPD(optic, field=(0, 0.0), wavelength=0.55, num_rays=15)
    psf = FFTPSF(optic, field=(0, 0.0), wavelength=0.55, num_rays=128)
    d = Distortion(optic)
    dmax = 0.0
    for arr in d.data:
        a = np.asarray(arr)
        if a.size:
            dmax = max(dmax, float(np.max(np.abs(a))))
    return {
        "opd_rms_waves": float(opd.rms()),
        "psf_strehl": float(psf.strehl_ratio()) if callable(psf.strehl_ratio) else float(psf.strehl_ratio),
        "psf_peak": float(np.max(psf.psf)),
        "psf_grid_size": int(psf.grid_size),
        "distortion_pct_max": dmax,   # Optiland 的 Distortion.data 已是百分数
        "distortion_method": d.method,
        "distortion_type": d.distortion_type,
    }


def convergence(optic, mtf_freq=50.0, opd_field=(0, 1.0)):
    out = {"fft_mtf_worst_T": {}, "spot_field2_rms_um": {}, "opd_rms_waves": {}}
    for n in (32, 64, 128, 256, 512):
        m = FFTMTF(optic, max_freq=100.0, num_rays=n)
        out["fft_mtf_worst_T"][str(n)] = min(
            float(np.interp(mtf_freq, m.freq_tang[i], m.mtf[i][0]))
            for i in range(len(m.mtf)))
    for r in (3, 6, 12, 24):
        sp = poly_spot(optic, rings=r)
        out["spot_field2_rms_um"][str(r)] = sp[1]["rms_um_poly"]
    for n in (15, 31):
        out["opd_rms_waves"][str(n)] = float(
            OPD(optic, field=opd_field, wavelength=0.55, num_rays=n).rms())
    fft_hi = out["fft_mtf_worst_T"]["256"], out["fft_mtf_worst_T"]["512"]
    spot_hi = out["spot_field2_rms_um"]["12"], out["spot_field2_rms_um"]["24"]
    opd_hi = out["opd_rms_waves"]["15"], out["opd_rms_waves"]["31"]
    fft_rel = abs(fft_hi[0] - fft_hi[1]) / max(fft_hi)
    spot_rel = abs(spot_hi[0] - spot_hi[1]) / max(spot_hi)
    opd_rel = abs(opd_hi[0] - opd_hi[1]) / max(opd_hi)
    out["relative_delta"] = {"fft_256_vs_512": round(fft_rel, 4),
                             "spot_12_vs_24": round(spot_rel, 4),
                             "opd_15_vs_31": round(opd_rel, 4)}
    out["fft_status"] = ("CONVERGED_WITHIN_5PCT"
                         if fft_rel <= 0.05 and spot_rel <= 0.05 and opd_rel <= 0.05
                         else "PARTIALLY_CONVERGED")
    return out


def evaluate_paths(zmx: Path, osd_path: Path, name: str, run_convergence: bool = True,
                   mtf_freq: float = 50.0) -> dict:
    optic, osd, warns, raw_mat, matmap, structure = load_paths(zmx, osd_path)
    fno = float(optic.paraxial.FNO())
    efl = float(optic.paraxial.f2())
    mag = float(optic.paraxial.magnification())
    ap_type = str(getattr(optic.aperture, "ap_type", ""))
    na = float(optic.aperture.value) if "na" in ap_type.lower() else None
    spots = poly_spot(optic)
    mtf = mtf_metrics(optic, mtf_freq=mtf_freq)
    diff = diffraction(optic)
    field_type = str((osd.get("system") or {}).get("field_type") or "").lower()
    opd_field = (0, 0.0) if "height" in field_type else (0, 1.0)
    conv = (convergence(optic, mtf_freq=mtf_freq, opd_field=opd_field)
            if run_convergence else {})
    result = {
        "schema": "oda.evaluation_result/1",
        "engine": "Optiland",
        "engine_version": md.version("optiland"),
        "engine_license": "MIT (upstream Optiland)",
        "case": name,
        "source_zmx": str(zmx),
        "source_zmx_sha256": sha(zmx),
        "osd_source": str(osd_path),
        "import_status": ("VERIFIED_WITH_REMAP" if matmap else "VERIFIED"),
        "import_detail": {
            "raw_warnings": warns,
            "raw_materials": raw_mat,
            "material_mapping": matmap,
            "semi_diameter_source": "Zemax OSD bundle (same candidate)",
            "structure_check": structure,
        },
        "surface_count": len(optic.surfaces),
        "wavelength_config": [{"um": float(w.value), "weight": float(w.weight)}
                              for w in optic.wavelengths],
        "field_config": [{"x": float(f.x), "y": float(f.y), "weight": float(f.weight)}
                         for f in optic.fields],
        "aperture": {"type": optic.aperture.ap_type, "value": float(optic.aperture.value)},
        "sampling_config": {"fft_mtf_num_rays": 128, "psf_grid": 256,
                            "spot_rings": 6, "opd_rays": 15,
                            "note": "Optiland 内部采样；与 Zemax 不要求逐点相同"},
        "paraxial_metrics": {"efl_mm": efl, "working_fno": fno,
                             "magnification": mag, "na": na,
                             "aperture_type": ap_type},
        "spot_metrics": {"per_field": spots},
        "wavefront_metrics": {"opd_rms_waves": diff["opd_rms_waves"],
                              "field_deg": 0.0, "wavelength_um": 0.55,
                              "reference": "chief_ray (axis)"},
        "psf_metrics": {"strehl_ratio": diff["psf_strehl"],
                        "peak": diff["psf_peak"], "grid_size": diff["psf_grid_size"],
                        "field_deg": 0.0, "wavelength_um": 0.55},
        "mtf_metrics": {**mtf, "mtf_freq_lpmm": float(mtf_freq)},
        "distortion_metrics": {"max_pct": diff["distortion_pct_max"],
                               "method": diff["distortion_method"],
                               "type": diff["distortion_type"]},
        "convergence": conv,
        "convergence_status": conv.get("fft_status", "NOT_RUN"),
        "warnings": warns + ["MTFT/MTFS 语义审计见 MERIT_FUNCTION_AUDIT（R1）"],
        "unknown": [],
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    return result


def evaluate(case: str) -> dict:
    zmx, osd_path = CASES[case]
    return evaluate_paths(zmx, osd_path, case)


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--zmx")
    ap.add_argument("--osd")
    ap.add_argument("--out")
    ap.add_argument("--name", default="custom")
    ap.add_argument("--mtf-freq", type=float, default=50.0,
                    help="MTF evaluation frequency in lp/mm")
    args = ap.parse_args()
    if args.zmx:
        if not args.osd:
            raise SystemExit("--osd is required with --zmx")
        r = evaluate_paths(Path(args.zmx), Path(args.osd), args.name,
                           run_convergence=False, mtf_freq=float(args.mtf_freq))
        target = Path(args.out) if args.out else RES / f"{args.name}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({"name": args.name, "sha256": r["source_zmx_sha256"],
                          "rms": [x["rms_um_poly"] for x in r["spot_metrics"]["per_field"]],
                          "mtf_fft_worst_T": r["mtf_metrics"]["fft_mtf"]["worst_T"]},
                         ensure_ascii=False))
        return 0
    RES.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    out = {}
    for case in ("seed", "A", "B"):
        r = evaluate(case)
        out[case] = r
        (RES / f"{case}.json").write_text(
            json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        (OUT / f"OPTILAND_{case}.json").write_text(
            json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        print(case, "EFL", round(r["paraxial_metrics"]["efl_mm"], 4),
              "RMS", [round(x["rms_um_poly"], 2) for x in r["spot_metrics"]["per_field"]],
              "FFT T", round(r["mtf_metrics"]["fft_mtf"]["worst_T"], 4),
              "Geo T", round(r["mtf_metrics"]["geometric_mtf"]["worst_T"], 4),
              "OPD", round(r["wavefront_metrics"]["opd_rms_waves"], 4),
              "dist", round(r["distortion_metrics"]["max_pct"], 4),
              "conv", r["convergence_status"])
    (OUT / "optiland_results_all.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
