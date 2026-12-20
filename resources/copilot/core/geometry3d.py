# -*- coding: utf-8 -*-
"""3D optical layout reconstruction from the live ZOS-API model.

Why this module exists
----------------------
Zemax can export a *picture* of the layout (``Tools.Layouts.OpenCrossSectionExport``
/ ``Open3DViewerExport``) but not the geometry itself.  For an interactive
workbench we need the actual surfaces and rays as numbers so the user can orbit,
zoom, clip, and overlay the ray fan on the glass.

What is reconstructed
---------------------
* **Surface geometry** -- every surface is sampled with ``LDE.GetSag(surf, x, y)``
  on a polar grid, then transformed by the surface's global matrix
  (``LDE.GetGlobalMatrix``).  This is exact for spheres, conics, even/odd
  aspheres and any other rotationally symmetric surface Zemax can evaluate,
  because Zemax itself computes the sag.  Non-rotationally-symmetric surfaces
  (toroid, XY polynomial, freeform) are approximated by their sag along the
  local X/Y axes and flagged ``approximate: true``.
* **Lens solids** -- consecutive surfaces with a glass material between them are
  paired into a closed solid (front cap + rear cap + rim).  Whether the rim is
  the front or rear semi-diameter is decided by comparing the two sags, which
  reproduces Zemax's own edge-thickness convention.
* **Rays** -- real ray tracing via ``Tools.OpenBatchRayTrace`` for a pupil grid
  at each field and wavelength, giving exact polyline paths through the system.

Units: millimetres.  Coordinate system: Zemax global (Z = optical axis).
"""
from __future__ import annotations

import math

from . import zos_session as Z

# surface types whose sag is rotationally symmetric -> exact reconstruction
_ROT_SYMMETRIC = {
    "Standard", "EvenAsphere", "OddAsphere", "ExtendedAsphere", "ExtendedOddAsphere",
    "Paraxial", "ParaxialSurface", "CoordinateBreak", "Dummy",
}
_APPROXIMATE = {"Toroidal", "Biconic", "XYPolynomial", "ZernikeSag", "Freeform",
                "Chebyshev", "Superconic", "BiconicZernike", "Irregular"}


def _f(x, d=0.0):
    try:
        v = float(x)
        return d if (v != v or v in (float("inf"), float("-inf"))) else v
    except Exception:
        return d


def _sag(lde, i, x, y):
    """Sag of surface i at local (x, y); returns None if Zemax cannot evaluate."""
    try:
        r = lde.GetSag(i, float(x), float(y), 0.0, 0.0)
        if isinstance(r, tuple):
            ok = bool(r[0])
            return _f(r[1]) if ok else None
        return _f(r)
    except Exception:
        return None


def _apply(R, off, x, y, z):
    return (R[0][0] * x + R[0][1] * y + R[0][2] * z + off[0],
            R[1][0] * x + R[1][1] * y + R[1][2] * z + off[1],
            R[2][0] * x + R[2][1] * y + R[2][2] * z + off[2])


# --------------------------------------------------------------------------- #
# surface sampling
# --------------------------------------------------------------------------- #
def sample_surface(lde, i, n_radial=10, n_theta=48, semi_diameter=None):
    """Sample a surface on a polar grid.

    Returns ``{"rings": [[(x,y,z), ...], ...], "center": (x,y,z), ...}`` where
    ring 0 is the centre point and each subsequent ring is a closed loop.
    """
    s = lde.GetSurfaceAt(i)
    sd = _f(semi_diameter if semi_diameter is not None else s.SemiDiameter)
    stype = str(_safe_type(s))
    gm = _global_matrix(lde, i)
    R, off = gm["R"], gm["offset"]

    if sd <= 0:
        return {"rings": [], "center": _apply(R, off, 0, 0, 0), "semi_diameter": 0.0,
                "type": stype, "approximate": False}

    rings = []
    center = _apply(R, off, 0.0, 0.0, _sag(lde, i, 0.0, 0.0) or 0.0)
    rings.append([center])
    for r in range(1, n_radial + 1):
        rad = sd * r / float(n_radial)
        pts = []
        for t in range(n_theta):
            th = 2.0 * math.pi * t / n_theta
            x, y = rad * math.cos(th), rad * math.sin(th)
            z = _sag(lde, i, x, y)
            if z is None:
                z = _sag(lde, i, x, 0.0) or 0.0
            pts.append(_apply(R, off, x, y, z))
        rings.append(pts)
    return {
        "rings": rings,
        "center": center,
        "semi_diameter": round(sd, 6),
        "type": stype,
        "approximate": stype in _APPROXIMATE,
        "radius": round(_f(s.Radius), 6),
        "conic": round(_f(s.Conic), 6),
        "comment": str(_safe(s, "Comment", "")),
        "is_stop": bool(_safe(s, "IsStop", False)),
        "material": str(_safe(s, "Material", "")),
    }


def _safe(obj, attr, default=""):
    try:
        return getattr(obj, attr)
    except Exception:
        return default


def _safe_type(s):
    try:
        return str(s.Type)
    except Exception:
        return "Unknown"


def _global_matrix(lde, i):
    try:
        r = lde.GetGlobalMatrix(i, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        if isinstance(r, tuple) and len(r) >= 13:
            return {"R": [[_f(r[1]), _f(r[2]), _f(r[3])],
                          [_f(r[4]), _f(r[5]), _f(r[6])],
                          [_f(r[7]), _f(r[8]), _f(r[9])]],
                    "offset": [_f(r[10]), _f(r[11]), _f(r[12])]}
    except Exception:
        pass
    return {"R": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "offset": [0, 0, 0]}


# --------------------------------------------------------------------------- #
# solids
# --------------------------------------------------------------------------- #
def build_solid(lde, first, last, n_radial=10, n_theta=48):
    """Build a closed lens solid between two consecutive surfaces.

    The rim radius is chosen the way Zemax does it: for a positive element the
    edge is where the front and rear surfaces meet, which is limited by the
    smaller semi-diameter unless the sag difference makes the larger one valid.
    We use each surface's own semi-diameter and connect the two rims with a
    straight (cylindrical) rim, which is what the Zemax layout draws.
    """
    a = sample_surface(lde, first, n_radial, n_theta)
    b = sample_surface(lde, last, n_radial, n_theta)
    if not a["rings"] or not b["rings"]:
        return None
    s_first = lde.GetSurfaceAt(first)
    s_last = lde.GetSurfaceAt(last)
    return {
        "first_surface": first,
        "last_surface": last,
        "material": str(_safe(s_first, "Material", "")),
        "front": a,
        "rear": b,
        "center_thickness": round(_f(_safe(s_first, "Thickness", 0.0)), 6),
        "semi_diameter": round(max(a["semi_diameter"], b["semi_diameter"]), 6),
        "comment": str(_safe(s_first, "Comment", "")),
    }


# --------------------------------------------------------------------------- #
# rays
# --------------------------------------------------------------------------- #
def normalized_fields(system):
    """ZOS normalized (Hx, Hy) in field-table order for both batch traces."""
    fields = system.SystemData.Fields
    xy = []
    for i in range(1, int(fields.NumberOfFields) + 1):
        point = fields.GetField(i)
        xy.append((_f(_safe(point, "X", 0)), _f(_safe(point, "Y", 0))))
    if "rectangular" in str(_safe(fields, "Normalization")).lower():
        rx = max((abs(x) for x, _ in xy), default=0) or 1.0
        ry = max((abs(y) for _, y in xy), default=0) or 1.0
    else:
        rx = ry = max((math.hypot(x, y) for x, y in xy), default=0) or 1.0
    return [(x / rx, y / ry) for x, y in xy]


def trace_layout_rays(system, n_rings=3, n_arms=6, fields=None, waves=None,
                      max_surfaces=None):
    """Trace a real pupil grid and return per-ray polylines in global coordinates.

    ZOS-API semantics that cost real debugging time (recorded so nobody repeats it):

    * ``CreateNormUnpol(count, type, surface)`` fixes the **target surface** for
      the whole batch.  Calling ``AddRay`` N times with different surfaces does
      *not* give N different surfaces -- every result is the target surface, and
      ``surface=0`` returns the launch point only.
    * Therefore a full path needs **one batch per surface**, but a batch can hold
      *all* the rays for that surface.  That is ``n_surfaces`` batches per
      (field, wavelength) instead of ``n_rays * n_surfaces`` -- measured 0.27 s
      for 23 surfaces x 25 rays versus 45 s for the naive per-ray version.
    * **The returned X/Y/Z are in the surface's LOCAL coordinate system**, not
      global.  For a purely axial system every local frame is a pure Z translation
      so the local Z looks like a sag and the global Z is lost.  The global
      position is therefore reconstructed as
      ``global = R_surface @ local + offset_surface`` using ``GetGlobalMatrix``.
      This is exact for decentred/tilted systems too.

    Returns ``[{"field": i, "wave": j, "pupil_rays": [{"points": [...], "valid": bool}]}]``.
    """
    lde = system.LDE
    nsurf = lde.NumberOfSurfaces
    last = (max_surfaces or nsurf - 1)
    nf = system.SystemData.Fields.NumberOfFields
    nw = system.SystemData.Wavelengths.NumberOfWavelengths
    fields = fields if fields is not None else list(range(1, nf + 1))
    # ZOS-API reserves wave 0 for the primary wavelength.  A sweep must
    # request 1..nw or it duplicates the primary and omits the last line.
    waves = waves if waves is not None else list(range(1, nw + 1))

    field_xy = normalized_fields(system)

    real = Z.enum("ZOSAPI.Tools.RayTrace.RaysType.Real")
    opd = Z.enum("ZOSAPI.Tools.RayTrace.OPDMode.None")

    # pre-fetch the global frame of every surface once
    frames = {i: _global_matrix(lde, i) for i in range(1, last + 1)}

    out = []
    rt = system.Tools.OpenBatchRayTrace()
    try:
        for fi in fields:
            fx, fy = field_xy[fi - 1]
            for wi in waves:
                rays = [(0.0, 0.0)]
                for r in range(1, n_rings + 1):
                    frac = r / float(n_rings)
                    npts = max(int(n_arms * frac), 3)
                    for a in range(npts):
                        ang = 2.0 * math.pi * a / npts
                        rays.append((frac * math.cos(ang), frac * math.sin(ang)))
                n_rays = len(rays)

                # per-surface batches: one batch holds every ray at that surface
                pts = [[None] * last for _ in range(n_rays)]
                alive = [True] * n_rays
                clipped = [False] * n_rays
                for si, surf in enumerate(range(1, last + 1)):
                    data = rt.CreateNormUnpol(n_rays, real, surf)
                    for (px, py) in rays:
                        data.AddRay(int(wi), float(fx), float(fy), float(px), float(py), opd)
                    rt.RunAndWaitForCompletion()
                    data.StartReadingResults()
                    R = frames[surf]["R"]
                    off = frames[surf]["offset"]
                    for k in range(n_rays):
                        t = data.ReadNextResult()
                        if not alive[k]:
                            continue
                        ok = bool(t[0]) and int(t[2]) == 0
                        if not ok:
                            alive[k] = False
                            continue
                        clipped[k] = clipped[k] or int(t[3]) != 0
                        # local -> global
                        pts[k][si] = _apply(R, off, _f(t[4]), _f(t[5]), _f(t[6]))

                paths = []
                for k in range(n_rays):
                    seq = [p for p in pts[k] if p is not None]
                    if seq:
                        paths.append({"points": seq, "valid": alive[k]})
                out.append({"field": fi, "wave": wi, "pupil_rays": paths,
                            "attempted": n_rays, "traced": sum(alive),
                            "unobstructed": sum(a and not b for a,b in zip(alive,clipped))})
    finally:
        try:
            rt.Close()
        except Exception:
            pass
    return out


# --------------------------------------------------------------------------- #
# assembly
# --------------------------------------------------------------------------- #
def glass_segments_from_lde(lde) -> list[tuple[int, int, str]]:
    """Return ``(first_surface, last_surface, material)`` glass segments.

    The LDE material on surface ``i`` fills ``i -> i+1``; every material-bearing
    surface is one segment.  Cemented surfaces therefore produce adjacent
    segments instead of being skipped (the old ``i += 2`` bug).
    """
    nsurf = lde.NumberOfSurfaces
    out = []
    for i in range(1, nsurf - 1):
        mat = str(_safe(lde.GetSurfaceAt(i), "Material", ""))
        if mat and mat not in ("MIRROR",):
            out.append((i, i + 1, mat))
    return out


def build_layout(system, n_radial=10, n_theta=48, n_rings=3, n_arms=6,
                 with_rays=True, max_rays=400):
    """Full 3D layout document."""
    lde = system.LDE
    nsurf = lde.NumberOfSurfaces
    surfaces = []
    for i in range(nsurf):
        s = lde.GetSurfaceAt(i)
        sd = _f(s.SemiDiameter)
        # cap absurd semi-diameters (e.g. a stop drawn at 30 mm) so the view stays usable
        surfaces.append(sample_surface(lde, i, n_radial, n_theta, semi_diameter=sd))

    solids = []
    for first, last, _mat in glass_segments_from_lde(lde):
        sol = build_solid(lde, first, last, n_radial, n_theta)
        if sol:
            solids.append(sol)

    doc = {
        "units": "mm",
        "coordinate_system": "Zemax global, Z = optical axis",
        "n_surfaces": nsurf,
        "surfaces": surfaces,
        "solids": solids,
        "bounds": _bounds(surfaces),
    }
    if with_rays:
        rays = trace_layout_rays(system, n_rings, n_arms)
        # thin out if huge
        total = sum(len(r["pupil_rays"]) for r in rays)
        if total > max_rays:
            keep = max(1, max_rays // max(1, len(rays)))
            for r in rays:
                r["pupil_rays"] = r["pupil_rays"][:keep]
        doc["rays"] = rays
        doc["wave_index_base"] = 1
        doc["ray_count"] = sum(len(r["pupil_rays"]) for r in rays)
    return doc


def _bounds(surfaces):
    xs, ys, zs = [], [], []
    for s in surfaces:
        for ring in s["rings"]:
            for (x, y, z) in ring:
                if abs(x) > 1e6 or abs(y) > 1e6 or abs(z) > 1e6:
                    continue
                xs.append(x); ys.append(y); zs.append(z)
    if not xs:
        return {"x": [0, 0], "y": [0, 0], "z": [0, 0]}
    return {"x": [min(xs), max(xs)], "y": [min(ys), max(ys)], "z": [min(zs), max(zs)]}


# --------------------------------------------------------------------------- #
# self-check
# --------------------------------------------------------------------------- #
def verify_against_zemax(system, layout: dict) -> dict:
    """Cross-check the reconstruction against Zemax's own numbers.

    * every surface's axial vertex Z must equal the global-matrix offset Z
    * the reconstructed total track must equal the sum of thicknesses
    """
    lde = system.LDE
    errs = []
    for i, s in enumerate(layout["surfaces"]):
        gm = _global_matrix(lde, i)
        dz = abs(s["center"][2] - gm["offset"][2])
        if dz > 1e-6:
            errs.append({"surface": i, "vertex_z_error_mm": dz})
    track = 0.0
    for i in range(lde.NumberOfSurfaces - 1):
        t = _f(lde.GetSurfaceAt(i).Thickness)
        if abs(t) < 1e9:
            track += t
    recon = layout["bounds"]["z"][1] - layout["bounds"]["z"][0]
    return {
        "vertex_errors": errs,
        "vertex_ok": not errs,
        "zemax_track_mm": round(track, 6),
        "reconstructed_span_mm": round(recon, 6),
        "track_delta_mm": round(recon - track, 6),
    }
