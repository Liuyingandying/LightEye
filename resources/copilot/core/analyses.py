# -*- coding: utf-8 -*-
"""Analysis extraction: turn ZOS-API analysis results into structured series.

Key finding (verified on OpticStudio 2024 R1)
---------------------------------------------
Every analysis exposes ``IAR_`` with ``NumberOfDataSeries`` / ``GetDataSeries(i)``
where each series has ``XData`` (IVectorData), ``YData`` (IMatrixData) and
``SeriesLabels``.  This is *far* more robust than parsing the localised text
export (the Chinese UI writes "视场：" / "子午" etc.).

* FFT MTF      -> one series per field; labels ["子午","弧矢"] (T/S)
* FieldCurv+Dist -> one series per wavelength; labels
                    ["Tan位移","矢高位移","实部高度","参考高度","畸变"]
                    XData = object/image height (mm)
                    col0 = tangential focus shift, col1 = sagittal focus shift,
                    col4 = distortion (%)
* RayFan       -> 2 series per field (tangential, sagittal); labels = wavelengths
* StandardSpot -> no data series; use ``res.SpotData`` (IAR_SpotDataResultMatrix)
* Layout       -> Tools.Layouts.OpenCrossSectionExport / Open3DViewerExport
                  (image file only; ASCII path required)
"""
from __future__ import annotations

import math
import os
import copy
import shutil
import time

from . import zos_session as Z


def _num(x, default=0.0):
    try:
        v = float(x)
        if v != v or v in (float("inf"), float("-inf")):
            return default
        return v
    except Exception:
        return default


def _vec(vd) -> list:
    try:
        n = int(vd.Length)
    except Exception:
        return []
    return [round(_num(vd.GetValueAt(i)), 8) for i in range(n)]


def _mat(md) -> list:
    """IMatrixData -> list of columns (each a list of rows)."""
    try:
        rows, cols = int(md.Rows), int(md.Cols)
    except Exception:
        return []
    return [[round(_num(md.GetValueAt(r, c)), 8) for r in range(rows)] for c in range(cols)]


def _hexapolar_pupil(n_rings: int) -> list[tuple[float, float]]:
    """Zemax-style hexapolar normalized pupil sample grid (centre + rings)."""
    n_rings = max(1, int(n_rings))
    pts = [(0.0, 0.0)]
    for rr in range(1, n_rings + 1):
        r = rr / float(n_rings)
        for k in range(6 * rr):
            a = 2.0 * math.pi * k / (6 * rr)
            pts.append((r * math.cos(a), r * math.sin(a)))
    return pts


def _local_vals(grid) -> list[list] | None:
    """Extract real IAR_DataGrid.Values (NaN -> None) as JSON-safe rows."""
    try:
        arr = grid.Values
        nx, ny = int(grid.Nx), int(grid.Ny)
        # Normalize rectangular .NET matrices to values[x][y] for the viewer.
        transpose = nx != ny and hasattr(arr, "GetLength") and arr.GetLength(0) == ny
        rows = []
        for i in range(nx):
            row = []
            for j in range(ny):
                v = _num(arr[j, i] if transpose else arr[i, j], None)
                if v is None or abs(v) > 1e20:
                    row.append(None)
                else:
                    row.append(round(float(v), 8))
            rows.append(row)
        return rows
    except Exception:
        return None


def _open(system, analysis_name: str, settings: dict | None = None):
    ZOSAPI = Z.zemax_api()
    aid = getattr(ZOSAPI.Analysis.AnalysisIDM, analysis_name)
    ana = system.Analyses.New_Analysis(aid)
    if ana is None:
        raise RuntimeError(f"analysis {analysis_name} unavailable")
    if settings:
        st = ana.GetSettings()
        for k, v in settings.items():
            try:
                setattr(st, k, v)
            except Exception:
                pass
    ana.ApplyAndWaitForCompletion()
    return ana


# --------------------------------------------------------------------------- #
# MTF
# --------------------------------------------------------------------------- #
def mtf(system, max_freq: float | None = None, sample_size: str | None = None) -> dict:
    settings = {}
    if max_freq:
        settings["MaximumFrequency"] = float(max_freq)
    if sample_size:
        try:
            settings["SampleSize"] = Z.enum(f"ZOSAPI.Analysis.SampleSizes.{sample_size}")
        except Exception:
            pass
    ana = _open(system, "FftMtf", settings)
    try:
        res = ana.GetResults()
        fields = []
        for i in range(res.NumberOfDataSeries):
            ds = res.GetDataSeries(i)
            x = _vec(ds.XData)
            cols = _mat(ds.YData)
            labels = [str(s) for s in ds.SeriesLabels]
            desc = str(ds.Description)
            fields.append({
                "series_index": i,
                "description": desc,
                "labels": labels,
                "freq_lpmm": x,
                "T": cols[0] if len(cols) > 0 else [],
                "S": cols[1] if len(cols) > 1 else [],
            })
        return {"kind": "fft_mtf", "fields": fields,
                "x_label": "spatial frequency (lp/mm)", "y_label": "MTF",
                "max_freq_lpmm": max((max(f["freq_lpmm"]) for f in fields
                                      if f["freq_lpmm"]), default=None),
                "sample_size": sample_size or "default"}
    finally:
        try:
            ana.Close()
        except Exception:
            pass


def mtf_at(mtf_doc: dict, freq: float) -> list:
    """Interpolate T/S MTF at a frequency for every field."""
    out = []
    for f in mtf_doc.get("fields", []):
        xs = f.get("freq_lpmm") or []
        row = {"description": f.get("description", "")}
        for key in ("T", "S"):
            ys = f.get(key) or []
            v = None
            if xs and len(xs) == len(ys) and xs[0] <= freq <= xs[-1]:
                if freq == xs[0]:
                    v = ys[0]
                elif freq == xs[-1]:
                    v = ys[-1]
                else:
                    for i in range(1, len(xs)):
                        if xs[i] >= freq:
                            x0, x1, y0, y1 = xs[i - 1], xs[i], ys[i - 1], ys[i]
                            if y0 is not None and y1 is not None:
                                v = y0 + (y1 - y0) * (freq - x0) / (x1 - x0) if x1 != x0 else y0
                            break
            row[key] = round(v, 6) if v is not None else None
        out.append(row)
    return out


# --------------------------------------------------------------------------- #
# field curvature / distortion
# --------------------------------------------------------------------------- #
def field_curvature_distortion(system) -> dict:
    ana = _open(system, "FieldCurvatureAndDistortion")
    try:
        res = ana.GetResults()
        series = []
        for i in range(res.NumberOfDataSeries):
            ds = res.GetDataSeries(i)
            x = _vec(ds.XData)
            cols = _mat(ds.YData)
            labels = [str(s) for s in ds.SeriesLabels]
            series.append({
                "series_index": i,
                "description": str(ds.Description),
                "labels": labels,
                "height_mm": x,
                "tangential_shift_mm": cols[0] if len(cols) > 0 else [],
                "sagittal_shift_mm": cols[1] if len(cols) > 1 else [],
                "real_height_mm": cols[2] if len(cols) > 2 else [],
                "ref_height_mm": cols[3] if len(cols) > 3 else [],
                "distortion_pct": cols[4] if len(cols) > 4 else [],
            })
        return {"kind": "field_curvature_distortion", "series": series,
                "x_label": "field height (mm)",
                "y_label": "focus shift (mm) / distortion (%)"}
    finally:
        try:
            ana.Close()
        except Exception:
            pass


def astigmatism_report(fcd: dict) -> dict:
    """Derive the astigmatic field difference (T - S) and Petzval-ish summary."""
    rows = []
    for s in fcd.get("series", []):
        h = s["height_mm"]
        t = s["tangential_shift_mm"]
        sg = s["sagittal_shift_mm"]
        d = s["distortion_pct"]
        n = min(len(h), len(t), len(sg))
        if n == 0:
            continue
        # ignore the axial sample (height 0) for the max-astigmatism search
        best = {"height_mm": 0.0, "astig_mm": 0.0}
        for i in range(n):
            diff = abs(t[i] - sg[i])
            if abs(h[i]) > 1e-9 and diff > abs(best["astig_mm"]):
                best = {"height_mm": h[i], "astig_mm": round(t[i] - sg[i], 6)}
        rows.append({
            "series": s["description"],
            "max_astigmatism_mm": best["astig_mm"],
            "at_height_mm": best["height_mm"],
            "max_field_shift_t_mm": round(t[-1], 6) if t else None,
            "max_field_shift_s_mm": round(sg[-1], 6) if sg else None,
            "max_distortion_pct": round(max((abs(v) for v in d), default=0.0), 6),
        })
    return {"per_wavelength": rows}


# --------------------------------------------------------------------------- #
# spot
# --------------------------------------------------------------------------- #
def _spot_points(system, refs: dict, ray_density: int = 6) -> dict:
    """Trace a real hexapolar pupil grid and return per-field/wave spot points.

    StandardSpot exposes RMS summaries but no raw scatter list through ZOS-API.
    We therefore trace real rays with ``OpenBatchRayTrace`` to the image
    surface and subtract the analysis' Chief-Ray reference coordinate, which is
    the same reference convention as the Standard Spot Diagram.  Coordinates
    are returned in micrometres for direct display.
    """
    lde = system.LDE
    last = int(lde.NumberOfSurfaces) - 1
    nf = int(system.SystemData.Fields.NumberOfFields)
    nw = int(system.SystemData.Wavelengths.NumberOfWavelengths)
    from .geometry3d import normalized_fields
    fxy = normalized_fields(system)
    pupil = _hexapolar_pupil(ray_density)
    real = Z.enum("ZOSAPI.Tools.RayTrace.RaysType.Real")
    opd = Z.enum("ZOSAPI.Tools.RayTrace.OPDMode.None")
    out = {"fields": {}, "rays_per_field_wave": len(pupil), "rings": int(ray_density)}
    rt = system.Tools.OpenBatchRayTrace()
    try:
        for fi in range(1, nf + 1):
            fx, fy = fxy[fi - 1]
            for wi in range(1, nw + 1):
                data = rt.CreateNormUnpol(len(pupil), real, last)
                for px, py in pupil:
                    # ZOS-API wave 0 aliases the primary wavelength.
                    data.AddRay(wi, float(fx), float(fy),
                                float(px), float(py), opd)
                rt.RunAndWaitForCompletion()
                data.StartReadingResults()
                rx_mm, ry_mm = refs.get((fi, wi), (0.0, 0.0))
                rx, ry = _num(rx_mm) * 1000.0, _num(ry_mm) * 1000.0
                pts = []
                for _ in pupil:
                    t = data.ReadNextResult()
                    if bool(t[0]) and int(t[2]) == 0 and int(t[3]) == 0 and all(
                            _num(t[j], None) is not None for j in (4, 5)):
                        pts.append([round(_num(t[4]) * 1000.0 - rx, 4),
                                    round(_num(t[5]) * 1000.0 - ry, 4)])
                if pts:
                    rms = math.sqrt(sum(p[0] ** 2 + p[1] ** 2 for p in pts) / len(pts))
                    cx = sum(p[0] for p in pts) / len(pts)
                    cy = sum(p[1] for p in pts) / len(pts)
                else:
                    rms = cx = cy = None
                out["fields"].setdefault(fi, {})[wi] = {
                    "points": pts,
                    "point_rms_um": round(rms, 4) if rms is not None else None,
                    "centroid_x_um": round(cx, 4) if cx is not None else None,
                    "centroid_y_um": round(cy, 4) if cy is not None else None,
                    "ref_x_um": round(rx, 4), "ref_y_um": round(ry, 4),
                }
    finally:
        try:
            rt.Close()
        except Exception:
            pass
    return out


def spot(system, ray_density: int = 6, with_points: bool = True) -> dict:
    """Spot metrics + real traced scatter points.

    Unit note: ``IAR_SpotDataResultMatrix`` radii are already in **micrometres**
    (verified against the same model's text export). The scatter points
    come from a real batch ray trace and are
    stored per field / wavelength relative to the chief-ray reference.
    """
    settings = {}
    try:
        settings["RayDensity"] = int(ray_density)
    except Exception:
        pass
    ana = _open(system, "StandardSpot", settings)
    refs: dict = {}
    try:
        res = ana.GetResults()
        sd = res.SpotData
        nf = int(sd.NumberOfFields)
        nw = int(sd.NumberOfWavelengths)
        fields = []
        for fi in range(1, nf + 1):
            per_wave = []
            for wi in range(1, nw + 1):
                rx = _num(sd.GetReferenceCoordinate_X_For(fi, wi))
                ry = _num(sd.GetReferenceCoordinate_Y_For(fi, wi))
                refs[(fi, wi)] = (rx, ry)
                per_wave.append({
                    "wave": wi,
                    "rms_um": round(_num(sd.GetRMSSpotSizeFor(fi, wi)), 4),
                    "rms_x_um": round(_num(sd.GetRMSSpot_X_For(fi, wi)), 4),
                    "rms_y_um": round(_num(sd.GetRMSSpot_Y_For(fi, wi)), 4),
                    "geo_um": round(_num(sd.GetGeoSpotSizeFor(fi, wi)), 4),
                    "ref_x_mm": round(rx, 6),
                    "ref_y_mm": round(ry, 6),
                })
            fields.append({"field": fi, "per_wavelength": per_wave})
        # Note: ZOS-API MeanRadius / MaxRadius summary values are known to be
        # unreliable (see knowledge/README.md); only per-field/wave RMS and the
        # real traced scatter points below are stored for display.
        doc = {"kind": "spot", "fields": fields,
               "units": "um", "raw_matrix_units": "um", "raw_summary_units": "mm",
               "points_available": False}
    finally:
        try:
            ana.Close()
        except Exception:
            pass

    if with_points:
        try:
            pts_doc = _spot_points(system, refs, ray_density=ray_density)
            for f in doc["fields"]:
                fi = f["field"]
                for w in f["per_wavelength"]:
                    p = (pts_doc["fields"].get(fi) or {}).get(w["wave"]) or {}
                    w.update({k: p.get(k) for k in
                              ("points", "point_rms_um", "centroid_x_um", "centroid_y_um",
                               "ref_x_um", "ref_y_um")})
            doc["points_available"] = any(
                w.get("points") for f in doc["fields"] for w in f["per_wavelength"])
            doc["point_sampling"] = {
                "wave_index_base": 1,
                "pattern": "hexapolar", "rings": pts_doc["rings"],
                "rays": pts_doc["rays_per_field_wave"],
                "reference": "chief_ray",
                "engine": "ZOS-API batch ray trace",
            }
        except Exception as e:
            doc["points_error"] = str(e)[:500]
    return doc


# --------------------------------------------------------------------------- #
# ray fan
# --------------------------------------------------------------------------- #
def ray_fan(system) -> dict:
    ana = _open(system, "RayFan")
    try:
        res = ana.GetResults()
        series = []
        for i in range(res.NumberOfDataSeries):
            ds = res.GetDataSeries(i)
            series.append({
                "series_index": i,
                "description": str(ds.Description),
                "labels": [str(s) for s in ds.SeriesLabels],
                "pupil": _vec(ds.XData),
                "columns": _mat(ds.YData),
            })
        return {"kind": "ray_fan", "series": series,
                "x_label": "normalized pupil", "y_label": "ray aberration (um)"}
    finally:
        try:
            ana.Close()
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# wavefront / seidel / encircled energy (text-free where possible)
# --------------------------------------------------------------------------- #
def wavefront(system) -> dict:
    """Wavefront map: metadata + the real 2-D grid values from ZOS-API.

    ``IAR_DataGrid.Values`` is a Double[,] with NaN outside the valid pupil.
    Older ODA captures discarded it; we now persist every finite sample, the
    valid sample count, value bounds and coordinate mapping so the UI can draw
    a real colour map / 3-D surface without fabricating missing cells.
    """
    ana = _open(system, "WavefrontMap")
    try:
        res = ana.GetResults()
        grids = []
        for i in range(res.NumberOfDataGrids):
            g = res.GetDataGrid(i)
            values = _local_vals(g)
            valid = 0
            vmin = None
            vmax = None
            if values:
                for row in values:
                    for v in row:
                        if v is None:
                            continue
                        valid += 1
                        vmin = v if vmin is None or v < vmin else vmin
                        vmax = v if vmax is None or v > vmax else vmax
            grids.append({
                "description": str(g.Description), "Nx": int(g.Nx), "Ny": int(g.Ny),
                "Dx": _num(g.Dx), "Dy": _num(g.Dy),
                "MinX": _num(g.MinX), "MinY": _num(g.MinY),
                "x_label": str(g.XLabel), "y_label": str(g.YLabel),
                "value_label": str(g.ValueLabel),
                "values": values,
                "data_available": bool(values is not None and valid > 0),
                "valid_count": valid,
                "n_total": int(g.Nx) * int(g.Ny),
                "min_value": round(vmin, 8) if vmin is not None else None,
                "max_value": round(vmax, 8) if vmax is not None else None,
                "units": "waves",
            })
        header = []
        try:
            header = [str(x) for x in res.HeaderData.Lines]
        except Exception:
            pass
        return {"kind": "wavefront_map", "grids": grids, "header": header,
                "data_available": any(g.get("data_available") for g in grids)}
    finally:
        try:
            ana.Close()
        except Exception:
            pass


def relative_illumination(system) -> dict:
    """Real Relative Illumination analysis (field height mm -> RI, F/# eff)."""
    ana = _open(system, "RelativeIllumination")
    try:
        res = ana.GetResults()
        series = []
        for i in range(res.NumberOfDataSeries):
            ds = res.GetDataSeries(i)
            x = _vec(ds.XData)
            cols = _mat(ds.YData)
            labels = [str(s) for s in ds.SeriesLabels]
            series.append({
                "series_index": i,
                "description": str(ds.Description),
                "labels": labels,
                "height_mm": x,
                "relative_illumination": cols[0] if len(cols) > 0 else [],
                "f_number_efficiency": cols[1] if len(cols) > 1 else [],
            })
        header = []
        try:
            header = [str(x) for x in res.HeaderData.Lines]
        except Exception:
            pass
        return {"kind": "relative_illumination", "series": series,
                "header": header,
                "x_label": "field height (mm)",
                "y_label": "relative illumination (dimensionless)"}
    finally:
        try:
            ana.Close()
        except Exception:
            pass


def encircled_energy(system) -> dict:
    ana = _open(system, "DiffractionEncircledEnergy")
    try:
        res = ana.GetResults()
        series = []
        for i in range(res.NumberOfDataSeries):
            ds = res.GetDataSeries(i)
            series.append({"description": str(ds.Description),
                           "labels": [str(s) for s in ds.SeriesLabels],
                           "radius_um": _vec(ds.XData),
                           "fraction": _mat(ds.YData)})
        return {"kind": "encircled_energy", "series": series}
    finally:
        try:
            ana.Close()
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# layout images
# --------------------------------------------------------------------------- #
def _export_image(tool, dest_path: str, **kw) -> str | None:
    """Run a layout export tool and copy the PNG into the project.

    Zemax writes a corrupt bitmap when the output path is non-ASCII, so the file
    is always produced in the ASCII scratch dir first.
    """
    with Z.scratch_dir("layout") as tmp:
        fn = os.path.join(tmp, "out.png")
        tool.OutputFileName = fn
        tool.SaveImageAsFile = True
        for k, v in kw.items():
            try:
                setattr(tool, k, v)
            except Exception:
                pass
        tool.RunAndWaitForCompletion()
        if not os.path.exists(fn) or os.path.getsize(fn) < 1000:
            return None
        os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
        shutil.copy2(fn, dest_path)
        return dest_path


def layout_cross_section(system, dest_path: str, width=1600, height=900, n_rays=12,
                         start=1, end=None) -> str | None:
    L = system.Tools.Layouts
    tool = L.OpenCrossSectionExport()
    try:
        end = end if end is not None else system.LDE.NumberOfSurfaces - 1
        try:
            tool.SetWavelengthsAll()
            tool.SetFieldsAll()
        except Exception:
            pass
        return _export_image(tool, dest_path, OutputPixelWidth=int(width),
                             OutputPixelHeight=int(height), NumberOfRays=int(n_rays),
                             StartSurface=int(start), EndSurface=int(end))
    finally:
        try:
            tool.Close()
        except Exception:
            pass


def layout_3d(system, dest_path: str, width=1600, height=900, n_rays=12,
              viewpoint: str = "Isometric", start=1, end=None) -> str | None:
    L = system.Tools.Layouts
    tool = L.Open3DViewerExport()
    try:
        end = end if end is not None else system.LDE.NumberOfSurfaces - 1
        try:
            tool.SetCameraViewpoint(Z.enum(f"ZOSAPI.Tools.Layouts.CameraViewpointOptions.{viewpoint}"))
        except Exception:
            pass
        return _export_image(tool, dest_path, OutputPixelWidth=int(width),
                             OutputPixelHeight=int(height), NumberOfRays=int(n_rays),
                             StartSurface=int(start), EndSurface=int(end))
    finally:
        try:
            tool.Close()
        except Exception:
            pass


def layout_shaded(system, dest_path: str, width=1600, height=900, n_rays=12,
                  start=1, end=None) -> str | None:
    L = system.Tools.Layouts
    tool = L.OpenShadedModelExport()
    try:
        end = end if end is not None else system.LDE.NumberOfSurfaces - 1
        try:
            tool.SetWavelengthsAll()
            tool.SetFieldsAll()
        except Exception:
            pass
        return _export_image(tool, dest_path, OutputPixelWidth=int(width),
                             OutputPixelHeight=int(height), NumberOfRays=int(n_rays),
                             StartSurface=int(start), EndSurface=int(end))
    finally:
        try:
            tool.Close()
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# bundle
# --------------------------------------------------------------------------- #
def _timed(out: dict, key: str, fn):
    s = time.time()
    try:
        out[key] = fn()
    except Exception as e:
        out[key] = {"error": str(e)[:800]}
    out.setdefault("timings", {})[key] = round(time.time() - s, 2)


def collect_all(system, out_dir: str, mtf_max: float | None = None,
                with_layout: bool = True, with_ray_fan: bool = True,
                mtf_sample: str | None = None) -> dict:
    """Collect the full analysis bundle.  Returns a dict of structured results."""
    os.makedirs(out_dir, exist_ok=True)
    img_dir = os.path.join(out_dir, "images")
    os.makedirs(img_dir, exist_ok=True)
    t0 = time.time()
    out = {"images": {}, "timings": {},
           "schema": "oda.analyses/2",
           "engine": {"id": "zemax", "name": "Ansys Zemax OpticStudio",
                      "method": "ZOS-API"},
           "collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}

    _timed(out, "mtf", lambda: mtf(system, mtf_max, sample_size=mtf_sample))
    _timed(out, "fcd", lambda: field_curvature_distortion(system))
    _timed(out, "spot", lambda: spot(system))
    if with_ray_fan:
        _timed(out, "ray_fan", lambda: ray_fan(system))
    _timed(out, "wavefront", lambda: wavefront(system))
    _timed(out, "relative_illumination", lambda: relative_illumination(system))
    _timed(out, "encircled_energy", lambda: encircled_energy(system))

    if with_layout:
        s = time.time()
        imgs = {}
        try:
            imgs["cross_section"] = layout_cross_section(
                system, os.path.join(img_dir, "layout_cross_section.png"))
        except Exception as e:
            imgs["cross_section_error"] = str(e)
        try:
            imgs["3d"] = layout_3d(system, os.path.join(img_dir, "layout_3d.png"))
        except Exception as e:
            imgs["3d_error"] = str(e)
        try:
            imgs["shaded"] = layout_shaded(system, os.path.join(img_dir, "layout_shaded.png"))
        except Exception as e:
            imgs["shaded_error"] = str(e)
        out["images"] = imgs
        out["timings"]["layout"] = round(time.time() - s, 2)

    if "fcd" in out and isinstance(out["fcd"], dict) and "series" in out["fcd"]:
        out["astigmatism"] = astigmatism_report(out["fcd"])
    out["timings"]["total"] = round(time.time() - t0, 2)
    return out


def _err(doc) -> bool:
    return not isinstance(doc, dict) or bool(doc.get("error"))


def grid_has_data(grid: dict) -> bool:
    return any(isinstance(v, (int, float)) and math.isfinite(v)
               for row in grid.get("values") or [] for v in row or [])


def missing_analyses(analyses: dict | None) -> list[str]:
    """One predicate for the CLI collector and desktop cache check."""
    a = analyses if isinstance(analyses, dict) else {}
    out = []
    for key, series in (("mtf", "fields"), ("fcd", "series"), ("spot", "fields"),
                        ("wavefront", "grids"), ("ray_fan", "series"),
                        ("relative_illumination", "series"), ("encircled_energy", "series")):
        doc = a.get(key)
        if _err(doc) or not doc.get(series):
            out.append(key)
        elif key == "spot":
            sampling = doc.get("point_sampling") or {}
            # Initial v2.2 captures used wave 0 as the first wavelength.
            stale = (sampling.get("engine") == "ZOS-API batch ray trace"
                     and sampling.get("wave_index_base") != 1)
            if stale or not all(f.get("per_wavelength") and all(
                    w.get("points") for w in f["per_wavelength"]) for f in doc[series]):
                out.append("spot.points")
        elif key == "wavefront" and not any(grid_has_data(g) for g in doc[series]):
            out.append(key)
        elif key == "relative_illumination" and not any(
                s.get("height_mm") and len(s["height_mm"]) == len(s.get(key) or [])
                for s in doc[series]):
            out.append(key)
    return out


def missing_structure(layout: dict | None) -> bool:
    if not layout or layout.get("error") or not layout.get("surfaces") or not layout.get("rays"):
        return True
    return layout.get("wave_index_base") != 1 and any(
        g.get("wave") == 0 for g in layout["rays"])


def collect_missing(system, existing: dict | None, out_dir: str,
                    mtf_max: float | None = None,
                    mtf_sample: str | None = None) -> tuple[dict, list[str]]:
    """Compute each missing analysis independently. Never drop a cached metric."""
    out = copy.deepcopy(existing or {})
    missing = missing_analyses(out)
    if not missing:
        return out, []
    added, reasons = [], {}
    jobs = {
        "mtf": lambda: mtf(system, mtf_max, sample_size=mtf_sample),
        "fcd": lambda: field_curvature_distortion(system),
        "spot": lambda: spot(system),
        "ray_fan": lambda: ray_fan(system),
        "wavefront": lambda: wavefront(system),
        "relative_illumination": lambda: relative_illumination(system),
        "encircled_energy": lambda: encircled_energy(system),
    }
    for item in missing:
        key = item.split(".")[0]
        trial = {"timings": out.setdefault("timings", {})}
        _timed(trial, key, jobs[key])
        result = trial[key]
        unresolved = missing_analyses({key: result})
        if key in unresolved or (item == "spot.points" and item in unresolved):
            reasons[item] = result.get("error") or result.get("points_error") or "未返回有效数据"
            if key not in out:
                out[key] = result
            continue
        if item == "spot.points":
            # Retain summary metrics in the existing capture, including custom fields.
            old = out[key]
            cached = {f["field"]: f for f in old["fields"]}
            merged = []
            for f in result["fields"]:
                previous = cached.get(f["field"], {})
                by_wave = {w["wave"]: w for w in previous.get("per_wavelength") or []}
                waves = [{**by_wave.get(w["wave"], {}), **w} for w in f["per_wavelength"]]
                merged.append({**previous, **f, "per_wavelength": waves})
            old["fields"] = merged
            for k in ("mean_radius_um", "max_radius_um"):
                old.pop(k, None)
            old["point_sampling"] = result.get("point_sampling") or {}
            old.pop("points_error", None)
            old["points_available"] = True
        else:
            out[key] = result
        if key == "fcd":
            out["astigmatism"] = astigmatism_report(result)
        if key == "spot" and "spot.points" in unresolved:
            reasons["spot.points"] = result.get("points_error") or "未返回有效光线"
        added.append(key)
    out["schema"] = "oda.analyses/2"
    out.setdefault("engine", {"id": "zemax", "name": "Ansys Zemax OpticStudio",
                              "method": "ZOS-API"})
    out["backfill"] = {
        "attempted_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "added": added,
        "status": ("partial" if added else "error") if reasons else "ok",
    }
    if reasons:
        out["backfill"]["reason"] = " / ".join(f"{k}: {v}" for k, v in reasons.items())
    return out, added
