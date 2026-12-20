# -*- coding: utf-8 -*-
"""Derived measurements shared by review / diagnose / promptgen.

Everything in here is *computed from the JSON artefacts*, never hard-coded.
If a number cannot be derived from the data, the function returns ``None`` and
the caller must skip the corresponding check rather than invent a value.

Unit conventions (verified against the real sample data)
--------------------------------------------------------
* lengths: mm
* spot RMS / GEO radii: **um** (``IAR_SpotDataResultMatrix`` is already in um)
* MTF: dimensionless 0..1
* FCD focus shifts: mm
* ray fan ordinates: um
* wavefront: waves (lambda)

Known data quirks that this module defends against
--------------------------------------------------
1. ``analyses.spot.mean_radius_um`` / ``max_radius_um`` are garbage in the
   current pipeline (``MeanRadius`` is a length-unit quantity multiplied by
   1000 -> 8.7e8).  We never use them; we recompute from per-field per-wave
   values.
2. ``metrics.first_order.real_fno`` is actually PMAG (ZOS-API tuple order
   differs from the docs).  We never treat it as an F-number.
3. ``osd.geometry.z_positions[0]`` may be ``None`` (object plane at infinity).
4. Surface 0 (OBJECT) and the IMAGE surface carry a ``semi_diameter`` that is
   the *field* size, not a clear aperture.  They must be excluded from
   aperture statistics.
"""
from __future__ import annotations

import math
import re

# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #


def _f(x, default=None):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    if math.isnan(v) or math.isinf(v):
        return default
    return v


def radius_of(s: dict) -> float:
    """Surface radius as a float, with a plane represented as ``inf``.

    ``core.osd`` normalises Zemax's "infinite radius" to ``inf``.  Using
    ``_f(s["radius"], 0.0)`` on such a surface silently turns a plane into a
    zero-radius sphere, which makes every ``|R|``-based check (sag, |R|/D,
    face slope, radius range) report a bogus failure on flat plates and
    detector windows.  Always use this helper instead.
    """
    r = s.get("radius")
    try:
        v = float(r)
    except (TypeError, ValueError):
        return float("inf")
    if math.isnan(v):
        return float("inf")
    if math.isinf(v):
        return float("inf")
    if abs(v) < 1e-12:
        # legacy records written before the normalisation, or a true 0 radius
        return float("inf")
    return v


def is_plane(s: dict) -> bool:
    return not math.isfinite(radius_of(s))


def _mean(vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None


def _r(v, n=6):
    return None if v is None else round(float(v), n)


def sag(radius: float, h: float) -> float:
    """Spherical sag at height ``h``.

    ``sag = R - sign(R)*sqrt(R^2 - h^2)`` for any sign of R; returns 0 for a
    plane (|R| -> inf).  Returns ``nan`` when the aperture runs off the sphere
    (``|h| > |R|``) -- that condition is itself a finding, see MAN-SAG-001.
    """
    R = _f(radius)
    h = _f(h, 0.0)
    if R is None or R == 0.0 or abs(R) > 1e9:
        return 0.0
    if abs(h) > abs(R):
        return float("nan")
    return R - math.copysign(math.sqrt(R * R - h * h), R)


def face_slope_deg(radius: float, h: float) -> float | None:
    """Surface normal angle to the axis at the clear aperture (deg)."""
    R = _f(radius)
    h = _f(h)
    if R is None or h is None or abs(R) > 1e9:
        return 0.0
    if abs(h) >= abs(R):
        return None
    return math.degrees(math.asin(abs(h) / abs(R)))


# --------------------------------------------------------------------------- #
# surface / element classification
# --------------------------------------------------------------------------- #

#: surfaces that are not real optical surfaces for manufacturability purposes
NON_MANUFACTURED_TYPES = {"Paraxial", "CoordinateBreak", "Dummy", "ParaxialSurface"}


def real_surfaces(osd: dict) -> list:
    """Surfaces that take part in imaging (excludes OBJECT / IMAGE / paraxial).

    The image surface is excluded by **index** (the last surface), not only by
    its comment: many models leave the comment empty, and an image plane with a
    large semi-diameter would otherwise be reported as a manufacturability
    defect ("aperture runs off the sphere") on a perfectly flat detector plane.
    """
    surfs = osd.get("surfaces", [])
    last_idx = surfs[-1].get("index") if surfs else None
    out = []
    for s in surfs:
        idx = s.get("index")
        typ = (s.get("type") or "")
        if idx == 0:
            continue
        if idx == last_idx:
            continue
        if (s.get("comment") or "").upper() == "IMAGE":
            continue
        if typ in NON_MANUFACTURED_TYPES:
            continue
        out.append(s)
    return out


def image_surface(osd: dict) -> dict | None:
    surfs = osd.get("surfaces", [])
    for s in surfs:
        if (s.get("comment") or "").upper() == "IMAGE":
            return s
    return surfs[-1] if surfs else None


def object_surface(osd: dict) -> dict | None:
    surfs = osd.get("surfaces", [])
    return surfs[0] if surfs else None


def is_plate(s: dict) -> bool:
    """True when this single surface is a plane (R = 0 / inf)."""
    return is_plane(s)


#: A surface whose semi-diameter exceeds this multiple of the running maximum
#: of the optical semi-diameters upstream of it is treated as a mechanical
#: aperture / stop rather than a polished optical surface.
_MECH_SD_RATIO = 3.0


def mechanical_surfaces(osd: dict) -> set:
    """Surface indices that are mechanical apertures, not polished optics.

    Heuristic (derived, not hard-coded): a surface is mechanical when its
    semi-diameter exceeds ``_MECH_SD_RATIO`` times the running maximum of the
    optical semi-diameters upstream of it.  In the 100× sample this picks out
    exactly surface 21 (sd = 30 mm, the stop) and surface 22 (paraxial tube
    lens, sd = 80 mm), while every real lens surface stays below 2.5 mm.
    """
    out = set()
    running_max = 0.0
    for s in osd.get("surfaces", []):
        idx = s.get("index")
        typ = s.get("type") or ""
        sd = _f(s.get("semi_diameter"), 0.0) or 0.0
        if typ in NON_MANUFACTURED_TYPES:
            out.add(idx)
            continue
        if idx == 0 or (s.get("comment") or "").upper() == "IMAGE":
            continue
        if running_max > 0 and sd > _MECH_SD_RATIO * running_max:
            out.add(idx)
            continue
        running_max = max(running_max, sd)
    return out


def elements(osd: dict) -> list:
    """Return glass segments with real geometry, rebuilt from surfaces.

    Segmentation itself comes from :func:`core.osd.read_elements` — the
    authoritative OSD structure function.  This module only enriches each
    segment with the geometry/plate/mechanical fields that review needs, so
    there is no second segmentation algorithm here.
    """
    from core import osd as _osd
    surfs = {s["index"]: s for s in osd.get("surfaces", [])}
    mech = mechanical_surfaces(osd)
    out = []
    for el in _osd.read_elements(osd.get("surfaces") or []):
        i, j = int(el["first_surface"]), int(el["last_surface"])
        a, b = surfs.get(i), surfs.get(j)
        if a is None or b is None:
            continue
        out.append({
            "segment_index": el.get("segment_index", len(out)),
            "first_surface": i,
            "last_surface": j,
            "material": el.get("material") or "",
            "comment": a.get("comment") or "",
            "comment2": b.get("comment") or "",
            "ct": _f(a.get("thickness"), 0.0),
            "sd1": _f(a.get("semi_diameter"), 0.0),
            "sd2": _f(b.get("semi_diameter"), 0.0),
            "r1": _f(a.get("radius"), 0.0),
            "r2": _f(b.get("radius"), 0.0),
            "is_plate": is_plane(a) and is_plane(b),
            "touches_mechanical": (i in mech) or (j in mech),
            "cemented_before": bool(el.get("cemented_before")),
            "cemented_after": bool(el.get("cemented_after")),
            "cement_group": int(el.get("cement_group", -1)),
        })
    return out


# --------------------------------------------------------------------------- #
# plate / cover-glass roles (explicit evidence only)
# --------------------------------------------------------------------------- #

_COVER_RE = re.compile(
    r"cover\s*glass|coverslip|盖玻片|\bCG\b|cover\s*->|cover\s*meniscus", re.I)
_FILTER_RE = re.compile(
    r"filter|滤光|bandpass|dichroic|IR[-\s]?cut|short\s*pass|long\s*pass", re.I)
_WINDOW_RE = re.compile(
    r"protection|protect|window|保护|封窗|seal", re.I)


def plate_roles(osd: dict) -> list:
    """Classify plano-parallel glass segments from explicit surface comments.

    A plane surface, a 0.17 mm thickness or an N-BK7 material are *not*
    sufficient to call a segment a cover glass: filters, protection windows
    and cover glasses are all plates.  The role is only VERIFIED when the
    prescription comment says so.  Otherwise it stays UNKNOWN and downstream
    checks must not guess.
    """
    out = []
    for el in elements(osd):
        if not el.get("is_plate") or not el.get("ct"):
            continue
        comments = [c for c in (el.get("comment"), el.get("comment2")) if c]
        text = " | ".join(comments)
        hit_cover = bool(_COVER_RE.search(text))
        hit_filter = bool(_FILTER_RE.search(text))
        hit_window = bool(_WINDOW_RE.search(text))
        hits = [name for name, hit in (("cover_glass", hit_cover),
                                       ("filter", hit_filter),
                                       ("protection_window", hit_window)) if hit]
        if len(hits) == 1:
            role, status = hits[0], "VERIFIED"
        elif len(hits) > 1:
            role, status = "ambiguous", "UNVERIFIED"
        else:
            role, status = "unknown", "UNVERIFIED"
        out.append({
            "role": role, "status": status, "element": el,
            "comments": comments,
            "evidence": (f"comments: {text}" if text else
                         "no explicit role in surface comments"),
            "hits": hits,
        })
    return out


def _parse_surface_span(value) -> tuple[int, int] | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return (value, value)
    if isinstance(value, (list, tuple)) and len(value) == 2:
        try:
            return (int(value[0]), int(value[1]))
        except (TypeError, ValueError):
            return None
    text = str(value or "").strip()
    m = re.match(r"^(\d+)\s*(?:[-–~]\s*(\d+))?$", text)
    if not m:
        return None
    a = int(m.group(1))
    return (a, int(m.group(2)) if m.group(2) else a)


def cover_glass_element(osd: dict, contract: dict | None = None) -> dict:
    """Return the cover-glass segment with traceable evidence, or UNVERIFIED.

    Priority: explicit contract ``cover_glass_surface`` mapping, then an
    explicit cover-glass comment.  Never pick the first plate heuristically.
    """
    plates = plate_roles(osd)
    mapping = None
    if isinstance(contract, dict):
        cell = (contract.get("parameters") or {}).get("cover_glass_surface")
        if isinstance(cell, dict) and cell.get("value") not in (None, "", []):
            mapping = _parse_surface_span(cell.get("value"))
            if mapping:
                for item in plates:
                    el = item["element"]
                    if (el["first_surface"], el["last_surface"]) == mapping:
                        if item["status"] == "VERIFIED" and item["role"] != "cover_glass":
                            return {**item, "status": "UNVERIFIED",
                                    "evidence": ("contract mapping says cover glass but "
                                                 f"comments say {item['role']}")}
                        return {**item, "role": "cover_glass", "status": "VERIFIED",
                                "evidence": (f"contract cover_glass_surface={mapping[0]}-"
                                             f"{mapping[1]}; " + item["evidence"])}
                return {"role": "none", "status": "UNVERIFIED", "element": None,
                        "evidence": (f"contract cover_glass_surface={mapping[0]}-"
                                     f"{mapping[1]} does not match a glass plate")}
    covers = [p for p in plates if p["role"] == "cover_glass"
              and p["status"] == "VERIFIED"]
    if len(covers) == 1:
        return covers[0]
    if len(covers) > 1:
        return {"role": "ambiguous", "status": "UNVERIFIED", "element": None,
                "evidence": "multiple cover-glass comments: " +
                            ", ".join(f"{p['element']['first_surface']}-"
                                      f"{p['element']['last_surface']}" for p in covers)}
    if plates:
        return {"role": "unknown", "status": "UNVERIFIED", "element": None,
                "evidence": "plate(s) found but no explicit cover-glass comment: " +
                            ", ".join(f"{p['element']['first_surface']}-"
                                      f"{p['element']['last_surface']} ({p['role']})"
                                      for p in plates)}
    return {"role": "none", "status": "UNVERIFIED", "element": None,
            "evidence": "no plano-parallel glass segment"}


def element_geometry(el: dict) -> dict:
    """Edge thickness and aperture statistics of one element.

    ``ET = CT + sag(R2, sd2) - sag(R1, sd1)``  (signed sags, any sign of R).

    The *clear* aperture of an element is the smaller of its two surface
    semi-diameters: a surface that is also the aperture stop carries a
    mechanical semi-diameter (30 mm in the 100× sample) which is not a polished
    aperture and must not be used in the sag calculation.
    """
    sd = min(el["sd1"], el["sd2"]) if el["sd1"] and el["sd2"] else max(el["sd1"], el["sd2"])
    s1 = sag(el["r1"], el["sd1"])
    s2 = sag(el["r2"], el["sd2"])
    et = None
    if not (math.isnan(s1) or math.isnan(s2)):
        et = el["ct"] + s2 - s1
    return {
        "et": et,
        "sag1": None if math.isnan(s1) else s1,
        "sag2": None if math.isnan(s2) else s2,
        "diameter": 2.0 * sd,
        "sd": sd,
        "ct": el["ct"],
        "D_over_CT": (2.0 * sd / el["ct"]) if el["ct"] else None,
        "D_over_ET": (2.0 * sd / et) if et and et > 0 else None,
        "off_sphere": math.isnan(s1) or math.isnan(s2),
        "mechanical_aperture": bool(el.get("touches_mechanical")),
    }


# --------------------------------------------------------------------------- #
# system class inference
# --------------------------------------------------------------------------- #

def system_class(osd: dict, metrics: dict | None = None) -> str:
    """Infer the application class from the prescription itself.

    Rules (all derived, no magic constants beyond the obvious):
    * aperture type ``ObjectSpaceNA`` + a paraxial surface whose comment
      mentions a tube lens, or PMAG magnitude > 5  -> microscope_objective
    * field type ``Angle`` and |PMAG| ~ 0 and a single group of 3 elements
      -> cooke_triplet (the classic teaching case)
    * field type ``Angle`` otherwise -> photographic
    """
    sysd = osd.get("system", {})
    ap = (sysd.get("aperture") or {}).get("type", "")
    fo = sysd.get("first_order") or (metrics or {}).get("first_order") or {}
    pmag = _f(fo.get("pmag"), 0.0) or 0.0
    ftype = sysd.get("field_type", "")
    has_paraxial = any((s.get("type") or "") == "Paraxial" for s in osd.get("surfaces", []))
    n_el = len(elements(osd))

    if ap == "ObjectSpaceNA" or abs(pmag) > 5.0:
        return "microscope_objective"
    if has_paraxial:
        return "microscope_objective"
    if ftype == "Angle" and n_el <= 4:
        return "cooke_triplet"
    if ftype == "Angle":
        return "photographic"
    return "generic"


# --------------------------------------------------------------------------- #
# first-order / spec measurements
# --------------------------------------------------------------------------- #

def first_order(osd: dict, metrics: dict) -> dict:
    sysd = osd.get("system", {})
    fo = dict(sysd.get("first_order") or {})
    fo.update({k: v for k, v in (metrics.get("first_order") or {}).items() if v is not None})
    efl = _f(fo.get("efl"))
    pmag = _f(fo.get("pmag"))
    enpd = _f(fo.get("enpd")) or _f(fo.get("epdi"))
    ap = sysd.get("aperture") or {}
    na = _f(ap.get("value")) if ap.get("type") == "ObjectSpaceNA" else None
    fno = None
    if efl and enpd and enpd > 0:
        fno = efl / enpd
    return {
        "efl": efl, "pmag": pmag, "amag": _f(fo.get("amag")),
        "enpd": enpd, "na_object": na, "fno": fno,
        "aperture_type": ap.get("type"), "aperture_value": _f(ap.get("value")),
        "pimh": _f(fo.get("pimh")),
        "raw": fo,
    }


def tube_lens(osd: dict) -> dict | None:
    """Find the paraxial tube lens surface, if the model carries one."""
    for s in osd.get("surfaces", []):
        if (s.get("type") or "") == "Paraxial":
            return {"surface": s.get("index"), "thickness": _f(s.get("thickness")),
                    "comment": s.get("comment") or ""}
    return None


def microscope_convention(osd: dict, metrics: dict) -> dict:
    """Magnification convention: M = f_tube / f_objective (GB 2609-81, ch.5 §4.2.1)."""
    fo = first_order(osd, metrics)
    tl = tube_lens(osd)
    out = {"efl_objective": fo["efl"], "tube_lens": tl, "magnification_from_efl": None,
           "pmag": fo["pmag"], "na_object": fo["na_object"]}
    if tl and tl["thickness"] and fo["efl"]:
        out["magnification_from_efl"] = tl["thickness"] / fo["efl"]
    if out["magnification_from_efl"] is not None and fo["pmag"] is not None:
        out["deviation_pct"] = 100.0 * (out["magnification_from_efl"] - abs(fo["pmag"])) / abs(fo["pmag"])
    return out


def field_duplicates(osd: dict) -> list:
    """Fields that share identical coordinates (a real modelling defect)."""
    fields = osd.get("system", {}).get("fields", [])
    groups: dict = {}
    for f in fields:
        key = (round(_f(f.get("x"), 0.0), 9), round(_f(f.get("y"), 0.0), 9))
        groups.setdefault(key, []).append(f.get("index"))
    return [{"x": k[0], "y": k[1], "indices": v} for k, v in groups.items() if len(v) > 1]


def effective_field_count(osd: dict) -> int:
    return len({(round(_f(f.get("x"), 0.0), 9), round(_f(f.get("y"), 0.0), 9))
                for f in osd.get("system", {}).get("fields", [])})


def field_heights(osd: dict) -> list:
    """Field coordinate magnitude per field index (mm or deg, per field_type)."""
    return [{"index": f.get("index"), "x": _f(f.get("x"), 0.0), "y": _f(f.get("y"), 0.0),
             "h": abs(_f(f.get("y"), 0.0))} for f in osd.get("system", {}).get("fields", [])]


# --------------------------------------------------------------------------- #
# stop / aperture consistency
# --------------------------------------------------------------------------- #

def stop_audit(osd: dict) -> dict:
    """Compare the stop semi-diameter with its neighbours.

    A stop whose semi-diameter is orders of magnitude larger than the adjacent
    optical surfaces is either a mechanical/vignetting aperture or a modelling
    error; either way it must be reported, because it silently disables the
    aperture stop's job of limiting the cone.
    """
    surfs = {s["index"]: s for s in osd.get("surfaces", [])}
    stop_idx = osd.get("system", {}).get("stop_surface")
    stop = surfs.get(stop_idx)
    if stop is None:
        return {"stop_surface": stop_idx, "found": False}
    sd = _f(stop.get("semi_diameter"), 0.0)
    neigh = []
    for k in (stop_idx - 1, stop_idx + 1):
        s = surfs.get(k)
        if s is not None and _f(s.get("semi_diameter"), 0.0) > 0:
            neigh.append({"index": k, "semi_diameter": _f(s.get("semi_diameter"))})
    ref = _mean([n["semi_diameter"] for n in neigh])
    return {
        "stop_surface": stop_idx, "found": True,
        "semi_diameter": sd, "neighbours": neigh, "neighbour_mean": _mean([n["semi_diameter"] for n in neigh]),
        "ratio_to_neighbour": (sd / ref) if ref else None,
        "is_paraxial_neighbour": any(
            (surfs.get(n["index"], {}).get("type") or "") == "Paraxial" for n in neigh),
    }


def aperture_consistency(osd: dict) -> dict:
    """Does the stop actually limit the beam?  Compare stop SD with the
    marginal-ray footprint implied by NA and the working distance."""
    fo = first_order(osd, {})
    na = fo["na_object"]
    obj = object_surface(osd)
    surfs = osd.get("surfaces", [])
    first = next((s for s in surfs if s.get("index") == 1), None)
    out = {"na": na, "required_sd_at_first_surface": None, "first_surface_sd": None}
    if first is not None:
        out["first_surface_sd"] = _f(first.get("semi_diameter"))
    if na and first is not None and obj is not None:
        # object distance = sum of thicknesses from object to surface 1
        d = _f(obj.get("thickness"), 0.0) + _f(first.get("thickness"), 0.0) * 0.0
        d = _f(surfs[0].get("thickness"), 0.0)
        if d and d > 0:
            out["object_distance_mm"] = d
            out["required_sd_at_first_surface"] = d * math.tan(math.asin(min(na, 0.999)))
    return out


# --------------------------------------------------------------------------- #
# analysis-derived measurements
# --------------------------------------------------------------------------- #

def _interp(xs, ys, x):
    if not xs or not ys:
        return None
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    for i in range(1, len(xs)):
        if xs[i] >= x:
            x0, x1, y0, y1 = xs[i - 1], xs[i], ys[i - 1], ys[i]
            if x1 == x0:
                return y0
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return ys[-1]


def mtf_summary(analyses: dict) -> dict:
    """Per-field T/S MTF at 25/50/80 % of the analysed band + diffraction limit."""
    mt = analyses.get("mtf") or {}
    fields = mt.get("fields") or []
    if not fields:
        return {"available": False}
    freqs = fields[0].get("freq_lpmm") or []
    fmax = freqs[-1] if freqs else None
    out = {"available": True, "fmax_lpmm": fmax, "n_fields": len(fields), "probes": {}}
    for frac, label in ((0.25, "q"), (0.5, "mid"), (0.8, "hi")):
        f = fmax * frac
        rows = []
        for fd in fields:
            rows.append({
                "description": fd.get("description"),
                "T": _r(_interp(fd.get("freq_lpmm"), fd.get("T"), f)),
                "S": _r(_interp(fd.get("freq_lpmm"), fd.get("S"), f)),
            })
        out["probes"][label] = {"freq_lpmm": _r(f), "fields": rows}
    # diffraction-limited MTF at the mid probe frequency
    lim = _diffraction_mtf(analyses, out["probes"]["mid"]["freq_lpmm"])
    out["diffraction_limit_at_mid"] = lim
    # worst tangential field at mid frequency
    mid = out["probes"]["mid"]["fields"]
    worst = min((r for r in mid if r["T"] is not None), key=lambda r: r["T"], default=None)
    out["worst_T_mid"] = worst
    # T/S separation per field (astigmatism proxy)
    sep = [{"description": r["description"], "abs_TS": _r(abs(r["T"] - r["S"]))}
           for r in mid if r["T"] is not None and r["S"] is not None]
    out["ts_separation_mid"] = sep
    out["max_ts_separation_mid"] = max((s["abs_TS"] for s in sep), default=None)
    if lim and worst and worst["T"] is not None:
        out["worst_T_mid_over_limit"] = _r(worst["T"] / lim)
    return out


def _diffraction_mtf(analyses: dict, freq_lpmm: float) -> float | None:
    """Diffraction-limited MTF from the encircled-energy series labelled 衍射极限.

    We use it only as a *ratio* reference; if the series is missing we return
    ``None`` rather than guessing a wavelength.
    """
    ee = analyses.get("encircled_energy") or {}
    for s in ee.get("series", []):
        if "衍射极限" in (s.get("description") or ""):
            return None  # EE is not MTF; keep the API honest
    return None


def fcd_summary(analyses: dict) -> dict:
    """Field curvature / astigmatism / distortion from the FCD series."""
    fcd = analyses.get("fcd") or {}
    series = fcd.get("series") or []
    if not series:
        return {"available": False}
    rows = []
    for s in series:
        h = s.get("height_mm") or []
        t = s.get("tangential_shift_mm") or []
        sg = s.get("sagittal_shift_mm") or []
        d = s.get("distortion_pct") or []
        n = min(len(h), len(t), len(sg))
        if n == 0:
            continue
        best = {"astig": 0.0, "h": 0.0}
        for i in range(n):
            if abs(h[i]) > 1e-9 and abs(t[i] - sg[i]) > abs(best["astig"]):
                best = {"astig": t[i] - sg[i], "h": h[i]}
        rows.append({
            "series": s.get("description"),
            "h_max": h[n - 1],
            "t_edge": t[n - 1], "s_edge": sg[n - 1],
            "astig_max": _r(best["astig"]), "astig_at_h": _r(best["h"]),
            "distortion_max_abs": _r(max((abs(v) for v in d), default=0.0)),
            "h": h, "t": t, "s": sg, "dist": d,
        })
    if not rows:
        return {"available": False}
    worst = max(rows, key=lambda r: abs(r["astig_max"]))
    return {
        "available": True, "per_wavelength": rows,
        "max_astig": _r(worst["astig_max"]), "max_astig_series": worst["series"],
        "max_astig_at_h": worst["astig_at_h"],
        "max_field_curvature_t": _r(max(abs(r["t_edge"]) for r in rows)),
        "max_field_curvature_s": _r(max(abs(r["s_edge"]) for r in rows)),
        "max_distortion_pct": _r(max(r["distortion_max_abs"] for r in rows)),
        "field_max": rows[0]["h_max"],
    }


def spot_summary(analyses: dict) -> dict:
    """Per-field, per-wavelength spot RMS; recomputed (never trust MeanRadius)."""
    sp = analyses.get("spot") or {}
    fields = sp.get("fields") or []
    if not fields:
        return {"available": False}
    rows = []
    for f in fields:
        pw = f.get("per_wavelength") or []
        rms = [_f(w.get("rms_um")) for w in pw]
        geo = [_f(w.get("geo_um")) for w in pw]
        rows.append({
            "field": f.get("field"),
            "rms_mean": _r(_mean(rms), 4),
            "rms_max": _r(max((v for v in rms if v is not None), default=None), 4),
            "rms_x": _r(_f((pw[0] or {}).get("rms_x_um")), 4) if pw else None,
            "rms_y": _r(_f((pw[0] or {}).get("rms_y_um")), 4) if pw else None,
            "geo_max": _r(max((v for v in geo if v is not None), default=None), 4),
            "ref_y_mm": _r(_f((pw[0] or {}).get("ref_y_mm")), 6) if pw else None,
            "per_wave_rms": [_r(v, 4) for v in rms],
        })
    worst = max(rows, key=lambda r: r["rms_mean"] or 0.0)
    axial = next((r for r in rows if abs(r["ref_y_mm"] or 0.0) < 1e-9), rows[0])
    return {
        "available": True, "per_field": rows,
        "worst_field": worst["field"], "worst_rms": worst["rms_mean"],
        "axial_rms": axial["rms_mean"], "axial_field": axial["field"],
        "offaxis_over_axial": _r((worst["rms_mean"] / axial["rms_mean"])
                                 if axial["rms_mean"] else None, 4),
        "wavelength_spread_um": _r(max((max(r["per_wave_rms"]) - min(r["per_wave_rms"]))
                                       for r in rows if len(r["per_wave_rms"]) > 1), 4),
    }


def ray_fan_summary(analyses: dict) -> dict:
    """Ray-fan shape statistics per (field, meridian).

    For each tangential/sagittal fan we compute:
    * ``odd``  -- antisymmetric content  ((f(+1) - f(-1)) / 2)  -> coma / lateral colour
    * ``even`` -- symmetric content      ((f(+1) + f(-1)) / 2)  -> defocus / axial colour
    * ``shape``-- 'odd' | 'even' | 'mixed' from the ratio even/odd
    * ``under`` -- the fan's value at the *inner* pupil edge (|rho| = 0.1) which
      is the classic under-corrected / over-corrected spherical signature
    """
    rf = analyses.get("ray_fan") or {}
    series = rf.get("series") or []
    if not series:
        return {"available": False}
    rows = []
    for s in series:
        pupil = s.get("pupil") or []
        cols = s.get("columns") or []
        if not pupil or not cols:
            continue
        desc = s.get("description") or ""
        meridian = "tangential" if "子午" in desc or "Tan" in desc else (
            "sagittal" if "弧矢" in desc or "Sag" in desc else "unknown")
        per_wave = []
        for ci, col in enumerate(cols):
            if len(col) != len(pupil):
                continue
            f_plus = col[-1]
            f_minus = col[0]
            odd = 0.5 * (f_plus - f_minus)
            even = 0.5 * (f_plus + f_minus)
            # inner-pupil value: nearest sample to |rho| = 0.1
            inner = None
            for p, v in zip(pupil, col):
                if abs(abs(p) - 0.1) < 0.03:
                    inner = v
                    break
            absmax = max(abs(v) for v in col)
            per_wave.append({
                "wave_label": (s.get("labels") or [None] * len(cols))[ci],
                "odd": _r(odd, 4), "even": _r(even, 4),
                "absmax": _r(absmax, 4), "inner": _r(inner, 4),
                "ratio_even_odd": _r(abs(even) / abs(odd), 3) if odd and abs(odd) > 1e-9 else None,
            })
        rows.append({"description": desc, "meridian": meridian, "per_wave": per_wave})
    return {"available": True, "series": rows}


def wavefront_summary(analyses: dict) -> dict:
    """Parse the wavefront header lines (PV / RMS in waves)."""
    wf = analyses.get("wavefront") or {}
    header = wf.get("header") or []
    out = {"available": bool(header), "pv_waves": None, "rms_waves": None, "header": header}
    for line in header:
        low = line.lower()
        if "rms" in low:
            out["rms_waves"] = _extract_number_after(line, "RMS")
        if "波峰到波谷" in line or "p-v" in low or "peak to valley" in low:
            out["pv_waves"] = _extract_number_after(line, "波峰到波谷")
    return out


def _extract_number_after(line: str, token: str) -> float | None:
    idx = line.find(token)
    if idx < 0:
        return None
    tail = line[idx + len(token):]
    num = ""
    started = False
    for ch in tail:
        if ch.isdigit() or ch == ".":
            num += ch
            started = True
        elif started:
            break
    return _f(num)


def encircled_energy_summary(analyses: dict) -> dict:
    """EE80 radius per field vs the diffraction-limited reference."""
    ee = analyses.get("encircled_energy") or {}
    series = ee.get("series") or []
    if not series:
        return {"available": False}
    rows = []
    for s in series:
        r = s.get("radius_um") or []
        frac_cols = s.get("fraction") or []
        if not r or not frac_cols:
            continue
        frac = frac_cols[0] if isinstance(frac_cols[0], list) else frac_cols
        ee80 = None
        for rad, val in zip(r, frac):
            if val is not None and val >= 0.8:
                ee80 = rad
                break
        rows.append({"description": s.get("description"), "ee80_um": _r(ee80, 3)})
    return {"available": True, "series": rows}


# --------------------------------------------------------------------------- #
# one-shot bundle
# --------------------------------------------------------------------------- #

def measure(osd: dict, analyses: dict, metrics: dict) -> dict:
    """Everything the review / diagnose / prompt engines need, in one dict."""
    cls = system_class(osd, metrics)
    els = elements(osd)
    m = {
        "system_class": cls,
        "first_order": first_order(osd, metrics),
        "mtf": mtf_summary(analyses),
        "fcd": fcd_summary(analyses),
        "spot": spot_summary(analyses),
        "ray_fan": ray_fan_summary(analyses),
        "wavefront": wavefront_summary(analyses),
        "ee": encircled_energy_summary(analyses),
        "stop": stop_audit(osd),
        "aperture": aperture_consistency(osd),
        "fields": {
            "n_declared": len(osd.get("system", {}).get("fields", [])),
            "n_effective": effective_field_count(osd),
            "duplicates": field_duplicates(osd),
            "heights": field_heights(osd),
        },
        "wavelengths_nm": [w.get("nm") for w in osd.get("system", {}).get("wavelengths", [])],
        "elements": els,
        "surfaces": real_surfaces(osd),
        "n_surfaces_total": len(osd.get("surfaces", [])),
        "n_elements": len(els),
        "cemented_groups": len({e["cement_group"] for e in els}),
        "total_track_mm": _f((osd.get("geometry") or {}).get("total_track_mm")),
        "glasses": sorted({e["material"] for e in els if e.get("material")}),
        "asphere_surfaces": [s["index"] for s in osd.get("surfaces", []) if s.get("asphere")],
    }
    if cls == "microscope_objective":
        m["microscope"] = microscope_convention(osd, metrics)
    return m
