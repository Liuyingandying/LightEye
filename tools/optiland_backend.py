# -*- coding: utf-8 -*-
"""Real open-source optical design backend powered by Optiland.

This backend is the no-Zemax / no-commercial-license compute path for ODA.
It performs real calculations with Optiland (MIT): structure create/edit,
ZMX import/export, real ray tracing, spot / MTF / distortion / wavefront /
PSF analysis and local least-squares optimisation.  Every result labels its
engine, version and provenance; Optiland results are never presented as
Zemax/OpticStudio results.

Run with the Optiland venv interpreter, e.g.::

    <optiland_python> tools/optiland_backend.py info
    <optiland_python> tools/optiland_backend.py analyze --input design.zmx --out metrics.json
    <optiland_python> tools/optiland_backend.py optimize --input seed.zmx --out out.zmx --metrics metrics.json
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as md
import json
import math
import os
import sys
import time
import warnings
from datetime import datetime
from pathlib import Path

import numpy as np
from optiland.analysis import Distortion, SpotDiagram
from optiland.fileio import load_optiland_file, load_zemax_file, save_zemax_file
from optiland.materials import Material
from optiland.mtf import FFTMTF, GeometricMTF
from optiland.optic import Optic
from optiland.psf import FFTPSF
from optiland.wavefront import OPD

SCHEMA_SPEC = "oda.optiland_lens/1"
SCHEMA_ANALYSIS = "oda.optiland_analysis/1"
SCHEMA_RESULT = "oda.harness_result/1"

CAPABILITIES = [
    "structure_create_edit",
    "ray_tracing",
    "spot_diagram",
    "fft_mtf",
    "geometric_mtf",
    "distortion",
    "wavefront_opd",
    "psf_strehl",
    "local_optimization",
    "zmx_import",
    "zmx_export",
    "json_import_export",
]
LIMITATIONS = [
    "Optiland 0.6.3 is an independent open-source engine; values are not Zemax/OpticStudio verification.",
    "FFT MTF at extreme off-axis fields or invalid rays may fail; such items are reported as errors/UNVERIFIED, never fabricated.",
    "Tolerance, thermal and stray-light analysis are not implemented by this backend.",
]


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_json(path: Path, obj: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def engine_info() -> dict:
    try:
        version = md.version("optiland")
    except Exception:
        version = "unknown"
    return {
        "schema": "oda.optical_engine/1",
        "id": "optiland",
        "name": "Optiland",
        "version": version,
        "license": "MIT",
        "kind": "open_source",
        "commercial_license_required": False,
        "capabilities": list(CAPABILITIES),
        "limitations": list(LIMITATIONS),
        "provenance": f"optiland_backend.py real Optiland {version} computation",
    }


def _num(v, default=None):
    try:
        if v is None or isinstance(v, bool):
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def _material(name, catalog=None, n=None):
    name = str(name or "").strip()
    if not name or name.lower() in ("air", "none", "vacuum") or name.upper() == "M":
        return "air"
    cats = []
    if catalog:
        cats.append(str(catalog).lower())
    for c in ("cdgm", "schott", "ohara", "hoya", "hikari", "sumita", "nhg", "nikon", "misc"):
        if c not in cats:
            cats.append(c)
    last = None
    for cat in cats:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                m = Material(name, catalog=cat)
            if n is not None and hasattr(m, "index"):
                try:
                    m.index = float(n)
                except Exception:
                    pass
            return m
        except Exception as exc:  # noqa: BLE001
            last = exc
    raise ValueError(f"Optiland 无法解析材料 {name} (catalog={catalog}): {last}")


def _mat_name(mat) -> str:
    if mat is None:
        return ""
    name = getattr(mat, "name", None)
    if name is None:
        return ""
    n = str(name)
    return "" if n.lower() == "air" else n


def _mat_catalog(mat) -> str:
    for attr in ("catalog", "_catalog", "catalog_name"):
        val = getattr(mat, attr, None)
        if isinstance(val, str) and val:
            return val
    data = getattr(mat, "material_data", None)
    if isinstance(data, dict):
        cat = data.get("catalog")
        if isinstance(cat, str):
            return cat
    return ""


def _field_type_to_str(optic) -> str:
    fd = getattr(optic.fields, "field_definition", None)
    name = type(fd).__name__.lower() if fd is not None else ""
    if "objectheight" in name:
        return "object_height"
    if "angle" in name:
        return "angle"
    if "paraxial" in name:
        return "paraxial_image_height"
    return name or "angle"


def spec_from_optic(optic, name: str = "") -> dict:
    surfaces = []
    for i, s in enumerate(optic.surfaces):
        r = float(s.geometry.radius) if getattr(s, "geometry", None) is not None else math.inf
        mat = getattr(s, "material_post", None)
        conic = getattr(getattr(s, "geometry", None), "conic", None)
        surfaces.append({
            "index": i,
            "radius": None if not math.isfinite(r) else r,
            "thickness": float(s.thickness or 0.0),
            "material": _mat_name(mat),
            "catalog": _mat_catalog(mat),
            "semi_diameter": (float(s.semi_aperture) if getattr(s, "semi_aperture", None) else None),
            "is_stop": bool(getattr(s, "is_stop", False)),
            "conic": float(conic) if conic not in (None, 0, 0.0) else 0.0,
            "type": type(getattr(s, "geometry", object())).__name__,
        })
    ap = getattr(optic, "aperture", None)
    fields = []
    try:
        coords = _physical_fields(optic)
        weights = list(getattr(optic.fields, "weights", []))
        for j, c in enumerate(coords):
            fields.append({"x": float(c[0]), "y": float(c[1]),
                           "weight": float(weights[j]) if j < len(weights) else 1.0})
    except Exception:
        pass
    waves = []
    try:
        for w in optic.wavelengths:
            waves.append({"um": float(w.value), "weight": float(w.weight),
                          "is_primary": bool(getattr(w, "is_primary", False))})
    except Exception:
        pass
    return {
        "schema": SCHEMA_SPEC,
        "name": name or getattr(optic, "name", "") or "Optiland design",
        "aperture": {"type": getattr(ap, "ap_type", "imageFNO"),
                     "value": float(getattr(ap, "value", 0.0) or 0.0)},
        "field_type": _field_type_to_str(optic),
        "fields": fields,
        "wavelengths": waves,
        "surfaces": surfaces,
    }


def optic_from_spec(spec: dict) -> Optic:
    if not isinstance(spec, dict):
        raise ValueError("lens spec must be a JSON object")
    optic = Optic(str(spec.get("name") or "ODA open-source optical system"))
    ap = spec.get("aperture") or {}
    ap_type = str(ap.get("type") or "imageFNO")
    ap_value = float(ap.get("value") or 4.0)
    optic.set_aperture(ap_type, ap_value)
    waves = spec.get("wavelengths") or [{"um": 0.55, "weight": 1.0, "is_primary": True}]
    for w in waves:
        val = float(w.get("um", w.get("value", 0.55)))
        optic.wavelengths.add(val, is_primary=bool(w.get("is_primary")),
                              weight=float(w.get("weight", 1.0)))
    optic.fields.set_type(str(spec.get("field_type") or "angle"))
    fields = spec.get("fields") or [{"x": 0.0, "y": 0.0, "weight": 1.0}]
    for f in fields:
        optic.fields.add(float(f.get("y", 0.0)), float(f.get("x", 0.0)),
                         weight=float(f.get("weight", 1.0)))
    surfaces = spec.get("surfaces") or []
    if len(surfaces) < 2:
        raise ValueError("lens spec requires at least object and image surfaces")
    for i, s in enumerate(surfaces):
        r = s.get("radius")
        radius = math.inf if r in (None, "", "inf", "Infinity") else float(r)
        mat = _material(s.get("material"), s.get("catalog"), s.get("index"))
        optic.surfaces.add(index=i, radius=radius,
                           thickness=float(s.get("thickness", 0.0) or 0.0),
                           material=mat, is_stop=bool(s.get("is_stop", False)),
                           comment=str(s.get("comment") or ""))
        sd = _num(s.get("semi_diameter"))
        if sd and sd > 0:
            try:
                optic.surfaces[-1].set_semi_aperture(sd)
            except Exception:
                pass
        conic = _num(s.get("conic"), 0.0)
        if conic:
            try:
                optic.surfaces[-1].geometry.conic = conic
            except Exception:
                pass
    if optic.surfaces.stop_index is None:
        stop_idx = 1 if len(surfaces) > 2 else 0
        try:
            optic.surfaces.stop_index = stop_idx
        except Exception:
            pass
    optic.updater.update()
    return optic


def load_optic(path: Path, osd_path: Path | None = None) -> Optic:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(str(path))
    if path.suffix.lower() == ".zmx":
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            optic = load_zemax_file(str(path))
        warnings_list = [str(w.message) for w in caught]
        if osd_path and Path(osd_path).exists():
            try:
                osd = json.loads(Path(osd_path).read_text(encoding="utf-8"))
                for s in osd.get("surfaces") or []:
                    idx = int(s.get("index", -1))
                    sd = _num(s.get("semi_diameter"))
                    if 0 <= idx < len(optic.surfaces) and sd and sd > 0:
                        try:
                            optic.surfaces[idx].set_semi_aperture(sd)
                        except Exception:
                            pass
            except Exception:
                pass
        optic.updater.update()
        optic._oda_load_warnings = warnings_list
        return optic
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("schema") == SCHEMA_SPEC:
            return optic_from_spec(data)
        try:
            optic = load_optiland_file(str(path))
            optic.updater.update()
            return optic
        except Exception:
            if isinstance(data, dict) and "surfaces" in data:
                data = {**data, "schema": SCHEMA_SPEC}
                return optic_from_spec(data)
            raise
    raise ValueError(f"不支持的输入格式：{path.suffix}（支持 .zmx / .json）")


def save_optic(optic: Optic, out_path: Path, spec_path: Path | None = None) -> dict:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    optic.updater.update()
    if out_path.suffix.lower() == ".zmx":
        tmp = out_path.with_name(out_path.stem + ".oda_tmp.zmx")
        save_zemax_file(optic, str(tmp))
        os.replace(tmp, out_path)
    elif out_path.suffix.lower() == ".json":
        _write_json(out_path, spec_from_optic(optic, optic.name or out_path.stem))
    else:
        raise ValueError("输出文件必须是 .zmx 或 .json")
    info = {"path": str(out_path), "sha256": _sha(out_path)}
    if spec_path:
        spec = spec_from_optic(optic, optic.name or out_path.stem)
        _write_json(Path(spec_path), spec)
        info["spec_path"] = str(spec_path)
    return info


def _cdgm_glasses() -> set[str]:
    names = set()
    user = Path(os.environ.get("ODA_REAL_USERPROFILE") or Path.home())
    for base in (user / "Documents" / "Zemax" / "Glasscat",):
        p = base / "CDGM.AGF"
        if not p.exists():
            continue
        try:
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[0].upper() == "NM":
                    names.add(parts[1].upper())
        except OSError:
            pass
    return names


def _physical_fields(optic):
    """The trace API's get_field_coords() returns normalized pupil-field coordinates."""
    return list(zip(optic.fields.x_fields, optic.fields.y_fields))


def _spot_analysis(optic: Optic, rings: int = 6, *, include_points=False) -> dict:
    spots = []
    try:
        sd = SpotDiagram(optic, fields="all", wavelengths="all", num_rings=rings)
        data = sd.data
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "error": f"{type(exc).__name__}: {exc}", "fields": []}
    coords = []
    try:
        coords = _physical_fields(optic)
    except Exception:
        pass
    for i, field_data in enumerate(data):
        xs, ys, ws = [], [], []
        per_wl = []
        for j, sp in enumerate(field_data):
            x = np.asarray(sp.x, dtype=float).ravel()
            y = np.asarray(sp.y, dtype=float).ravel()
            if not x.size or not (np.isfinite(x).all() and np.isfinite(y).all()):
                return {"available": False, "error": "Missing or invalid spot coordinates", "fields": []}
            w = float(getattr(optic.wavelengths[j], "weight", 1.0)) if j < len(optic.wavelengths) else 1.0
            per_wl.append({
                "wavelength_um": (float(optic.wavelengths[j].value)
                                  if j < len(optic.wavelengths) else None),
                "wave": j + 1,
            })
            xs.append(x); ys.append(y); ws.append(np.full(x.shape, w))
        if not xs:
            spots.append({"field_index": i, "rms_um": None})
            continue
        x = np.concatenate(xs); y = np.concatenate(ys); w = np.concatenate(ws)
        cx = float(np.average(x, weights=w)); cy = float(np.average(y, weights=w))
        # Use the same polychromatic centroid for the plotted points and RMS.
        # Off-axis absolute y is the image height and must never be reported as spot radius.
        for channel, sx, sy in zip(per_wl, xs, ys):
            dx, dy = (sx - cx) * 1000.0, (sy - cy) * 1000.0
            radial = np.hypot(dx, dy)
            channel.update(
                rms_um=round(float(np.sqrt(np.mean(radial ** 2))), 5),
                rms_x_um=round(float(np.sqrt(np.mean(dx ** 2))), 5),
                rms_y_um=round(float(np.sqrt(np.mean(dy ** 2))), 5),
                geom_um=round(float(2 * np.max(radial)), 5),
                ref_x_mm=cx, ref_y_mm=cy,
            )
            if include_points:
                channel.update(
                    points=np.column_stack((dx, dy)).round(5).tolist(),
                    point_rms_um=channel["rms_um"], centroid_x_um=float(dx.mean()),
                    centroid_y_um=float(dy.mean()), ref_x_um=cx * 1000, ref_y_um=cy * 1000,
                )
        r2 = (x - cx) ** 2 + (y - cy) ** 2
        rms = float(np.sqrt(np.average(r2, weights=w)) * 1000.0)
        geo = float(np.max(np.sqrt(r2)) * 2000.0)
        coord = coords[i] if i < len(coords) else (0.0, 0.0)
        spots.append({
            "field_index": i,
            "field_x": float(coord[0]), "field_y": float(coord[1]),
            "rms_um": round(rms, 5), "geom_um": round(geo, 5),
            "per_wavelength": per_wl,
        })
    worst = max((s["rms_um"] for s in spots if s.get("rms_um") is not None), default=None)
    return {"available": True, "num_rings": rings, "fields": spots,
            "worst_rms_um": round(worst, 5) if worst is not None else None}


def _sample_mtf(m, frequencies, require_sag=False):
    rows = {}
    for freq in frequencies:
        fr = []
        for i in range(len(m.mtf)):
            ft = np.asarray(m.freq_tang[i], dtype=float)
            fs = np.asarray(m.freq_sag[i], dtype=float)
            T = float(np.interp(float(freq), ft, np.asarray(m.mtf[i][0], dtype=float)))
            S = float(np.interp(float(freq), fs, np.asarray(m.mtf[i][1], dtype=float)))
            fr.append({"field_index": i, "T": round(T, 5), "S": round(S, 5)})
        rows[str(freq)] = fr
    return rows


def _mtf_analysis(optic: Optic, frequencies, num_rays: int = 128) -> dict:
    fmax = max(float(max(frequencies)) * 1.25, 10.0)
    out = {"available": False, "num_rays": int(num_rays), "frequencies_lpmm": [float(x) for x in frequencies]}
    try:
        m = FFTMTF(optic, fields="all", wavelength="primary", num_rays=num_rays, max_freq=fmax)
        out["fft_primary"] = {"available": True, "wavelength": "primary",
                              "tables": _sample_mtf(m, frequencies)}
        out["available"] = True
    except Exception as exc:  # noqa: BLE001
        out["fft_primary"] = {"available": False,
                              "error": f"{type(exc).__name__}: {exc}"}
    try:
        g = GeometricMTF(optic, fields="all", wavelength="primary",
                         num_rays=64, max_freq=fmax)
        out["geometric"] = {"available": True, "wavelength": "primary",
                            "tables": _sample_mtf(g, frequencies)}
        out["available"] = True
    except Exception as exc:  # noqa: BLE001
        out["geometric"] = {"available": False,
                            "error": f"{type(exc).__name__}: {exc}"}
    # Polychromatic weighted FFT MTF when every wavelength succeeds.
    poly_tables = {str(f): [dict(T=0.0, S=0.0, field_index=i)
                            for i in range(len(optic.fields))] for f in frequencies}
    weight_sum = 0.0
    try:
        for wl in optic.wavelengths:
            w = float(wl.weight)
            if w <= 0:
                continue
            mw = FFTMTF(optic, fields="all", wavelength=float(wl.value),
                        num_rays=num_rays, max_freq=fmax)
            tab = _sample_mtf(mw, frequencies)
            for fs in poly_tables:
                for i, row in enumerate(tab[fs]):
                    poly_tables[fs][i]["T"] += row["T"] * w
                    poly_tables[fs][i]["S"] += row["S"] * w
            weight_sum += w
        if weight_sum > 0:
            for fs in poly_tables:
                for row in poly_tables[fs]:
                    row["T"] = round(row["T"] / weight_sum, 5)
                    row["S"] = round(row["S"] / weight_sum, 5)
            out["fft_polychromatic"] = {"available": True, "weighted": True,
                                         "tables": poly_tables}
        else:
            out["fft_polychromatic"] = {"available": False, "error": "no positive wavelength weights"}
    except Exception as exc:  # noqa: BLE001
        out["fft_polychromatic"] = {"available": False,
                                     "error": f"{type(exc).__name__}: {exc}"}
    return out


def _geometry_analysis(optic: Optic) -> dict:
    surfaces = []
    glasses = []
    cat_map = {}
    for i, s in enumerate(optic.surfaces):
        mat = getattr(s, "material_post", None)
        name = _mat_name(mat)
        cat = _mat_catalog(mat)
        r = s.geometry.radius if getattr(s, "geometry", None) is not None else math.inf
        surfaces.append({
            "index": i,
            "radius": None if not math.isfinite(float(r)) else float(r),
            "thickness": float(s.thickness or 0.0),
            "material": name,
            "catalog": cat,
            "semi_diameter": (float(s.semi_aperture) if s.semi_aperture else None),
            "is_stop": bool(getattr(s, "is_stop", False)),
            "geometry_type": type(getattr(s, "geometry", object())).__name__,
        })
        if name and name.lower() != "air":
            if name not in cat_map:
                glasses.append(name)
                cat_map[name] = cat
    inner = surfaces[1:-1] if len(surfaces) > 2 else surfaces
    sd_vals = [s["semi_diameter"] for s in inner if s.get("semi_diameter")]
    max_sd = max(sd_vals) if sd_vals else None
    track = sum(s["thickness"] for s in inner)
    n_elem = sum(1 for s in inner if s.get("material"))
    nonstd = [s["index"] for s in inner
              if "Standard" not in s["geometry_type"] and "Plane" not in s["geometry_type"]]
    return {
        "surfaces": surfaces,
        "n_surfaces": len(surfaces),
        "n_glass_elements": n_elem,
        "glasses": [{"material": g, "catalog": cat_map.get(g, "")} for g in glasses],
        "aspheres_or_nonstandard": nonstd,
        "max_semi_diameter_mm": max_sd,
        "max_diameter_mm": (2.0 * max_sd) if max_sd is not None else None,
        "total_track_mm": float(track),
        "stop_surface": (int(optic.surfaces.stop_index)
                         if getattr(optic.surfaces, "stop_index", None) is not None else None),
    }


def _chief_image_height(optic: Optic, primary_um: float):
    try:
        optic.trace_generic(0.0, 1.0, 0.0, 0.0, primary_um)
        y = float(np.asarray(optic.surfaces.y)[-1, 0])
        x = float(np.asarray(optic.surfaces.x)[-1, 0])
        return float(math.hypot(x, y))
    except Exception:
        return None


def _contract_checks_optiland(contract: dict | None, metrics: dict) -> list[dict]:
    if not isinstance(contract, dict):
        return []
    params = contract.get("parameters") or {}

    def cnum(k):
        cell = params.get(k)
        if isinstance(cell, dict):
            return _num(cell.get("value"))
        return None

    checks = []

    def add(key, target, measured, ok, evidence):
        checks.append({"key": key, "target": target, "measured": measured,
                       "status": ("PASS" if ok else "FAIL") if ok is not None else "UNVERIFIED",
                       "evidence": evidence})

    mtf = metrics.get("mtf") or {}
    fq = cnum("mtf_freq_lp_mm") or 50.0
    req = cnum("mtf_min")
    if req is not None:
        table = None
        source = ""
        for key, src in (("fft_polychromatic", "Optiland FFTMTF poly weighted"),
                         ("fft_primary", "Optiland FFTMTF primary wavelength"),
                         ("geometric", "Optiland GeometricMTF")):
            sub = mtf.get(key) or {}
            if sub.get("available") and str(fq) in (sub.get("tables") or {}):
                table = sub["tables"][str(fq)]
                source = src
                break
        if table:
            worst = min(min(float(r["T"]), float(r["S"])) for r in table)
            add("mtf_min", f"{req}@{fq:g} lp/mm", round(worst, 4), worst >= req,
                f"real {source} ({engine_info()['name']} {engine_info()['version']})")
        else:
            add("mtf_min", f"{req}@{fq:g} lp/mm", None, None,
                "Optiland MTF 计算失败/未产生该频率数据")
    dist_req = cnum("distortion_max_pct")
    dist_val = (metrics.get("distortion") or {}).get("max_pct")
    if dist_req is not None:
        ok = dist_val is not None and abs(float(dist_val)) <= dist_req
        add("distortion_max_pct", dist_req,
            round(abs(float(dist_val)), 3) if dist_val is not None else None,
            ok if dist_val is not None else None,
            "real Optiland Distortion")
    for key, val, mode in (
            ("image_height_mm", metrics.get("image_height_mm"), "ge"),
            ("track_max_mm", metrics.get("total_track_mm"), "le"),
            ("max_diameter_mm", metrics.get("max_diameter_mm"), "le")):
        reqv = cnum(key)
        if reqv is not None:
            ok = None if val is None else ((val >= reqv) if mode == "ge" else (val <= reqv))
            add(key, reqv, round(float(val), 4) if val is not None else None, ok,
                "real Optiland geometry/ray trace")
    nreq = cnum("element_count_max")
    if nreq is not None:
        nv = metrics.get("n_glass_elements")
        add("element_count_max", nreq, nv,
            (nv <= nreq) if nv is not None else None, "real Optiland surface table")
    if params.get("glass_domestic_only") or (contract.get("glass") or {}).get("domestic_only"):
        cats = {str(g.get("catalog") or "").upper() for g in metrics.get("glasses") or []}
        names = {str(g.get("material") or "").upper() for g in metrics.get("glasses") or []}
        cdgm = _cdgm_glasses()
        if any("CDGM" in c for c in cats if c):
            ok = all("CDGM" in c for c in cats if c)
            add("glass_domestic_only", True, ok, ok, "real Optiland material catalogs")
        elif cdgm:
            ok = bool(names) and all(n in cdgm for n in names)
            add("glass_domestic_only", True, ok, ok,
                "real Optiland material names checked against local CDGM.AGF")
    if params.get("surfaces_all_spherical") or any(
            str(c.get("key")) == "surfaces_all_spherical"
            for c in ((contract.get("acceptance") or {}).get("criteria") or [])):
        nonstd = metrics.get("aspheres_or_nonstandard") or []
        add("surfaces_all_spherical", True, len(nonstd) == 0, len(nonstd) == 0,
            "real Optiland surface geometry types")
    # Contract acceptance criteria that can be verified directly from metrics.
    mtf_tables = {}
    for key in ("fft_polychromatic", "fft_primary", "geometric"):
        sub = mtf.get(key) or {}
        if sub.get("available"):
            mtf_tables = sub.get("tables") or {}
            break
    for c in ((contract.get("acceptance") or {}).get("criteria") or []):
        key = str(c.get("key") or "")
        if not key.startswith("mtf_") or key == "mtf_min":
            continue
        try:
            fq_c = float(key.split("_")[1])
        except Exception:
            continue
        req_c = _num(c.get("target"))
        if req_c is None:
            continue
        rows = mtf_tables.get(str(fq_c))
        if not rows:
            add(key, req_c, None, None, "Optiland MTF 无该频率数据")
            continue
        worst = min(min(float(r["T"]), float(r["S"])) for r in rows)
        add(key, req_c, round(worst, 4), worst >= req_c,
            "real Optiland MTF (open-source)")
    return checks


def analyze_optic(optic: Optic, source_path: Path | None = None,
                  mtf_freq: float = 50.0, contract: dict | None = None,
                  num_rays: int = 128, *, include_points=False) -> dict:
    started = time.time()
    optic.updater.update()
    geom = _geometry_analysis(optic)
    efl = _num(optic.paraxial.f2())
    fno = _num(optic.paraxial.FNO())
    mag = _num(optic.paraxial.magnification())
    enpd = None
    try:
        enpd = _num(optic.paraxial.EPD())
    except Exception:
        pass
    ap = optic.aperture
    ap_type = str(getattr(ap, "ap_type", ""))
    na = _num(getattr(ap, "value", None)) if "na" in ap_type.lower() else None
    try:
        waves = [{"um": float(w.value), "weight": float(w.weight),
                  "is_primary": bool(getattr(w, "is_primary", False))}
                 for w in optic.wavelengths]
        primary = next((w["um"] for w in waves if w["is_primary"]), None)
        if primary is None and waves:
            primary = waves[0]["um"]
        coords = _physical_fields(optic)
        weights = list(getattr(optic.fields, "weights", []))
        fields = [{"x": float(c[0]), "y": float(c[1]),
                   "weight": float(weights[i]) if i < len(weights) else 1.0}
                  for i, c in enumerate(coords)]
    except Exception:
        waves, fields, primary = [], [], None
    if primary is None:
        primary = 0.55
    freqs = sorted({20.0, 30.0, 40.0, 50.0, float(mtf_freq)})
    spots = _spot_analysis(optic, include_points=include_points)
    mtf = _mtf_analysis(optic, freqs, num_rays=num_rays)
    try:
        d = Distortion(optic)
        vals = []
        for arr in d.data:
            a = np.asarray(arr, dtype=float)
            a = a[np.isfinite(a)]
            if a.size:
                vals.append(float(np.max(np.abs(a))))
        dmax = max(vals) if vals else None
        distortion = {"max_pct": round(dmax, 5) if dmax is not None else None,
                      "method": getattr(d, "method", ""),
                      "type": getattr(d, "distortion_type", "")}
    except Exception as exc:  # noqa: BLE001
        distortion = {"max_pct": None, "error": f"{type(exc).__name__}: {exc}"}
    try:
        opd = OPD(optic, field=(0, 0.0), wavelength=primary, num_rays=15)
        opd_rms = float(opd.rms())
    except Exception as exc:  # noqa: BLE001
        opd_rms = None
        opd_err = f"{type(exc).__name__}: {exc}"
    else:
        opd_err = ""
    try:
        psf = FFTPSF(optic, field=(0, 0.0), wavelength=primary, num_rays=128)
        strehl = float(psf.strehl_ratio())
    except Exception as exc:  # noqa: BLE001
        strehl = None
        psf_err = f"{type(exc).__name__}: {exc}"
    else:
        psf_err = ""
    image_h = _chief_image_height(optic, primary)
    field_max = max((max(abs(f["x"]), abs(f["y"])) for f in fields), default=None)
    metrics = {
        "schema": SCHEMA_ANALYSIS,
        "engine": engine_info(),
        "source_file": str(source_path) if source_path else "",
        "source_sha256": _sha(Path(source_path)) if source_path and Path(source_path).exists() else "",
        "generated_at": _now(),
        "elapsed_s": None,
        "lens_units": "mm",
        "aperture": {"type": ap_type, "value": float(getattr(ap, "value", 0.0) or 0.0)},
        "field_type": _field_type_to_str(optic),
        "fields": fields,
        "field_max_abs": field_max,
        "wavelengths_nm": [round(w["um"] * 1000.0, 4) for w in waves],
        "wavelengths": waves,
        "primary_wavelength_um": primary,
        "efl_mm": efl,
        "working_fno": fno,
        "f_number": fno,
        "magnification": mag,
        "enpd": enpd,
        "na": na,
        "image_height_mm": image_h,
        **geom,
        "spot": spots,
        "rms_worst_um": spots.get("worst_rms_um"),
        "mtf": mtf,
        "distortion": distortion,
        "distortion_pct": distortion.get("max_pct"),
        "wavefront": {"opd_rms_waves": opd_rms, "wavelength_um": primary,
                      "field": "on-axis", "error": opd_err},
        "psf": {"strehl_ratio": strehl, "wavelength_um": primary,
                "field": "on-axis", "error": psf_err},
        "provenance": {
            "computed_by": "Optiland (open-source)",
            "commercial_license_required": False,
            "zemax_verified": False,
            "note": "Real Optiland computation; not a Zemax/OpticStudio result.",
        },
    }
    metrics["contract_checks"] = _contract_checks_optiland(contract, metrics)
    metrics["elapsed_s"] = round(time.time() - started, 2)
    return metrics


def _contract_value(contract, key):
    if not isinstance(contract, dict):
        return None
    cell = (contract.get("parameters") or {}).get(key)
    if isinstance(cell, dict):
        return _num(cell.get("value"))
    return None


def optimize_optic(optic: Optic, contract: dict | None = None, *,
                   maxiter: int = 40, mtf_freq: float = 50.0,
                   num_rays: int = 128, variables: str = "") -> dict:
    from optiland.optimization import LeastSquares, OptimizationProblem

    started = time.time()
    optic.updater.update()
    primary = 0.55
    try:
        for w in optic.wavelengths:
            if getattr(w, "is_primary", False):
                primary = float(w.value)
                break
    except Exception:
        pass
    last = len(optic.surfaces) - 1
    chosen_r, chosen_t = [], []
    if variables.strip():
        for tok in variables.split(","):
            tok = tok.strip().lower()
            if ":" not in tok:
                continue
            kind, val = tok.split(":", 1)
            try:
                idx = int(val)
            except ValueError:
                continue
            if 1 <= idx <= last - 1:
                (chosen_r if kind.startswith("r") else chosen_t).append(idx)
    else:
        for i, s in enumerate(optic.surfaces):
            if i <= 0 or i >= last:
                continue
            r = s.geometry.radius if getattr(s, "geometry", None) is not None else math.inf
            if math.isfinite(float(r)) and abs(float(r)) > 1e-6:
                chosen_r.append(i)
            if i <= last - 1 and abs(float(s.thickness or 0.0)) > 1e-6:
                chosen_t.append(i)
    # Keep the problem bounded and deterministic for very large systems.
    chosen_r = chosen_r[:24]
    chosen_t = chosen_t[:20]
    problem = OptimizationProblem()
    for i in chosen_r:
        problem.add_variable(optic, "radius", surface_number=i)
    for i in chosen_t:
        problem.add_variable(optic, "thickness", surface_number=i)
    if not chosen_r and not chosen_t:
        raise ValueError("no optimizable radius/thickness variables found")

    try:
        coords = optic.fields.get_field_coords()
        weights = list(getattr(optic.fields, "weights", []))
    except Exception:
        coords, weights = [(0.0, 0.0)], [1.0]
    max_y = max((abs(float(c[1])) for c in coords), default=0.0) or 1.0
    for i, c in enumerate(coords):
        hy = float(c[1]) / max_y if max_y else 0.0
        hx = float(c[0]) / max_y if max_y else 0.0
        w = float(weights[i]) if i < len(weights) else 1.0
        problem.add_operand(
            "rms_spot_size", target=0.0, weight=max(w, 1e-6),
            input_data={"optic": optic, "surface_number": last,
                        "Hx": hx, "Hy": hy,
                        "num_rays": max(16, min(48, int(num_rays))),
                        "wavelength": primary})
    efl_req = _contract_value(contract, "efl_mm")
    if efl_req is not None:
        try:
            problem.add_operand("f2", target=float(efl_req), weight=20.0,
                                input_data={"optic": optic})
        except Exception:
            pass
    track_req = _contract_value(contract, "track_max_mm")
    if track_req is not None:
        try:
            problem.add_operand("total_track", max_val=float(track_req),
                                weight=50.0, input_data={"optic": optic})
        except Exception:
            pass
    glass_min = _contract_value(contract, "min_glass_center_thickness_mm")
    edge_min = max(0.02, min(0.2, (glass_min or 0.1) * 0.5))
    for i in chosen_t:
        if _mat_name(getattr(optic.surfaces[i], "material_post", None)):
            try:
                problem.add_operand("edge_thickness", min_val=edge_min,
                                    weight=50.0,
                                    input_data={"optic": optic, "surface_number": i})
            except Exception:
                pass
    problem.update_optics()
    initial_rss = float(problem.rss())
    started_opt = time.time()
    solver = LeastSquares(problem)
    solver_notes = []
    try:
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            result = solver.optimize(maxiter=int(maxiter), disp=False)
        solver_notes = [x.strip() for x in buf.getvalue().splitlines() if x.strip()][:10]
        success = bool(getattr(result, "success", False))
        message = str(getattr(result, "message", ""))
        nfev = int(getattr(result, "nfev", 0) or 0)
    except Exception as exc:  # noqa: BLE001
        success = False
        message = f"{type(exc).__name__}: {exc}"
        nfev = 0
    optic.updater.update()
    problem.update_optics()
    final_rss = float(problem.rss())
    return {
        "optimizer": "Optiland LeastSquares (SciPy least_squares)",
        "success": success,
        "message": message,
        "solver_notes": solver_notes,
        "nfev": nfev,
        "maxiter": int(maxiter),
        "variables": {"radius_surfaces": chosen_r, "thickness_surfaces": chosen_t},
        "n_variables": len(chosen_r) + len(chosen_t),
        "n_operands": len(problem.operands),
        "initial_merit_rss": initial_rss,
        "final_merit_rss": final_rss,
        "optimization_seconds": round(time.time() - started_opt, 2),
        "total_seconds": round(time.time() - started, 2),
        "engine": engine_info(),
    }


def _summary_from_metrics(metrics: dict, contract: dict | None) -> tuple[str, str]:
    checks = metrics.get("contract_checks") or []
    if checks:
        passed = sum(1 for c in checks if c.get("status") == "PASS")
        failed = [c for c in checks if c.get("status") == "FAIL"]
        unver = [c for c in checks if c.get("status") == "UNVERIFIED"]
        status = "PASS" if not failed and not unver else ("FAIL" if failed else "PARTIAL")
        summary = (f"Optiland {engine_info()['version']} 开源引擎真实计算："
                   f"{passed}/{len(checks)} 项合同检查通过"
                   + (f"，{len(failed)} 项未达标" if failed else "")
                   + (f"，{len(unver)} 项无法验证" if unver else "") + "。")
    else:
        status = "PARTIAL"
        summary = (f"Optiland {engine_info()['version']} 开源引擎真实计算完成；"
                   "未提供合同检查项。")
    return status, summary


def deliver(metrics_path: Path, candidate: Path, out_dir: Path,
            contract: dict | None = None, report_path: Path | None = None) -> dict:
    metrics = json.loads(Path(metrics_path).read_text(encoding="utf-8"))
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    candidate = Path(candidate)
    status, summary = _summary_from_metrics(metrics, contract)
    mtf = metrics.get("mtf") or {}
    mtf_worst = {}
    tables = {}
    for key in ("fft_polychromatic", "fft_primary", "geometric"):
        sub = mtf.get(key) or {}
        if sub.get("available"):
            tables = sub.get("tables") or {}
            break
    for fq, rows in tables.items():
        if rows:
            mtf_worst[fq] = min(min(float(r["T"]), float(r["S"])) for r in rows)
    result = {
        "schema": SCHEMA_RESULT,
        "status": status,
        "summary": summary,
        "candidate_zmx": str(candidate),
        "candidate_sha256": _sha(candidate) if candidate.exists() else "",
        "design_changes": "Real Optiland local least-squares optimisation (radii/thicknesses) with RMS-spot merit and geometry constraints.",
        "metrics": {
            "efl_mm": metrics.get("efl_mm"),
            "working_fno": metrics.get("working_fno"),
            "image_height_mm": metrics.get("image_height_mm"),
            "distortion_pct": metrics.get("distortion_pct"),
            "max_diameter_mm": metrics.get("max_diameter_mm"),
            "total_track_mm": metrics.get("total_track_mm"),
            "n_glass_elements": metrics.get("n_glass_elements"),
            "rms_worst_um": metrics.get("rms_worst_um"),
            "mtf_worst_by_freq": mtf_worst,
            "lens_units": "mm",
            "glasses": metrics.get("glasses"),
            "source": f"real Optiland {engine_info()['version']} open-source computation (NOT Zemax)",
        },
        "contract_checks": metrics.get("contract_checks") or [],
        "optimization_steps": [
            "Real Optiland LeastSquares local optimisation (RMS spot + EFL/track/edge constraints)",
            "Real Optiland post-optimisation analysis (paraxial/spot/MTF/distortion/wavefront/PSF)",
        ] if metrics.get("optimization") else [],
        "engine": engine_info(),
        "provenance": metrics.get("provenance") or {
            "computed_by": "Optiland (open-source)",
            "commercial_license_required": False,
            "zemax_verified": False,
        },
        "artifacts": [
            {"path": str(metrics_path), "kind": "json"},
            {"path": str(candidate), "kind": "zmx", "sha256": _sha(candidate) if candidate.exists() else ""},
            {"path": str(report_path or (out_dir / "report.md")), "kind": "md"},
        ],
        "report_md": str(report_path or (out_dir / "report.md")),
        "limitations": [
            "Results computed by Optiland (MIT), an independent open-source engine; not Zemax/OpticStudio verification.",
            "FFT MTF / OPD / PSF may fail for extreme off-axis fields; failures are shown explicitly in metrics.",
        ],
    }
    _write_json(out_dir / "harness_result.json", result)
    lines = [
        "# Optiland 开源光学设计结果报告",
        "",
        f"- 生成时间：{_now()}",
        f"- 结论：**{status}** — {summary}",
        f"- 引擎：**{engine_info()['name']} {engine_info()['version']}**（MIT 开源；无需商业许可）",
        f"- 设计文件：`{candidate}`",
        f"- SHA256：`{result['candidate_sha256']}`",
        "- **来源声明**：以下数值均由真实 Optiland 光线追迹/分析计算得到，不是 Zemax/OpticStudio 结果。",
        "",
        "## 一阶与几何指标",
        "",
        f"- EFL: {metrics.get('efl_mm')} mm",
        f"- 工作 F/#: {metrics.get('working_fno')}",
        f"- 最大像高: {metrics.get('image_height_mm')} mm",
        f"- 全视场畸变: {metrics.get('distortion_pct')} %",
        f"- 最大外径: {metrics.get('max_diameter_mm')} mm",
        f"- 光学总长: {metrics.get('total_track_mm')} mm",
        f"- 玻璃片数: {metrics.get('n_glass_elements')}",
        f"- 最差 RMS 光斑: {metrics.get('rms_worst_um')} µm",
        "",
        "## MTF（Optiland 主波长或加权 FFT/几何 MTF）",
        "",
        "| 频率 lp/mm | 最差 T/S |",
        "|---:|---:|",
    ]
    for fq in sorted(mtf_worst, key=lambda x: float(x)):
        lines.append(f"| {fq} | {mtf_worst[fq]:.4f} |")
    lines += ["", "## 合同检查（Optiland 开源引擎；非 Zemax 验证）", ""]
    if result["contract_checks"]:
        lines += ["| 项目 | 目标 | 实测 | 状态 | 证据 |", "|---|---:|---:|---|---|"]
        for c in result["contract_checks"]:
            lines.append(f"| {c.get('key')} | {c.get('target')} | {c.get('measured')} | {c.get('status')} | {c.get('evidence')} |")
    else:
        lines.append("- 无合同检查项。")
    lines += ["", "## 局限", ""] + [f"- {x}" for x in result["limitations"]] + [""]
    rp = Path(report_path) if report_path else (out_dir / "report.md")
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text("\n".join(lines), encoding="utf-8")
    return result


def edit_optic(optic: Optic, ops: list[dict]) -> dict:
    applied = []
    for op in ops:
        if not isinstance(op, dict):
            continue
        idx = int(op.get("surface", op.get("index", -1)))
        if idx < 0 or idx >= len(optic.surfaces):
            raise ValueError(f"surface index out of range: {idx}")
        s = optic.surfaces[idx]
        if "radius" in op:
            val = op["radius"]
            r = math.inf if val in (None, "", "inf", "Infinity") else float(val)
            s.geometry.radius = r
            applied.append({"surface": idx, "radius": None if not math.isfinite(r) else r})
        if "thickness" in op:
            s.thickness = float(op["thickness"])
            applied.append({"surface": idx, "thickness": s.thickness})
        if "material" in op:
            mat = _material(op.get("material"), op.get("catalog"), op.get("index"))
            s.material_post = mat
            applied.append({"surface": idx, "material": _mat_name(mat)})
        if "semi_diameter" in op and op["semi_diameter"] not in (None, ""):
            s.set_semi_aperture(float(op["semi_diameter"]))
            applied.append({"surface": idx, "semi_diameter": float(op["semi_diameter"])})
        if "conic" in op:
            try:
                s.geometry.conic = float(op["conic"])
                applied.append({"surface": idx, "conic": float(op["conic"])})
            except Exception:
                pass
    optic.updater.update()
    return {"applied": applied, "n_applied": len(applied)}


def main() -> int:
    ap = argparse.ArgumentParser(description="ODA real Optiland open-source backend")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info")
    p_create = sub.add_parser("create")
    p_create.add_argument("--spec", required=True)
    p_create.add_argument("--out", required=True)
    p_create.add_argument("--spec-out", default="")
    p_edit = sub.add_parser("edit")
    p_edit.add_argument("--input", required=True)
    p_edit.add_argument("--ops", required=True)
    p_edit.add_argument("--out", required=True)
    p_edit.add_argument("--spec-out", default="")
    p_an = sub.add_parser("analyze")
    p_an.add_argument("--input", required=True)
    p_an.add_argument("--osd", default="")
    p_an.add_argument("--out", required=True)
    p_an.add_argument("--mtf-freq", type=float, default=50.0)
    p_an.add_argument("--num-rays", type=int, default=128)
    p_an.add_argument("--contract", default="")
    p_opt = sub.add_parser("optimize")
    p_opt.add_argument("--input", required=True)
    p_opt.add_argument("--osd", default="")
    p_opt.add_argument("--out", required=True)
    p_opt.add_argument("--metrics", required=True)
    p_opt.add_argument("--contract", default="")
    p_opt.add_argument("--maxiter", type=int, default=30)
    p_opt.add_argument("--mtf-freq", type=float, default=50.0)
    p_opt.add_argument("--num-rays", type=int, default=128)
    p_opt.add_argument("--variables", default="")
    p_opt.add_argument("--spec-out", default="")
    p_del = sub.add_parser("deliver")
    p_del.add_argument("--metrics", required=True)
    p_del.add_argument("--candidate", required=True)
    p_del.add_argument("--out-dir", required=True)
    p_del.add_argument("--contract", default="")
    p_del.add_argument("--report", default="")
    args = ap.parse_args()

    def read_contract(path: str):
        if not path:
            return None
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            print(json.dumps({"ok": False, "error": f"contract read failed: {exc}"}, ensure_ascii=False))
            return None

    if args.cmd == "info":
        print(json.dumps({"ok": True, **engine_info()}, ensure_ascii=False, indent=1))
        return 0
    if args.cmd == "create":
        spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
        optic = optic_from_spec(spec)
        out = save_optic(optic, Path(args.out), Path(args.spec_out) if args.spec_out else None)
        write_spec = args.spec_out or str(Path(args.out).with_suffix(".lens.json"))
        if not args.spec_out:
            _write_json(Path(write_spec), spec_from_optic(optic, spec.get("name") or Path(args.out).stem))
        print(json.dumps({"ok": True, "output": out, "spec": write_spec,
                          "engine": engine_info()}, ensure_ascii=False, indent=1))
        return 0
    if args.cmd == "edit":
        optic = load_optic(Path(args.input))
        ops_doc = json.loads(Path(args.ops).read_text(encoding="utf-8"))
        ops = ops_doc.get("ops") if isinstance(ops_doc, dict) else ops_doc
        info = edit_optic(optic, ops or [])
        out = save_optic(optic, Path(args.out), Path(args.spec_out) if args.spec_out else None)
        print(json.dumps({"ok": True, "edit": info, "output": out,
                          "engine": engine_info()}, ensure_ascii=False, indent=1))
        return 0
    if args.cmd == "analyze":
        optic = load_optic(Path(args.input), Path(args.osd) if args.osd else None)
        contract = read_contract(args.contract)
        metrics = analyze_optic(optic, Path(args.input), args.mtf_freq,
                                contract=contract, num_rays=args.num_rays)
        _write_json(Path(args.out), metrics)
        print(json.dumps({
            "ok": True, "out": args.out, "engine": metrics["engine"]["id"],
            "efl_mm": metrics.get("efl_mm"), "fno": metrics.get("working_fno"),
            "rms_worst_um": metrics.get("rms_worst_um"),
            "distortion_pct": metrics.get("distortion_pct"),
            "mtf_available": (metrics.get("mtf") or {}).get("available"),
            "checks": [(c.get("key"), c.get("status")) for c in metrics.get("contract_checks") or []],
        }, ensure_ascii=False, indent=1))
        return 0
    if args.cmd == "optimize":
        optic = load_optic(Path(args.input), Path(args.osd) if args.osd else None)
        contract = read_contract(args.contract)
        baseline = analyze_optic(optic, Path(args.input), args.mtf_freq,
                                 contract=None, num_rays=args.num_rays)
        opt_report = optimize_optic(optic, contract, maxiter=args.maxiter,
                                    mtf_freq=args.mtf_freq,
                                    num_rays=args.num_rays,
                                    variables=args.variables)
        out = save_optic(optic, Path(args.out), Path(args.spec_out) if args.spec_out else None)
        metrics = analyze_optic(optic, Path(args.out), args.mtf_freq,
                                contract=contract, num_rays=args.num_rays)
        metrics["optimization"] = opt_report
        metrics["baseline"] = {
            "efl_mm": baseline.get("efl_mm"),
            "rms_worst_um": baseline.get("rms_worst_um"),
            "distortion_pct": baseline.get("distortion_pct"),
        }
        metrics["output"] = out
        _write_json(Path(args.metrics), metrics)
        print(json.dumps({
            "ok": bool(Path(args.out).exists() and Path(args.metrics).exists()),
            "output": out, "metrics": args.metrics,
            "optimizer": opt_report.get("optimizer"),
            "converged": opt_report.get("success"),
            "message": opt_report.get("message"),
            "initial_merit_rss": opt_report.get("initial_merit_rss"),
            "final_merit_rss": opt_report.get("final_merit_rss"),
            "efl_mm": metrics.get("efl_mm"),
            "rms_worst_um": metrics.get("rms_worst_um"),
            "checks": [(c.get("key"), c.get("status")) for c in metrics.get("contract_checks") or []],
            "engine": engine_info()["id"],
        }, ensure_ascii=False, indent=1))
        return 0
    if args.cmd == "deliver":
        contract = read_contract(args.contract)
        result = deliver(Path(args.metrics), Path(args.candidate), Path(args.out_dir),
                         contract=contract,
                         report_path=Path(args.report) if args.report else None)
        print(json.dumps({"ok": True, "status": result["status"],
                          "summary": result["summary"],
                          "harness_result": str(Path(args.out_dir) / "harness_result.json"),
                          "report": str(Path(args.report) if args.report else Path(args.out_dir) / "report.md")},
                         ensure_ascii=False, indent=1))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
