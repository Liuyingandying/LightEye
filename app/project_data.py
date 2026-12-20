"""Project Data Adapter: turns workspace/Copilot outputs into one UI payload.

Goal (1.1.0): the five-page workbench must work for *any* project, not just the
bundled Cooke sample.  This module is the single place that knows how to read

    <project>/
        project.json, desktop.json
        Designs/*.zmx
        analyses/<version>/   (Copilot ingest output, same layout as versions/)
        versions/<version>/   (legacy sample layout)

and produce

    {
      "schema": "oda.project/1",
      "project": {...},          # always present (may be None for no project)
      "availability": {...},     # per analysis type, from real files
      "versions": [...],         # real version index for the project
      "data": {...} | None,      # legacy workbench shape, only when analyses exist
      "knowledge_cases": [...],  # real cases from the workspace
      "candidates": [...],       # real versions only (no synthetic data)
    }

No synthetic MTF/spot/wavefront data is produced here.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import base64
from datetime import datetime
from pathlib import Path
from typing import Any

from app import analysis_bundle as analysis_bundle_store
from app.candidate_manager import CandidateManager
from app.evaluation_service import EvaluationService
from app import supervisor_readonly
from app import design_contract as design_contract_store
from app import contract_service

log = logging.getLogger(__name__)

SCHEMA = "oda.project/1"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"), parse_constant=lambda _: None)
    except Exception:
        return default


def _rnd(value, nd=5):
    if isinstance(value, (int, float)):
        return round(float(value), nd) if math.isfinite(value) else None
    return value


def _finite(value):
    return isinstance(value, (int, float)) and math.isfinite(value)


def _interp(xs, ys, x):
    """Use only measured points and adjacent brackets, never extrapolate."""
    prev = None
    for xi, yi in zip(xs, ys):
        if not (_finite(xi) and _finite(yi)):
            prev = None
            continue
        if xi == x:
            return yi
        if prev and prev[0] < x < xi:
            return prev[1] + (yi - prev[1]) * (x - prev[0]) / (xi - prev[0])
        prev = (xi, yi)
    return None


def _field_axis(system):
    fields = system.get("fields") or [{}]
    field_type = str(system.get("field_type") or fields[0].get("type") or "").lower()
    if "angle" in field_type:
        return {"label": "视场角", "unit": "°"}
    if "objectheight" in field_type:
        return {"label": "物高", "unit": "mm"}
    if "imageheight" in field_type:
        return {"label": "近轴像高" if "paraxial" in field_type else "实际像高", "unit": "mm"}
    return {"label": "视场", "unit": ""}


def _version_time(vdir, meta):
    if meta.get("created_at"):
        return meta["created_at"]
    try:
        return datetime.strptime(vdir.name[:15], "%Y%m%d_%H%M%S").isoformat()
    except ValueError:
        return ""


def _layout_waves(layout, primary_wave):
    """Older ZOS traces used 0 for the primary wave alongside physical indices."""
    groups = layout.get("rays") or []
    explicit = {g.get("field") for g in groups if g.get("wave") == primary_wave}
    return [dict(g, wave=primary_wave) if g.get("wave") == 0 else g
            for g in groups if g.get("wave") != 0 or g.get("field") not in explicit]


def _valid_grid(grid):
    return any(_finite(v) for row in grid.get("values") or [] for v in row or [])


def _valid_fcd(series, *columns):
    """Require a shared field axis and at least one finite measured pair."""
    axis = series.get("height_mm") or []
    values = [series.get(key) or [] for key in columns]
    return (all(len(col) == len(axis) for col in values)
            and any(all(_finite(x) for x in row) for row in zip(axis, *values)))


def _valid_ri(series):
    values = series.get("relative_illumination") or []
    return (len(values) == len(series.get("height_mm") or [])
            and any(_finite(v) for v in values))


# --------------------------------------------------------------------------- #
# geometry / analysis extraction (ported from the verified extract tool)
# --------------------------------------------------------------------------- #
def _profile(surface: dict, r_max: float | None = None) -> list[list[float]]:
    pts: list[list[float]] = []
    for ring in surface.get("rings") or []:
        if not ring:
            continue
        r = max(math.hypot(p[0], p[1]) for p in ring)
        z = sum(p[2] for p in ring) / len(ring)
        pts.append([r, z])
    if not pts:
        return [[0.0, 0.0]]
    pts.sort(key=lambda p: p[0])
    dedup: list[list[float]] = []
    for p in pts:
        if dedup and abs(p[0] - dedup[-1][0]) < 1e-7:
            dedup[-1] = p
        else:
            dedup.append(p)
    if r_max is not None and dedup[-1][0] > r_max + 1e-9:
        lo = dedup[0]
        for hi in dedup[1:]:
            if hi[0] >= r_max:
                t = (r_max - lo[0]) / (hi[0] - lo[0]) if hi[0] != lo[0] else 0.0
                z = lo[1] + t * (hi[1] - lo[1])
                dedup = [p for p in dedup if p[0] < r_max] + [[r_max, z]]
                break
            lo = hi
    return [[_rnd(p[0], 4), _rnd(p[1], 4)] for p in dedup]


def _extract_lenses(layout: dict) -> list[dict]:
    lenses = []
    for solid in layout.get("solids", []):
        front = _profile(solid["front"])
        rear = _profile(solid["rear"])
        r_max = min(front[-1][0], rear[-1][0])
        front = _profile(solid["front"], r_max)
        rear = _profile(solid["rear"], r_max)
        lenses.append({
            "first_surface": solid["first_surface"],
            "last_surface": solid["last_surface"],
            "material": solid.get("material") or "",
            "semi_diameter": _rnd(solid.get("semi_diameter", r_max), 4),
            "front": front,
            "rear": rear,
        })
    return lenses


def _extract_rays(layout: dict, primary_wave: int = 1) -> list[dict]:
    rays = []
    for group in layout.get("rays", []):
        if group.get("wave") != primary_wave:
            continue
        pupils = [p for p in group.get("pupil_rays", []) if p.get("valid")]
        if not pupils:
            continue
        if len(pupils) > 8:
            idx = [round(i * (len(pupils) - 1) / 7) for i in range(8)]
            pupils = [pupils[i] for i in idx]
        for pr in pupils:
            pts = [[_rnd(p[1], 4), _rnd(p[2], 4)] for p in pr.get("points", [])]
            if len(pts) < 2:
                continue
            rays.append({"field": group.get("field"), "wave": group.get("wave"), "points": pts})
    return rays


def _extract_spot_points(layout: dict) -> list[dict]:
    """Legacy fallback: image-plane intersections from the stored layout rays.

    Used only for older bundles that lack the real StandardSpot scatter
    points.  Centering is per field (not per wavelength) so lateral colour is
    not artificially removed.
    """
    groups: dict[tuple, list[list[float]]] = {}
    for group in layout.get("rays", []):
        for pr in group.get("pupil_rays", []):
            if not pr.get("valid") or not pr.get("points"):
                continue
            last = pr["points"][-1]
            key = (group.get("field"), group.get("wave"))
            groups.setdefault(key, []).append([last[0] * 1000.0, last[1] * 1000.0])
    pts = []
    centers = {}
    for field in {k[0] for k in groups}:
        allxy = [p for (f, _w), xy in groups.items() if f == field for p in xy]
        if allxy:
            centers[field] = (sum(p[0] for p in allxy) / len(allxy),
                              sum(p[1] for p in allxy) / len(allxy))
    for (field, wave), xy in groups.items():
        cx, cy = centers.get(field, (0.0, 0.0))
        for x, y in xy:
            pts.append({"field": field, "wave": wave,
                        "x_um": _rnd(x - cx, 4), "y_um": _rnd(y - cy, 4)})
    return pts


def _decimate_rings(rings: list, stride: int = 2) -> list:
    """Decimate angular samples while preserving the 3D surface geometry."""
    out = []
    for ring in rings or []:
        if not ring:
            continue
        if len(ring) < 3 * stride:
            out.append([[_rnd(p[0], 5), _rnd(p[1], 5), _rnd(p[2], 5)] for p in ring])
        else:
            step = max(1, int(stride))
            sel = ring[::step]
            out.append([[_rnd(p[0], 5), _rnd(p[1], 5), _rnd(p[2], 5)] for p in sel])
    return out


def _view3d_payload(layout: dict, osd: dict, surfaces: list[dict]) -> dict:
    """Compact real 3D scene (mm, Zemax global Z=optical axis) for WebGL."""
    if not layout or layout.get("error"):
        return {}
    solids = []
    for sol in layout.get("solids", []):
        fr, rr = sol.get("front") or {}, sol.get("rear") or {}
        solids.append({
            "first_surface": sol.get("first_surface"),
            "last_surface": sol.get("last_surface"),
            "material": sol.get("material") or "",
            "semi_diameter": sol.get("semi_diameter"),
            "center_thickness": sol.get("center_thickness"),
            "front": {"rings": _decimate_rings(fr.get("rings") or []),
                      "center": fr.get("center")},
            "rear": {"rings": _decimate_rings(rr.get("rings") or []),
                     "center": rr.get("center")},
        })
    # Surface wireframes / picking data, aligned to LDE surface indices.
    raw_surfs = layout.get("surfaces") or []
    surf_scene = []
    for s in surfaces:
        idx = int(s.get("index", 0))
        raw = raw_surfs[idx] if idx < len(raw_surfs) else {}
        surf_scene.append({
            "index": idx, "radius": s.get("radius"), "thickness": s.get("thickness"),
            "material": s.get("material") or "", "semi_diameter": s.get("semi_diameter"),
            "is_stop": bool(s.get("is_stop")), "type": s.get("type"),
            "conic": raw.get("conic", s.get("conic")), "comment": raw.get("comment") or s.get("comment") or "",
            "approximate": bool(raw.get("approximate")),
            "center": raw.get("center") or [0, 0, s.get("z", 0)],
            "rings": _decimate_rings(raw.get("rings") or []),
        })
    rays = []
    for group in layout.get("rays", []):
        rs = []
        for pr in group.get("pupil_rays", []):
            pts = [[_rnd(p[0], 4), _rnd(p[1], 4), _rnd(p[2], 4)]
                   for p in (pr.get("points") or [])]
            if len(pts) >= 2:
                rs.append({"points": pts, "valid": bool(pr.get("valid"))})
        if rs:
            rays.append({"field": group.get("field"), "wave": group.get("wave"),
                         "rays": rs})
    stop = next((s for s in surf_scene if s.get("is_stop")), None)
    image = surf_scene[-1] if surf_scene else None
    # Image semi-diameter is often 0 in the LDE; use ray landing extent.
    max_img_r = 0.0
    for g in rays:
        for pr in g["rays"]:
            if pr["valid"] and pr["points"]:
                x, y, _z = pr["points"][-1]
                max_img_r = max(max_img_r, math.hypot(x, y))
    if image is not None and (not image.get("semi_diameter") or image["semi_diameter"] <= 0):
        image = dict(image)
        image["semi_diameter"] = _rnd(max_img_r * 1.12, 4)
        image["estimated_aperture"] = True
        surf_scene[-1] = image
    return {
        "units": "mm",
        "coordinate_system": "Zemax global, Z = optical axis",
        "bounds": layout.get("bounds") or {},
        "verification": layout.get("verification") or {},
        "solids": solids,
        "surfaces": surf_scene,
        "rays": rays,
        "stop_surface": stop,
        "image_surface": image,
        "source": "layout3d.json real surfaces + ZOS batch ray trace",
    }


def _fcd_series(analyses: dict, osd: dict) -> list[dict]:
    fcd_doc = analyses.get("fcd") or {}
    wls = (osd.get("system") or {}).get("wavelengths") or []
    out = []
    for i, s in enumerate(fcd_doc.get("series") or []):
        desc = str(s.get("description") or "")
        mt = re.search(r"([0-9]*\.?[0-9]+)\s*([μµu]m|nm)\b", desc, re.I)
        wl_nm = s.get("wavelength_nm")
        if mt:
            wl_nm = float(mt[1]) * (1.0 if mt[2].lower() == "nm" else 1000.0)
        elif wl_nm is None and i < len(wls):
            wl_nm = wls[i].get("nm")
        is_primary = any(w.get("primary") and _finite(w.get("nm"))
                         and _finite(wl_nm) and abs(w["nm"] - wl_nm) < 0.01
                         for w in wls)
        out.append({
            "series_index": s.get("series_index", i),
            "description": desc,
            "wavelength_nm": _rnd(wl_nm, 2) if wl_nm is not None else None,
            "is_primary": bool(is_primary),
            "field_coordinate": s.get("field_coordinate"),
            "field_unit": s.get("field_unit"),
            "height_mm": [_rnd(v, 4) for v in s.get("height_mm", [])],
            "tangential_shift_mm": [_rnd(v, 5) for v in s.get("tangential_shift_mm", [])],
            "sagittal_shift_mm": [_rnd(v, 5) for v in s.get("sagittal_shift_mm", [])],
            "distortion_pct": [_rnd(v, 5) for v in s.get("distortion_pct", [])],
        })
    return out


def _element_summary(osd: dict) -> tuple[int, list[str]]:
    """Count glass segments from surfaces (works around historical OSD files).

    The old ``elements`` reader used ``i += 2`` and under-counted cemented
    systems.  The surface list is complete, so derive the count/glasses there.
    """
    surfs = {s.get("index"): s for s in osd.get("surfaces", [])}
    indices = sorted(k for k in surfs if isinstance(k, int))
    count = 0
    glasses = set()
    for pos, i in enumerate(indices):
        if i == 0 or pos == len(indices) - 1:
            continue
        mat = str(surfs[i].get("material") or "")
        if mat and mat not in ("", "MIRROR") and (i + 1) in surfs:
            count += 1
            glasses.add(mat)
    return count, sorted(glasses)


def _mtf_at(series: list[dict], f: float) -> list[dict]:
    rows = []
    for s in series:
        rows.append({
            "description": s.get("description", ""), "freq": f,
            "T": _rnd(_interp(s.get("freq_lpmm") or [], s.get("T") or [], f), 5),
            "S": _rnd(_interp(s.get("freq_lpmm") or [], s.get("S") or [], f), 5),
        })
    return rows


def _mtf50(series: list[dict], target: float = 0.3) -> dict:
    out = {}
    for s in series:
        freq, t = s.get("freq_lpmm") or [], s.get("T") or []
        crossing = None
        for i in range(1, min(len(freq), len(t))):
            if (all(_finite(q) for q in (freq[i-1], freq[i], t[i-1], t[i]))
                    and t[i-1] >= target >= t[i]):
                crossing = _interp([t[i], t[i-1]], [freq[i], freq[i-1]], target)
                break
        out[s.get("description", "")] = _rnd(crossing, 2)
    return out


_IMAGE_MAX_BYTES = 1_500_000  # per png; larger images are skipped honestly


def _version_images(vdir: Path) -> dict:
    """Real per-version Zemax export images as data URIs (no shared static assets)."""
    out: dict = {}
    img_dir = vdir / "images"
    if not img_dir.is_dir():
        return out
    for key, fname in (("layout_3d", "layout_3d.png"),
                       ("layout_cross_section", "layout_cross_section.png")):
        p = img_dir / fname
        try:
            if p.is_file() and p.stat().st_size <= _IMAGE_MAX_BYTES:
                out[key] = "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode("ascii")
        except OSError:
            continue
    return out


def _version_payload(vdir: Path) -> dict | None:
    metrics = _read_json(vdir / "metrics.json")
    osd = _read_json(vdir / "osd.json")
    analyses = _read_json(vdir / "analyses.json")
    layout = _read_json(vdir / "layout3d.json") or {}
    if not metrics or not osd or not isinstance(analyses, dict):
        return None
    system = osd.get("system") or {}
    wavelengths = system.get("wavelengths") or []
    primary = next((w.get("index") or i for i, w in enumerate(wavelengths, 1)
                    if w.get("primary")), 1)
    if layout and not layout.get("error"):
        layout["rays"] = _layout_waves(layout, primary)
    for key in ("mtf", "spot", "fcd", "wavefront", "relative_illumination",
                "ray_fan", "encircled_energy"):
        if not isinstance(analyses.get(key), dict):
            analyses[key] = {}
    # Historical OSD/metrics under-count cemented segments; the surface list
    # is complete, so correct the two display summaries without editing files.
    n_elem, glasses = _element_summary(osd)
    metrics = dict(metrics)
    metrics["n_elements"] = n_elem
    metrics["glasses"] = glasses

    surfaces = []
    for s in osd.get("surfaces", []):
        sl = (layout.get("surfaces") or [])
        sl = sl[s["index"]] if s["index"] < len(sl) else {}
        surfaces.append({
            "index": s["index"], "radius": s.get("radius"), "thickness": s.get("thickness"),
            "material": s.get("material") or "", "semi_diameter": s.get("semi_diameter"),
            "is_stop": bool(s.get("is_stop")), "type": s.get("type"),
            "z": (sl.get("center") or (s.get("global") or {}).get("offset") or [0, 0, 0])[2],
            "comment": s.get("comment"), "conic": s.get("conic"),
        })

    mtf_series = [f for f in analyses["mtf"].get("fields") or []
                  if f.get("freq_lpmm") and (f.get("T") or f.get("S"))]
    # Keep the full captured frequency range.  The old adapter truncated at
    # 110 lp/mm and plotted on a hard-coded 0..100 axis; the real ZOS FFT MTF
    # for this system extends to ~570 lp/mm, and other systems differ.
    mtf_fields = []
    for i, s in enumerate(mtf_series):
        freq = s["freq_lpmm"]
        mtf_fields.append({
            "index": s.get("series_index", i), "description": s.get("description", ""),
            "labels": s.get("labels", []),
            "freq": freq,
            "T": s.get("T") or [],
            "S": s.get("S") or [],
        })
    frequencies = [x for f in mtf_fields for x in f["freq"] if _finite(x)]
    actual_max = max(frequencies, default=None)
    mtf = {
        "x_label": "spatial frequency (lp/mm)",
        "y_label": "MTF",
        "fields": mtf_fields,
        "max_freq_lpmm": actual_max,
        "x_range_lpmm": [min(frequencies), actual_max] if frequencies else [],
        "at50": _mtf_at(mtf_series, 50.0) if mtf_series else [],
        "mtf50": _mtf50(mtf_series),
    }

    fcd_all = _fcd_series(analyses, osd)
    fcd_s = next((s for s in fcd_all if s.get("is_primary")), None) or \
        (fcd_all[0] if fcd_all else None)
    fcd = {}
    if fcd_s:
        fcd = {
            "description": fcd_s.get("description", ""),
            "wavelength_nm": fcd_s.get("wavelength_nm"),
            "is_primary": fcd_s.get("is_primary"),
            "field_coordinate": fcd_s.get("field_coordinate"),
            "field_unit": fcd_s.get("field_unit"),
            "height_mm": fcd_s.get("height_mm", []),
            "tangential_shift_mm": fcd_s.get("tangential_shift_mm", []),
            "sagittal_shift_mm": fcd_s.get("sagittal_shift_mm", []),
            "distortion_pct": fcd_s.get("distortion_pct", []),
            "series": fcd_all,
        }

    ray_fan = []
    for s in analyses.get("ray_fan", {}).get("series", []):
        if s.get("series_index") in (0, 4):
            ray_fan.append({
                "index": s["series_index"], "description": s.get("description", ""),
                "pupil": [_rnd(v, 4) for v in s["pupil"]],
                "wavelengths": s.get("labels", []),
                "columns": [[_rnd(v, 5) for v in col] for col in s.get("columns", [])],
            })

    spot_doc = analyses.get("spot", {})
    sampling = spot_doc.get("point_sampling") or {}
    stale = (sampling.get("engine") == "ZOS-API batch ray trace"
             and sampling.get("wave_index_base") != 1)
    # Optiland stores one polychromatic RMS about the shared field centroid.
    # Per-wavelength radii are diagnostic data, not the field result.
    engine = analyses.get("engine") or {}
    is_optiland = str(engine.get("id") if isinstance(engine, dict) else engine).lower() == "optiland"
    existing = metrics.get("spot_rms_um")
    if is_optiland or not isinstance(existing, list):
        reported = {item.get("field"): item for item in (existing or [])
                    if isinstance(item, dict) and _finite(item.get("rms_um"))}
        field_rms = []
        for field in spot_doc.get("fields", []):
            index = field.get("field")
            channels = field.get("per_wavelength") or []
            if _finite(field.get("rms_um")):
                basis = "polychromatic" if len(channels) > 1 else "field"
                field_rms.append({"field": index, "rms_um": field["rms_um"], "basis": basis})
            elif index in reported:
                field_rms.append(reported[index])
            elif len(channels) == 1 and _finite(channels[0].get("rms_um")):
                field_rms.append({"field": index, "rms_um": channels[0]["rms_um"],
                                  "basis": "monochromatic"})
        if field_rms:
            metrics["spot_rms_um"] = field_rms
            if is_optiland and all(row.get("basis") == "polychromatic" for row in field_rms):
                sampling = dict(sampling)
                rings = sampling.get("num_rings")
                pattern = sampling.get("pattern") or (f"{rings} 环" if rings else "Optiland")
                sampling["pattern"] = f"{pattern} · 逐视场多色 RMS"
    spot = []
    for f in spot_doc.get("fields", []):
        per = []
        for w in f.get("per_wavelength", []):
            per.append({
                "wave": w["wave"], "rms_um": _rnd(w.get("rms_um"), 4),
                "rms_x_um": _rnd(w.get("rms_x_um"), 4),
                "rms_y_um": _rnd(w.get("rms_y_um"), 4),
                "geo_um": _rnd(w.get("geo_um"), 4),
                "ref_x_mm": _rnd(w.get("ref_x_mm"), 6),
                "ref_y_mm": _rnd(w.get("ref_y_mm"), 6),
                "point_rms_um": _rnd(w.get("point_rms_um"), 4),
                "centroid_x_um": _rnd(w.get("centroid_x_um"), 4),
                "centroid_y_um": _rnd(w.get("centroid_y_um"), 4),
                "points": [] if stale else w.get("points") or [],
                "ref_x_um": w.get("ref_x_um"), "ref_y_um": w.get("ref_y_um"),
            })
        spot.append({"field": f["field"], "per_wavelength": per})
    spot_points = [{"field": f["field"], "wave": w["wave"],
                    "x_um": pt[0], "y_um": pt[1]}
                   for f in spot for w in f["per_wavelength"] for pt in w["points"]]
    measured = bool(spot_points)
    if not measured:
        spot_points = _extract_spot_points(layout)
        if spot_points:
            sampling = {"pattern": "layout_rays", "reference": "field_centroid"}

    wf = analyses.get("wavefront", {})
    wf_grids = [dict(g, data_available=_valid_grid(g)) for g in wf.get("grids") or []]
    wavefront = {
        "header": wf.get("header", []),
        "grids": wf_grids,
        "grid_values_available": any(g["data_available"] for g in wf_grids),
    }

    ri_doc = analyses.get("relative_illumination") or {}
    ri_series = []
    for s in ri_doc.get("series", []) if isinstance(ri_doc, dict) else []:
        if not _valid_ri(s):
            continue
        ri_series.append({
            "series_index": s.get("series_index", 0),
            "description": s.get("description", ""),
            "labels": s.get("labels", []),
            "height_mm": [_rnd(v, 4) for v in s.get("height_mm", [])],
            "relative_illumination": [_rnd(v, 6) for v in s.get("relative_illumination", [])],
            "f_number_efficiency": [_rnd(v, 6) for v in s.get("f_number_efficiency", [])],
        })
    relative_illumination = {
        "available": bool(ri_series),
        "header": (ri_doc.get("header", []) if isinstance(ri_doc, dict) else []),
        "series": ri_series,
    }

    ee = [{"description": s.get("description", ""),
           "radius_um": [_rnd(v, 3) for v in s.get("radius_um", []) if v <= 5.0],
           "fraction": [_rnd(v, 5) for r, v in zip(s.get("radius_um", []), s.get("fraction", [])) if r <= 5.0]}
          for s in analyses.get("encircled_energy", {}).get("series", [])]

    view3d = _view3d_payload(layout or {}, osd, surfaces)

    proj = _read_json(vdir.parent.parent / "project.json", {}) or {}
    versions = proj.get("versions", [])
    meta = next((v for v in versions if v.get("version_id") == vdir.name), {}) or {}

    return {
        "version_id": vdir.name,
        "version_dir": str(vdir),
        "comparison": meta.get("comparison"),
        "engineering": _read_json(vdir / "engineering.json", {}),
        "label": meta.get("label") or vdir.name,
        "created_at": _version_time(vdir, meta),
        "sha256": meta.get("sha256") or metrics.get("sha256") or "",
        "source_file": meta.get("source_file") or metrics.get("source_file") or "",
        "metrics": metrics,
        "engine": analyses.get("engine") or {"id": "zemax", "name": "Ansys Zemax OpticStudio 2024 R1", "method": "ZOS-API"},
        "backfill": analyses.get("backfill") or {},
        "system": system,
        "field_axis": _field_axis(system),
        "surfaces": surfaces,
        "lenses": _extract_lenses(layout or {}),
        "rays": _extract_rays(layout, primary),
        "spot_points": spot_points,
        "spot_meta": {
            "points_available": measured,
            "point_sampling": sampling,
            "points_error": "旧缓存波长编号有误，请重新采集" if stale else spot_doc.get("points_error") or "",
        },
        "layout_bounds": (layout or {}).get("bounds", {}),
        "layout_verification": (layout or {}).get("verification", {}),
        "view3d": view3d,
        "mtf": mtf,
        "fcd": fcd or {},
        "ray_fan": ray_fan,
        "spot": spot,
        "wavefront": wavefront,
        "relative_illumination": relative_illumination,
        "encircled_energy": ee,
        "images": _version_images(vdir),
    }


def _version_index(vdir: Path) -> dict | None:
    metrics = _read_json(vdir / "metrics.json")
    if not metrics:
        return None
    osd = _read_json(vdir / "osd.json") or {}
    n_elem = _element_summary(osd)[0] if osd.get("surfaces") else metrics.get("n_elements")
    proj = _read_json(vdir.parent.parent / "project.json", {}) or {}
    meta = next((v for v in proj.get("versions", []) if v.get("version_id") == vdir.name), {}) or {}
    mtf_series = ((_read_json(vdir / "analyses.json") or {}).get("mtf") or {}).get("fields") or []
    at50 = _mtf_at(mtf_series, 50.0) if mtf_series else []
    mtf50 = min([r["T"] for r in at50 if r["T"] is not None], default=None)
    return {
        "version_id": vdir.name,
        "label": meta.get("label") or vdir.name,
        "created_at": _version_time(vdir, meta),
        "sha256": meta.get("sha256") or metrics.get("sha256") or "",
        "source_file": meta.get("source_file") or "",
        "n_surfaces": metrics.get("n_surfaces"),
        "n_elements": n_elem,
        "efl_mm": (metrics.get("first_order") or {}).get("efl"),
        "fno_working": (metrics.get("first_order") or {}).get("working_fno"),
        "total_track_mm": metrics.get("total_track_mm"),
        "rms_worst_um": metrics.get("spot_worst_rms_um"),
        "mtf50_worst_T": mtf50,
        "max_distortion_pct": metrics.get("max_distortion_pct"),
        "max_astigmatism_mm": metrics.get("max_astigmatism_mm"),
        "dir": str(vdir),
    }


def _contract_sha(contract: dict | None) -> str:
    return design_contract_store.contract_sha256(contract) if contract else ""


def _candidate_audit(project_dir: Path | str, contract: dict | None) -> list[dict]:
    return CandidateManager(project_dir).list_audited(_contract_sha(contract))


def _best_verified(project_dir: Path | str, contract: dict | None) -> dict | None:
    best = CandidateManager(project_dir).best_audited(_contract_sha(contract))
    return best if best and best.get("verification_status") == "VERIFIED" else None


def _legacy_audit_summary(project_dir: Path | str, contract: dict | None) -> dict:
    audit = CandidateManager(project_dir).audit(_contract_sha(contract))
    return {k: audit.get(k) for k in
            ("n_candidates", "n_accepted", "n_legacy_unverified", "n_verified",
             "generated_at")}


class ProjectDataAdapter:
    """Builds the UI payload for one workspace project (or for no project)."""

    def __init__(self, workspace):
        self.workspace = workspace

    # ------------------------------------------------------------------ #
    def _version_dirs(self, project) -> list[Path]:
        out: list[Path] = []
        for sub in ("analyses", "versions"):
            base = project.path / sub
            if not base.exists():
                continue
            for child in sorted(base.iterdir()):
                if child.is_dir() and ((child / "metrics.json").exists()):
                    out.append(child)
        # Order chronologically by version dir name (timestamps) so a newly
        # ingested analysis version becomes the latest version even when an
        # older seed lives under versions/.  For identical names prefer the
        # analyses/ copy (dedupe keeps the first).
        seen: set[str] = set()
        out.sort(key=lambda p: (p.name, 0 if p.parent.name == "analyses" else 1))
        unique = []
        for p in out:
            if p.name in seen:
                continue
            seen.add(p.name)
            unique.append(p)
        return unique

    def _availability(self, vdirs: list[Path]) -> dict[str, bool]:
        if not vdirs:
            return {k: False for k in
                    ("prescription", "osd", "mtf", "spot", "wavefront", "field_curvature",
                     "distortion", "relative_illumination", "ray_fan", "layout3d",
                     "encircled_energy", "metrics")}
        latest = vdirs[-1]
        ana = _read_json(latest / "analyses.json", {}) or {}
        layout = _read_json(latest / "layout3d.json", {}) or {}
        wf_grids = (ana.get("wavefront") or {}).get("grids") or []
        wf_data = any(_valid_grid(g) for g in wf_grids)
        fcd = (ana.get("fcd") or {}).get("series") or []
        return {
            "prescription": (latest / "prescription.txt").exists() or bool(_read_json(latest / "osd.json")),
            "osd": bool(_read_json(latest / "osd.json")),
            "mtf": bool((ana.get("mtf") or {}).get("fields")),
            "spot": bool((ana.get("spot") or {}).get("fields")),
            "wavefront": bool(wf_data),
            "field_curvature": any(_valid_fcd(q, "tangential_shift_mm", "sagittal_shift_mm") for q in fcd),
            "distortion": any(_valid_fcd(q, "distortion_pct") for q in fcd),
            "relative_illumination": any(_valid_ri(q) for q in (ana.get("relative_illumination") or {}).get("series") or []),
            "ray_fan": bool((ana.get("ray_fan") or {}).get("series")),
            "layout3d": bool(layout.get("surfaces")) and not layout.get("error"),
            "encircled_energy": bool((ana.get("encircled_energy") or {}).get("series")),
            "metrics": bool(metrics := _read_json(latest / "metrics.json")) and bool(metrics),
        }

    def _analysis_versions(self, payloads: list[dict]) -> list[dict]:
        out = []
        for i, v in enumerate(payloads):
            m = v.get("metrics", {})
            at50 = v.get("mtf", {}).get("at50", [])
            worst_t = min([r["T"] for r in at50 if r["T"] is not None], default=None)
            mtf_freq = 50.0
            if worst_t is None:
                # Microscope systems cut off below 50 lp/mm; use the mid-band
                # probe computed by the same ingest pipeline (never fabricated).
                mid = ((m.get("mtf_probe") or {}).get("mtf_mid") or {})
                tv = [x for x in (mid.get("T") or []) if x is not None]
                if tv:
                    worst_t = min(tv)
                    mtf_freq = mid.get("freq_lpmm")
            out.append({
                "id": v["version_id"],
                "label": v.get("label") or v["version_id"],
                "round": f"R{i + 1}",
                "rms": m.get("spot_worst_rms_um"),
                "mtf": worst_t,
                "mtf_freq": mtf_freq,
                "distortion": m.get("max_distortion_pct"),
                "elements": m.get("n_elements"),
                "track": m.get("total_track_mm"),
                "real": True,
                "note": "Zemax 实测",
            })
        return [c for c in out if c["rms"] is not None and c["mtf"] is not None]

    def _candidates(self, payloads: list[dict]) -> list[dict]:
        """Deprecated alias kept for older callers; use _analysis_versions."""
        return self._analysis_versions(payloads)

    def _knowledge_library(self) -> dict:
        from .initial_design import available_cases
        cases = available_cases()
        exp_dir = Path(__file__).resolve().parent.parent / "resources" / "copilot" / "knowledge" / "kb" / "experiences"
        experiences = []
        for p in sorted(exp_dir.glob("*.json")):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            experiences.append({
                "experience_id": d.get("experience_id"),
                "problem": d.get("problem"),
                "evidence_level": d.get("evidence_level"),
                "baseline_model_hash": d.get("baseline_model_hash"),
                "tradeoffs": d.get("tradeoffs"),
                "failed_reason": d.get("failed_reason"),
            })
        return {"cases": cases, "experiences": experiences,
                "case_count": len(cases), "experience_count": len(experiences)}

    def _knowledge_cases(self) -> list[dict]:
        cases = []
        ws = self.workspace.workspace
        if not ws:
            return cases
        for p in ws.projects:
            vdirs = self._version_dirs(p)
            latest = vdirs[-1] if vdirs else None
            metrics = _read_json(latest / "metrics.json", {}) if latest else {}
            # version must be a JSON-serializable index, never a Path
            latest_idx = None
            if latest:
                latest_idx = _version_index(latest) or {
                    "version_id": latest.name, "label": latest.name,
                    "created_at": "", "sha256": "",
                }
            cases.append({
                "id": p.project_id,
                "name": p.name,
                "type": p.kind or "光学设计项目",
                "real": bool(latest),
                "version": latest_idx,
                "elements": metrics.get("n_elements"),
                "surfaces": metrics.get("n_surfaces"),
                "efl": (metrics.get("first_order") or {}).get("efl"),
                "fno": (metrics.get("first_order") or {}).get("working_fno"),
                "na": None,
                "field": "",
                "source": "ZMX 实测" if latest else "待采集",
                "license": "内部课程数据 · 仅用于本项目",
                "conf": "1.00" if latest else "N/A",
                "path": str(p.path),
                "note": p.name,
                "features": ["当前工作区内的真实项目"],
                "conditions": ["见成像分析页"],
                "similar": [],
            })
        return cases

    # ------------------------------------------------------------------ #
    def payload_for(self, project) -> dict:
        versions_idx: list[dict] = []
        version_payloads: list[dict] = []
        if project:
            for vdir in self._version_dirs(project):
                idx = _version_index(vdir)
                if idx:
                    versions_idx.append(idx)
                vp = _version_payload(vdir)
                if vp:
                    version_payloads.append(vp)
        latest = version_payloads[-1] if version_payloads else None
        previous = version_payloads[-2] if len(version_payloads) > 1 else None
        availability = self._availability(self._version_dirs(project) if project else [])
        req = design_contract_store.load_contract(project.path if project else None)
        data = None
        analysis_versions = self._analysis_versions(version_payloads)
        if latest:
            # Targets come only from this project's requirement. No requirement
            # -> targets stay None; the UI shows 未设定 and never borrows
            # another project's thresholds.
            req_targets = design_contract_store.structured_to_targets(req.get("structured") or {}) if req else {}
            extra_targets = {k: v for k, v in ((req or {}).get("targets") or {}).items()
                             if isinstance(v, dict) and v.get("value") is not None}
            req_targets.update(extra_targets)
            data = {
                "project": {
                    "project_id": project.project_id,
                    "title": project.name,
                    "created_at": project.updated_at or "",
                    "versions": versions_idx,
                    "latest": latest["version_id"],
                },
                "optimized": latest,
                "baseline": previous,
                "microscope": None,
                "analysis_versions": analysis_versions,
                # Deprecated alias: these are Zemax analysis versions, not
                # CandidateManager candidates.  New UI reads analysis_versions.
                "candidates": analysis_versions,
                "targets": req_targets or None,
                "targets_source": "requirement" if (req_targets or extra_targets) else "unset",
                "provenance": {
                    "source": f"{project.project_id}/{latest['version_id']}",
                    "sha256": latest.get("sha256", ""),
                    "note": "Zemax 采集结果，由 Project Data Adapter 读取",
                },
            }
        ws = self.workspace.workspace
        return {
            "schema": SCHEMA,
            "generated_at": _now(),
            "project": None if not project else {
                "id": project.project_id,
                "name": project.name,
                "kind": project.kind or "",
                "status": "ready" if latest else ("imported" if project.source_zmx else "empty"),
                "path": str(project.path),
                "created_at": project.updated_at or "",
                "updated_at": project.updated_at or "",
                "source_zmx": project.source_zmx or "",
                "sha256": project.sha256 or (latest.get("sha256") if latest else ""),
                "version_label": latest["label"] if latest else "",
                "version_id": latest["version_id"] if latest else "",
                "workspace_name": ws.name if ws else "",
                "workspace_path": str(ws.path) if ws else "",
            },
            "availability": availability,
            "versions": versions_idx,
            "data": data,
            "requirement": req,
            "contract_state": contract_service.contract_health(req),
            "knowledge_cases": self._knowledge_cases(),
            "knowledge_library": self._knowledge_library(),
            "candidates_v2": (_candidate_audit(project.path, req)
                              if project else []),
            "best_candidate": (_best_verified(project.path, req)
                               if project else None),
            "legacy_candidate_audit": (_legacy_audit_summary(project.path, req)
                                       if project else {}),
            "supervisor_state": (supervisor_readonly.supervisor_state(project.path)
                                 if project else {"runs": [], "candidates": []}),
            "evaluations": EvaluationService(project.path).list() if project else [],
            "analysis_bundles": (analysis_bundle_store.load_bundles(project.path)
                                 if project else []),
        }

    def chat_payload_for(self, project) -> dict:
        """Fast startup payload for the conversation workbench.

        Heavy Zemax analysis/version payloads are loaded lazily in the
        background and only activated when a legacy optical page is opened.
        """
        if not project:
            return self.empty_payload()
        req = design_contract_store.load_contract(project.path)
        ws = self.workspace.workspace
        versions = getattr(project, "versions", None) or []
        latest = versions[-1] if versions else {}
        return {
            "schema": SCHEMA,
            "generated_at": _now(),
            "lite": True,
            "project": {
                "id": project.project_id,
                "name": project.name,
                "kind": project.kind or "",
                "status": "ready" if latest else ("imported" if project.source_zmx else "empty"),
                "path": str(project.path),
                "created_at": project.updated_at or "",
                "updated_at": project.updated_at or "",
                "source_zmx": project.source_zmx or "",
                "sha256": project.sha256 or (latest.get("sha256") if latest else ""),
                "version_label": latest.get("label", "") if latest else "",
                "version_id": latest.get("version_id", "") if latest else "",
                "workspace_name": ws.name if ws else "",
                "workspace_path": str(ws.path) if ws else "",
            },
            "availability": {},
            "versions": [],
            "data": None,
            "requirement": req,
            "contract_state": contract_service.contract_health(req),
            "knowledge_cases": [],
            "knowledge_library": {},
            "candidates_v2": (_candidate_audit(project.path, req)
                              if project else []),
            "best_candidate": None,
            "legacy_candidate_audit": {},
            "supervisor_state": {"runs": [], "candidates": []},
            "evaluations": [],
            "analysis_bundles": [],
        }

    def empty_payload(self) -> dict:
        return {
            "schema": SCHEMA,
            "generated_at": _now(),
            "project": None,
            "availability": {k: False for k in
                             ("prescription", "osd", "mtf", "spot", "wavefront", "field_curvature",
                              "distortion", "relative_illumination", "ray_fan", "layout3d",
                              "encircled_energy", "metrics")},
            "versions": [],
            "data": None,
            "requirement": None,
            "contract_state": contract_service.contract_health(None),
            "knowledge_cases": self._knowledge_cases(),
            "knowledge_library": self._knowledge_library(),
            "candidates_v2": [],
            "best_candidate": None,
            "legacy_candidate_audit": {},
            "supervisor_state": {"runs": [], "candidates": []},
            "evaluations": [],
        }
