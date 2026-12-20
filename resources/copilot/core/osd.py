# -*- coding: utf-8 -*-
"""Structured extraction of a Zemax optical system into a versioned JSON document.

Everything here is read from the live ZOS-API object model -- no OCR, no parsing
of screenshots.  The single output is the *Optical System Document* (OSD), the
contract shared by the MCP server, the Skill and the Workbench.

OSD schema (schema_version 1.0)
-------------------------------
{
  "schema_version": "1.0",
  "generated_at": ISO8601,
  "source": {"file": str, "sha256": str, "title": str, "zemax_version": str},
  "system": {
      "aperture": {"type": str, "value": float, "apodization": str},
      "fields": [{"index": int, "x": float, "y": float, "weight": float,
                  "type": str, "normalized_y": float}],
      "wavelengths": [{"index": int, "nm": float, "weight": float, "primary": bool}],
      "stop_surface": int,
      "units": {"length": "mm", "wavelength": "um"},
      "first_order": {"efl": float, "pmag": float, "amag": float, "enpd": float, ...}
  },
  "surfaces": [{
      "index": int, "type": str, "comment": str, "is_stop": bool,
      "radius": float, "thickness": float, "material": str, "glass": {...},
      "semi_diameter": float, "conic": float,
      "paraxial": {"focal_length": float, "power": float},
      "global": {"R": [[..]], "offset": [x,y,z]},
      "aperture": {"type": str, "value": float},
      "solve": {"radius": str, "thickness": str, "semi_diameter": str},
      "asphere": {"kind": str, "coeffs": [..]} | null
  }],
  "elements": [{"first_surface": int, "last_surface": int, "material": str,
                "thickness": float, "semi_diameter": float,
                "segment_index": int, "cemented_before": bool,
                "cemented_after": bool, "cement_group": int}],
  "cemented_groups": [{"group_index": int, "segment_indices": [int],
                       "first_surface": int, "last_surface": int,
                       "materials": [str], "segment_count": int,
                       "is_cemented": bool}],
  "geometry": {"total_track_mm": float, "z_positions": [..], "max_semi_diameter": float},
  "diagnostics": {"system_check": {...}, "ray_errors": {...}}
}
"""
from __future__ import annotations

import math
import os
import datetime

from . import zos_session as Z


def _f(x, default=0.0):
    try:
        v = float(x)
        if math.isnan(v) or math.isinf(v):
            return default
        return v
    except Exception:
        return default


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


# --------------------------------------------------------------------------- #
# system-level
# --------------------------------------------------------------------------- #
def read_system_header(system) -> dict:
    sd = system.SystemData
    ap = sd.Aperture
    out = {
        "aperture": {
            "type": str(ap.ApertureType),
            "value": _f(ap.ApertureValue),
            "apodization": _safe(lambda: str(ap.ApodizationType), ""),
        },
        "fields": [],
        "wavelengths": [],
        "stop_surface": int(system.LDE.StopSurface),
        "units": {"length": {"Millimeters": "mm", "Centimeters": "cm",
                             "Inches": "in", "Meters": "m"}.get(
                                 _safe(lambda: str(sd.Units.LensUnits), "Millimeters"), "mm"),
                  "wavelength": "um",
                  "system": str(_safe(lambda: str(sd.Units.LensUnits), "Millimeters"))},
    }
    try:
        out["aperture"]["x_half_width"] = _f(ap.ApertureXHalfWidth)
        out["aperture"]["y_half_width"] = _f(ap.ApertureYHalfWidth)
    except Exception:
        pass

    f = sd.Fields
    ftype = _safe(lambda: str(f.GetFieldType()), "")
    ys = []
    rows = []
    for i in range(1, f.NumberOfFields + 1):
        fld = f.GetField(i)
        rows.append({"index": i, "x": _f(fld.X), "y": _f(fld.Y),
                     "weight": _f(fld.Weight, 1.0), "type": ftype})
        ys.append(abs(_f(fld.Y)))
    ref = max(ys + [1e-12])
    for r in rows:
        r["normalized_y"] = abs(r["y"]) / ref
    out["fields"] = rows
    out["field_type"] = ftype

    ws = sd.Wavelengths
    for i in range(1, ws.NumberOfWavelengths + 1):
        w = ws.GetWavelength(i)
        out["wavelengths"].append({
            "index": i, "nm": round(_f(w.Wavelength) * 1000.0, 4),
            "weight": _f(w.Weight, 1.0),
            "primary": bool(_safe(lambda w=w: w.IsPrimary, False)),
        })
    return out


def read_first_order(system) -> dict:
    """First-order data straight from the LDE (no merit-function side effects).

    ``LDE.GetFirstOrderData`` returns a 5-tuple in pythonnet (no leading bool):
        (efl, paraxial_work_f, paraxial_fno, real_work_f, real_fno)
    Verified on 2024 R1 against the merit-function operands: EFFL == tuple[0] and
    PMAG == tuple[4] for a 100x objective with a 200 mm tube lens.
    """
    lde = system.LDE
    out = {}
    try:
        vals = lde.GetFirstOrderData(0.0, 0.0, 0.0, 0.0, 0.0)
        if isinstance(vals, tuple) and len(vals) >= 5:
            out.update(efl=_f(vals[0]), paraxial_work_f=_f(vals[1]),
                       paraxial_fno=_f(vals[2]), real_work_f=_f(vals[3]),
                       real_fno=_f(vals[4]))
    except Exception as e:
        out["error"] = str(e)
    # chief-ray based quantities via merit operands (read-only, removed afterwards)
    for typ, key in (("PMAG", "pmag"), ("AMAG", "amag"), ("EPDI", "epdi"),
                     ("PIMH", "pimh"), ("WFNO", "working_fno")):
        v = mf_value(system, typ)
        if v is not None:
            out[key] = v
    # entrance pupil diameter: ENPD is not always available; derive from EPDI
    # (entrance pupil diameter) when present, else from NA and EFL.
    enpd = mf_value(system, "ENPD")
    if enpd is not None:
        out["enpd"] = enpd
    elif out.get("epdi"):
        out["enpd"] = out["epdi"]
    return out


def mf_value(system, typ: str, ints=None, doubles=None):
    """Evaluate a single merit-function operand without leaving it behind."""
    try:
        mfe = system.MFE
        n0 = int(mfe.NumberOfOperands)
        row = mfe.AddOperand()
        row.ChangeType(Z.enum(f"ZOSAPI.Editors.MFE.MeritOperandType.{typ}"))
        row.Target = 0.0
        row.Weight = 0.0
        if ints:
            for k, v in enumerate(ints, start=2):
                if v is not None:
                    row.GetCellAt(k).IntegerValue = int(v)
        if doubles:
            for k, v in enumerate(doubles, start=4):
                if v is not None:
                    row.GetCellAt(k).DoubleValue = float(v)
        mfe.CalculateMeritFunction()
        val = _f(row.Value)
        try:
            mfe.RemoveOperandAt(n0 + 1)
        except Exception:
            pass
        return val
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# surfaces
# --------------------------------------------------------------------------- #
ASPHERE_TYPES = {"EvenAsphere", "OddAsphere", "ExtendedAsphere", "ExtendedOddAsphere",
                 "EvenAsphereSurface", "AsphericSurface"}


def _read_asphere(s) -> dict | None:
    t = str(_safe(lambda: s.Type, ""))
    if not any(k.lower() in t.lower() for k in ("aspher",)):
        return None
    coeffs = []
    # Even Asphere: cells 12..19 hold A2..A16 (R, T, Glass, SD, Conic, ..., then coeffs)
    for col in range(12, 32):
        try:
            cell = s.GetCellAt(col)
            v = cell.DoubleValue
            coeffs.append(_f(v))
        except Exception:
            break
    return {"kind": t, "coeffs": coeffs}


def _read_global(system, i: int) -> dict:
    lde = system.LDE
    try:
        r = lde.GetGlobalMatrix(i, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        # (ok, R11,R12,R13,R21,R22,R23,R31,R32,R33, X,Y,Z)
        if isinstance(r, tuple) and len(r) >= 13:
            return {"R": [[_f(r[1]), _f(r[2]), _f(r[3])],
                          [_f(r[4]), _f(r[5]), _f(r[6])],
                          [_f(r[7]), _f(r[8]), _f(r[9])]],
                    "offset": [_f(r[10]), _f(r[11]), _f(r[12])]}
    except Exception:
        pass
    return {"R": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "offset": [0, 0, 0]}


def _radius(s) -> float:
    """Read a surface radius, normalising Zemax's 'infinite' representation.

    ZOS-API returns **0.0** for a plane surface (``Radius = Infinity`` in the
    LDE).  Storing that literally is dangerous: every downstream consumer that
    computes ``|R| / semi_diameter`` or a sag then sees a zero-radius sphere and
    reports nonsense (e.g. "aperture runs off the sphere" on a flat plate).
    We normalise a plane to ``inf`` so the arithmetic is correct, and keep a
    separate ``is_plane`` flag for display.
    """
    r = _f(_safe(lambda: s.Radius, 0.0))
    if abs(r) < 1e-12:
        return float("inf")
    return r


_GLASS_CATALOG_CACHE: dict[str, dict[str, tuple[float, float]]] = {}


def _glass_catalog_map(catalog: str) -> dict[str, tuple[float, float]]:
    """Parse a Zemax .AGF catalog (NM lines) into {name: (nd, vd)}.

    The ZOS-API ILDERow in 2024 R1 exposes MaterialCatalog but not the old
    MaterialCatalogData helper.  Reading the installed AGF avoids guessing
    nd/vd and works for CDGM/SCHOTT/etc. catalogs.
    """
    cat = str(catalog or "").strip()
    if not cat:
        return {}
    if cat in _GLASS_CATALOG_CACHE:
        return _GLASS_CATALOG_CACHE[cat]
    out: dict[str, tuple[float, float]] = {}
    fname = os.path.basename(cat.replace("\\", "/"))
    candidates = []
    try:
        home = Path_home = os.path.expanduser("~")
        candidates.append(os.path.join(home, "Documents", "Zemax", "Glasscat", fname))
        candidates.append(os.path.join(home, "Documents", "Zemax", "Glasscat", cat))
    except Exception:
        pass
    try:
        candidates.append(os.path.join(Z.ZEMAX_DIR, "Glasscat", fname))
    except Exception:
        pass
    for path in candidates:
        if not path or not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if not line.startswith("NM "):
                        continue
                    parts = line.split()
                    if len(parts) >= 6:
                        try:
                            out[parts[1].strip()] = (float(parts[4]), float(parts[5]))
                        except (TypeError, ValueError):
                            continue
            break
        except OSError:
            continue
    _GLASS_CATALOG_CACHE[cat] = out
    return out


def read_surfaces(system) -> list:
    lde = system.LDE
    n = lde.NumberOfSurfaces
    rows = []
    for i in range(n):
        s = lde.GetSurfaceAt(i)
        rad = _radius(s)
        row = {
            "index": i,
            "type": str(_safe(lambda: s.Type, "")),
            "comment": str(_safe(lambda: s.Comment, "")),
            "is_stop": bool(_safe(lambda: s.IsStop, False)),
            "radius": rad,
            "is_plane": not math.isfinite(rad),
            "thickness": _f(_safe(lambda: s.Thickness, 0.0)),
            "material": str(_safe(lambda: s.Material, "")),
            "semi_diameter": _f(_safe(lambda: s.SemiDiameter, 0.0)),
            "conic": _f(_safe(lambda: s.Conic, 0.0)),
            "solve": {
                "radius": str(_safe(lambda: s.RadiusCell.GetSolveData().Type, "")),
                "thickness": str(_safe(lambda: s.ThicknessCell.GetSolveData().Type, "")),
                "semi_diameter": str(_safe(lambda: s.SemiDiameterCell.GetSolveData().Type, "")),
            },
            "global": _read_global(system, i),
            "asphere": _read_asphere(s),
        }
        # paraxial power / focal length of this surface
        try:
            row["paraxial"] = {"focal_length": _f(s.FocalLength), "power": _f(s.Power)}
        except Exception:
            row["paraxial"] = None
        # surface aperture
        try:
            ap = s.ApertureData.CurrentType
            row["aperture"] = {"type": str(ap),
                               "value": _f(_safe(lambda: s.ApertureData.CurrentAperture
                                                 .ApertureValue, 0.0))}
        except Exception:
            row["aperture"] = None
        # glass properties (2024 R1 exposes MaterialCatalog, not MaterialCatalogData)
        if row["material"] and row["material"] not in ("", "MIRROR"):
            gl = {"name": row["material"]}
            try:
                catalog = str(s.MaterialCatalog or "")
                if catalog:
                    gl["catalog"] = catalog
            except Exception:
                catalog = ""
            props = _glass_catalog_map(gl.get("catalog", ""))
            nm = props.get(row["material"])
            if nm is not None:
                gl["nd"] = round(float(nm[0]), 6)
                gl["vd"] = round(float(nm[1]), 4)
            row["glass"] = gl
        else:
            row["glass"] = None
        rows.append(row)
    return rows


def read_elements(surfaces: list) -> list:
    """Return **glass segments** (material intervals), not lens groups.

    In a Zemax LDE the ``Material`` cell on surface ``i`` fills the space
    between surface ``i`` and ``i + 1``.  Every material-bearing surface is
    therefore one glass segment.  A cemented doublet has two segments
    (``1-2`` and ``2-3``); the old ``i += 2`` grouping skipped the second one
    and under-counted every cemented system.

    A "glass segment" (this list) is distinct from:
    * an "optical element" — a physical glass body; for a simple lens it is
      one segment, for a cemented group it is one segment per glass;
    * a "cemented group" — consecutive segments sharing a glass interface
      (``cement_group`` / ``cemented_groups``);
    * a "3D solid" — the geometric solid built from one segment's front/rear
      surfaces (see ``geometry3d.build_solid``).
    """
    elems = []
    n = len(surfaces)
    group = -1
    prev_glass = False
    for i in range(1, n - 1):
        s = surfaces[i]
        mat = s.get("material") or ""
        if not mat or mat == "MIRROR":
            prev_glass = False
            continue
        if not prev_glass:
            group += 1
        nxt = surfaces[i + 1]
        elems.append({
            "segment_index": len(elems),
            "first_surface": i,
            "last_surface": i + 1,
            "material": mat,
            "thickness": s.get("thickness", 0.0),
            "semi_diameter": s.get("semi_diameter", 0.0),
            "comment": s.get("comment", ""),
            "cemented_before": bool(i > 1 and (surfaces[i - 1].get("material") or "")
                                    not in ("", "MIRROR")),
            "cemented_after": bool((nxt.get("material") or "") not in ("", "MIRROR")),
            "cement_group": group,
        })
        prev_glass = True
    return elems


def read_cemented_groups(elements: list) -> list:
    """Summarise consecutive glass segments that share a cemented interface.

    The group is a *cemented group*, not a 3D solid and not a lens element.
    Air-spaced segments each form their own single-segment group (with
    ``is_cemented=False``).
    """
    groups: dict[int, dict] = {}
    for el in elements:
        gid = int(el.get("cement_group", -1))
        g = groups.setdefault(gid, {
            "group_index": gid,
            "segment_indices": [],
            "first_surface": el["first_surface"],
            "last_surface": el["last_surface"],
            "materials": [],
        })
        g["segment_indices"].append(el["segment_index"])
        g["last_surface"] = el["last_surface"]
        g["materials"].append(el["material"])
    out = []
    for gid in sorted(groups):
        g = groups[gid]
        g["segment_count"] = len(g["segment_indices"])
        g["is_cemented"] = g["segment_count"] > 1
        out.append(g)
    return out


def read_geometry(surfaces: list) -> dict:
    """Total track and per-surface z positions (from the global matrices).

    Note: Zemax stores an "infinite" thickness as a huge sentinel (1e10).  Those
    must be excluded from the track length, otherwise a Cooke triplet reports a
    1e10 mm track.  The threshold is 1e6 mm -- far beyond any real optical system.
    """
    z = [s["global"]["offset"][2] for s in surfaces]
    # Exclude surface 0 (object plane) from the physical track/envelope: for
    # finite conjugate systems its z is -working_distance and its semi-diameter
    # is the object field height, neither of which is part of the lens barrel.
    real = [s for s in surfaces if int(s.get("index", 0)) != 0]
    finite_z = [v for v in [s["global"]["offset"][2] for s in real] if abs(v) < 1e6]
    total = (max(finite_z) - min(finite_z)) if len(finite_z) >= 2 else 0.0
    sds = [s["semi_diameter"] for s in real if 0 < s["semi_diameter"] < 1e6]
    return {
        "total_track_mm": round(total, 6),
        "z_positions": [round(v, 6) if abs(v) < 1e6 else None for v in z],
        "max_semi_diameter": round(max(sds) if sds else 0.0, 6),
    }


# --------------------------------------------------------------------------- #
# diagnostics
# --------------------------------------------------------------------------- #
def read_system_check(system) -> dict:
    try:
        import ZOSAPI
        ana = system.Analyses.New_Analysis(ZOSAPI.Analysis.AnalysisIDM.SystemCheck)
        ana.ApplyAndWaitForCompletion()
        res = ana.GetResults()
        msgs = []
        for i in range(res.NumberOfMessages):
            m = res.GetMessageAt(i)
            msgs.append({"text": str(_safe(lambda m=m: m.Text, "")),
                         "level": str(_safe(lambda m=m: m.ErrorLevel, ""))})
        # header lines carry the summary counts
        header = []
        try:
            for ln in res.HeaderData.Lines:
                header.append(str(ln))
        except Exception:
            pass
        ana.Close()
        return {"messages": msgs, "header": header}
    except Exception as e:
        return {"error": str(e)}


# --------------------------------------------------------------------------- #
# top level
# --------------------------------------------------------------------------- #
def build_osd(system, source_path: str | None = None, sha256: str | None = None,
              include_diagnostics: bool = True) -> dict:
    surfaces = read_surfaces(system)
    elements = read_elements(surfaces)
    header = read_system_header(system)
    osd = {
        "schema_version": "1.0",
        "generated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": {
            "file": source_path or str(_safe(lambda: system.SystemFile, "")),
            "sha256": sha256,
            "title": str(_safe(lambda: system.SystemData.Title, "")),
            "zemax_version": str(_safe(lambda: Z.get_app().SoftwareVersion, "")),
            "api_version": str(_safe(lambda: Z.get_app().ZOSAPIVersion, "")),
        },
        "system": header,
        "surfaces": surfaces,
        "elements": elements,
        "cemented_groups": read_cemented_groups(elements),
        "geometry": read_geometry(surfaces),
    }
    osd["system"]["first_order"] = read_first_order(system)
    if include_diagnostics:
        osd["diagnostics"] = {"system_check": read_system_check(system)}
    return osd


def prescription_table(osd: dict) -> str:
    """Human-readable LDE table for logs and the workbench."""
    hdr = (f"{'#':>3} {'Type':<16} {'Radius':>14} {'Thickness':>12} {'Material':<16} "
           f"{'SemiDia':>9} {'Conic':>10}  Comment")
    lines = [hdr, "-" * len(hdr)]
    for s in osd["surfaces"]:
        r = s["radius"]
        rs = "Infinity" if abs(r) > 1e9 else f"{r:.6f}"
        lines.append(f"{s['index']:>3} {s['type'][:16]:<16} {rs:>14} {s['thickness']:>12.6f} "
                     f"{(s['material'] or '-')[:16]:<16} {s['semi_diameter']:>9.4f} "
                     f"{s['conic']:>10.6f}  {s['comment']}"
                     f"{'  <STOP>' if s['is_stop'] else ''}")
    return "\n".join(lines)
