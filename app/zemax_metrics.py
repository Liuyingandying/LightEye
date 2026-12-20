# -*- coding: utf-8 -*-
"""W1：Zemax Bundle -> 统一指标归一化。"""
from __future__ import annotations

import json
import math
from pathlib import Path


def _sag(radius, sd):
    if radius in (None, 0, float("inf")):
        return 0.0
    if abs(radius) < sd:
        return None
    return radius - math.copysign((radius * radius - sd * sd) ** 0.5, radius)


def edge_min_mm(osd: dict) -> float | None:
    surfaces = {s["index"]: s for s in osd.get("surfaces") or []}
    vals = []
    for el in osd.get("elements") or []:
        s1 = surfaces.get(el["first_surface"], {})
        s2 = surfaces.get(el["last_surface"], {})
        sd = max(float(el.get("semi_diameter") or 0),
                 float(s1.get("semi_diameter") or 0),
                 float(s2.get("semi_diameter") or 0))
        g1, g2 = _sag(s1.get("radius"), sd), _sag(s2.get("radius"), sd)
        if g1 is None or g2 is None:
            continue
        vals.append(float(el.get("thickness") or 0) + g2 - g1)
    return min(vals) if vals else None


def working_distance_mm(osd: dict) -> float | None:
    """Object plane -> first curved lens surface vertex (standard WD).

    Cover glass and the air gap between it and the first objective surface are
    part of the working distance.  Infinite-objective seeds return None.
    """
    surfaces = sorted(osd.get("surfaces") or [], key=lambda s: s.get("index", 0))
    if not surfaces:
        return None
    first = None
    for s in surfaces[1:]:
        r = s.get("radius")
        if isinstance(r, (int, float)) and math.isfinite(r) and abs(r) > 1e-9:
            first = int(s.get("index"))
            break
    if first is None:
        return None
    total = 0.0
    for s in surfaces:
        if int(s.get("index", 0)) >= first:
            break
        t = s.get("thickness")
        if not isinstance(t, (int, float)) or not math.isfinite(t) or abs(t) > 1e6:
            return None
        total += float(t)
    return round(total, 6) if total > 0 else None


def tube_lens_focal_mm(osd: dict) -> float | None:
    """Focal length of a paraxial tube-lens surface, if present."""
    for s in osd.get("surfaces") or []:
        if str(s.get("type") or "").strip().lower() != "paraxial":
            continue
        p = s.get("paraxial") or {}
        f = p.get("focal_length")
        if isinstance(f, (int, float)) and math.isfinite(f) and abs(f) > 1e-9:
            return round(abs(float(f)), 6)
        import re as _re
        m = _re.search(r"f\s*=\s*(\d+(?:\.\d+)?)", str(s.get("comment") or ""))
        if m:
            return round(float(m.group(1)), 6)
    return None


def glass_count(osd: dict) -> int | None:
    """Count material-bearing glass segments (incl. cover glass)."""
    rows = [s for s in (osd.get("surfaces") or [])
            if s.get("material") and str(s.get("material")).upper() not in ("", "MIRROR")]
    return len(rows) if rows else None


def _interp(xs, ys, x):
    if not xs or not ys:
        return None
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    for i in range(1, len(xs)):
        if xs[i] >= x:
            d = xs[i] - xs[i - 1]
            if d == 0:
                return ys[i - 1]
            t = (x - xs[i - 1]) / d
            return ys[i - 1] + t * (ys[i] - ys[i - 1])
    return ys[-1]


def _mtf_at(analyses: dict, freq: float | None) -> tuple[float | None, float | None]:
    """Worst T and S MTF at ``freq`` lp/mm (None if no frequency/data)."""
    if freq is None:
        return None, None
    tvals, svals = [], []
    for f in (analyses.get("mtf") or {}).get("fields") or []:
        xs = f.get("freq_lpmm") or []
        t = _interp(xs, f.get("T") or [], float(freq))
        s = _interp(xs, f.get("S") or [], float(freq))
        if t is not None:
            tvals.append(t)
        if s is not None:
            svals.append(s)
    return (min(tvals) if tvals else None,
            min(svals) if svals else None)


def zemax_from_bundle(bundle: str | Path, mtf_freq_lp_mm: float | None = None,
                      contract: dict | None = None) -> dict:
    bundle = Path(bundle)
    m = json.loads((bundle / "metrics.json").read_text(encoding="utf-8"))
    a = json.loads((bundle / "analyses.json").read_text(encoding="utf-8"))
    fo = m.get("first_order") or {}
    worst = None
    for f in (a.get("mtf") or {}).get("fields") or []:
        pairs = [(fq, t) for fq, t in zip(f.get("freq_lpmm") or [],
                                         f.get("T") or []) if fq >= 50]
        if not pairs:
            continue
        fq, t = min(pairs, key=lambda x: x[0])
        if worst is None or t < worst[1]:
            worst = (fq, t)
    astig = m.get("astigmatism") or []
    dist = [x.get("max_distortion_pct") for x in astig
            if x.get("max_distortion_pct") is not None]
    osd_path = bundle / "osd.json"
    edge = None
    osd = {}
    cover = {"role": "none", "status": "UNVERIFIED", "element": None,
             "evidence": "OSD missing"}
    if osd_path.exists():
        osd = json.loads(osd_path.read_text(encoding="utf-8"))
        edge = edge_min_mm(osd)
        try:
            from . import config
            if config.ensure_copilot_path() is not None:
                from knowledge import measure as M
                cover = M.cover_glass_element(osd, contract)
        except Exception as exc:  # knowledge layer unavailable -> UNVERIFIED
            cover = {"role": "unknown", "status": "UNVERIFIED", "element": None,
                     "evidence": f"role detector unavailable: {exc}"}
    t_at, s_at = _mtf_at(a, mtf_freq_lp_mm)
    wd = working_distance_mm(osd) if osd else None
    tube_f = tube_lens_focal_mm(osd) if osd else None
    n_elements = m.get("n_elements")
    if osd:
        gc = glass_count(osd)
        if gc:
            try:
                n_elements = max(int(n_elements or 0), int(gc))
            except (TypeError, ValueError):
                n_elements = gc
    fields = m.get("field_heights") or [f.get("y") for f in
                                        (osd.get("system") or {}).get("fields", [])]
    field_max = max((abs(float(x)) for x in fields if x is not None), default=None)
    max_sd = m.get("max_semi_diameter_mm")
    ap = m.get("aperture") or {}
    ap_type = str(ap.get("type") or "")
    na = ap.get("value") if "na" in ap_type.lower() else None
    return {
        "source_sha256": m.get("sha256"),
        "efl_mm": fo.get("efl"), "working_fno": fo.get("working_fno"),
        "na": na, "aperture_type": ap_type,
        "magnification": fo.get("pmag"),
        "enpd": fo.get("enpd") or fo.get("epdi"),
        "rms_worst_um": m.get("spot_worst_rms_um"),
        "mtf50_T_worst": worst[1] if worst else None,
        "mtf_at_req_T_worst": t_at,
        "mtf_at_req_S_worst": s_at,
        "mtf_at_req_freq_lpmm": mtf_freq_lp_mm,
        "distortion_pct": max(dist) if dist else None,
        "working_distance_mm": wd,
        "working_distance_definition": "object plane -> first curved lens surface vertex",
        "tube_lens_focal_mm": tube_f,
        "n_surfaces": m.get("n_surfaces"), "n_elements": n_elements,
        "glasses": m.get("glasses"), "edge_min_mm": edge,
        "total_track_mm": m.get("total_track_mm"),
        "max_semi_diameter_mm": max_sd,
        "max_diameter_mm": (2.0 * max_sd) if isinstance(max_sd, (int, float)) else None,
        "wavelengths_nm": m.get("wavelengths_nm") or [],
        "field_type": (osd.get("system") or {}).get("field_type", ""),
        "field_max_abs": field_max,
        "cover_glass_mm": ((cover.get("element") or {}).get("ct")
                           if cover.get("status") == "VERIFIED"
                           and cover.get("role") == "cover_glass" else None),
        "cover_glass_role": cover.get("role"),
        "cover_glass_status": cover.get("status"),
        "cover_glass_evidence": cover.get("evidence"),
        "zemax_version": m.get("zemax_version") or "",
        "bundle": str(bundle),
    }
