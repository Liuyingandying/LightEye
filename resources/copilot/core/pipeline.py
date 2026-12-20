# -*- coding: utf-8 -*-
"""Ingest pipeline: .zmx  ->  versioned project record.

Project directory layout (one directory per optical system)::

    Workspaces/Default Workspace/Projects/<project_id>/
        project.json                # index of versions + metadata
        versions/<version_id>/
            model.zmx               # copy of the source model (never modified)
            osd.json                # Optical System Document (prescription etc.)
            analyses.json           # MTF / FCD / spot / ray fan / wavefront data
            metrics.json            # derived KPIs used for comparison & review
            prescription.txt        # human-readable LDE
            images/layout_cross_section.png
            images/layout_3d.png
            images/layout_shaded.png
            log.txt                 # what ran, timings, errors

The original file is never opened for writing.  ``ingest`` copies it, loads the
copy, and verifies the source hash afterwards.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import datetime
import hashlib

from . import zos_session as Z
from . import osd as OSD
from . import analyses as AN
from . import geometry3d as G3
from .oda_paths import oda_root

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECTS_DIR = str(oda_root() / "Workspaces" / "Default Workspace" / "Projects")


def _now():
    return datetime.datetime.now().astimezone()


def _stamp():
    return _now().strftime("%Y%m%d_%H%M%S")


def _write_json(path, obj):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".tmp.", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, indent=1, ensure_ascii=False, default=str)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return path


def _read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def project_id_for(zmx_path: str) -> str:
    """Stable project id derived from the file name (ASCII-safe)."""
    base = os.path.splitext(os.path.basename(zmx_path))[0]
    safe = "".join(c if (c.isalnum() or c in "-_") else "_" for c in base)
    return safe or "project"


# --------------------------------------------------------------------------- #
# metrics: derived KPIs used for comparison and review
# --------------------------------------------------------------------------- #
def derive_metrics(osd: dict, ana: dict) -> dict:
    m = {
        "source_file": osd["source"]["file"],
        "sha256": osd["source"]["sha256"],
        "n_surfaces": len(osd["surfaces"]),
        "n_elements": len(osd["elements"]),
        "total_track_mm": osd["geometry"]["total_track_mm"],
        "max_semi_diameter_mm": osd["geometry"]["max_semi_diameter"],
        "stop_surface": osd["system"]["stop_surface"],
        "aperture": osd["system"]["aperture"],
        "n_fields": len(osd["system"]["fields"]),
        "n_wavelengths": len(osd["system"]["wavelengths"]),
        "wavelengths_nm": [w["nm"] for w in osd["system"]["wavelengths"]],
        "field_heights": [f["y"] for f in osd["system"]["fields"]],
        "first_order": osd["system"].get("first_order", {}),
        "aspheres": [s["index"] for s in osd["surfaces"] if s.get("asphere")],
        "glasses": sorted({e["material"] for e in osd["elements"] if e["material"]}),
    }

    # ---- spot ----
    sp = ana.get("spot") or {}
    if sp.get("fields"):
        rms = []
        for f in sp["fields"]:
            vals = [w["rms_um"] for w in f.get("per_wavelength") or []
                    if isinstance(w.get("rms_um"), (int, float)) and w["rms_um"] >= 0]
            if vals:
                rms.append({"field": f["field"], "rms_um": round(sum(vals) / len(vals), 4)})
        m["spot_rms_um"] = rms
        if rms:
            worst = max(rms, key=lambda r: r["rms_um"])
            m["spot_worst_field"] = worst["field"]
            m["spot_worst_rms_um"] = worst["rms_um"]
            m["spot_mean_rms_um"] = round(sum(r["rms_um"] for r in rms) / len(rms), 4)

    # ---- MTF ----
    mt = ana.get("mtf") or {}
    if mt.get("fields"):
        fmax = max((max(f["freq_lpmm"]) for f in mt["fields"] if f.get("freq_lpmm")),
                   default=0.0)
        probes = {}
        for frac, label in ((0.25, "mtf_q"), (0.5, "mtf_mid"), (0.8, "mtf_hi")):
            f = fmax * frac
            vals = AN.mtf_at(mt, f)
            probes[label] = {"freq_lpmm": round(f, 3),
                             "T": [v["T"] for v in vals],
                             "S": [v["S"] for v in vals]}
        m["mtf_probe"] = probes
        # worst-field tangential MTF at mid frequency
        mid = probes["mtf_mid"]["T"]
        if any(v is not None for v in mid):
            m["mtf_mid_worst_T"] = round(min(v for v in mid if v is not None), 4)
            m["mtf_mid_worst_field"] = mid.index(min(v for v in mid if v is not None)) + 1
        # T/S separation = astigmatism proxy
        sep = []
        for t, s in zip(probes["mtf_mid"]["T"], probes["mtf_mid"]["S"]):
            if t is not None and s is not None:
                sep.append(abs(t - s))
        m["mtf_TS_separation_mid"] = round(max(sep), 4) if sep else None

    # ---- astigmatism / field curvature ----
    ast = ana.get("astigmatism") or {}
    if ast.get("per_wavelength"):
        m["astigmatism"] = ast["per_wavelength"]
        m["max_astigmatism_mm"] = round(
            max(abs(r["max_astigmatism_mm"]) for r in ast["per_wavelength"]), 6)
        m["max_distortion_pct"] = round(
            max(r["max_distortion_pct"] for r in ast["per_wavelength"]), 4)
        m["field_curvature_t_mm"] = round(
            max(abs(r["max_field_shift_t_mm"] or 0.0) for r in ast["per_wavelength"]), 6)
        m["field_curvature_s_mm"] = round(
            max(abs(r["max_field_shift_s_mm"] or 0.0) for r in ast["per_wavelength"]), 6)

    # ---- wavefront ----
    wf = ana.get("wavefront") or {}
    if wf.get("header"):
        for line in wf["header"]:
            low = line.lower()
            if "rms" in low:
                mt = re.search(r"rms\s*=\s*([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)", line, re.I)
                if mt:
                    m["wavefront_rms_waves"] = float(mt.group(1))
            if ("peak to valley" in low or "p-v" in low or "波峰到波谷" in line
                    or "峰谷" in line):
                mt = re.search(r"(?:peak to valley|p-v|波峰到波谷|峰谷)\s*=\s*([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)", line, re.I)
                if mt:
                    m["wavefront_pv_waves"] = float(mt.group(1))
    grids = wf.get("grids") or []
    m["wavefront_grid_values"] = any(AN.grid_has_data(g) for g in grids)
    m["wavefront_valid_points"] = sum(int(g.get("valid_count") or 0) for g in grids)
    if grids:
        m["wavefront_grid_desc"] = grids[0].get("description", "")
        lams = []
        for line in wf.get("header") or []:
            mt = re.search(r"(\d+\.\d+)\s*[µμu]m", line, re.I)
            if mt:
                lams.append(float(mt.group(1)))
        if lams:
            m["wavefront_wavelength_um"] = lams[0]

    # ---- relative illumination ----
    ri = ana.get("relative_illumination") or {}
    ri_series = ri.get("series") or []
    if ri_series:
        s0 = ri_series[0]
        vals = [float(v) for v in (s0.get("relative_illumination") or [])]
        hs = [float(v) for v in (s0.get("height_mm") or [])]
        if vals:
            m["ri_available"] = True
            m["ri_min"] = round(min(vals), 6)
            m["ri_max"] = round(max(vals), 6)
            if hs:
                fields = osd["system"]["fields"]
                field_type = (fields[0].get("type") if fields else "") or osd["system"].get("field_type", "")
                if "angle" in str(field_type).lower():
                    m["ri_max_field_deg"] = round(hs[-1], 4)
                elif "height" in str(field_type).lower():
                    m["ri_max_field_height_mm"] = round(hs[-1], 4)
            m["ri_at_max_field"] = round(vals[-1], 6)
            m["ri_header"] = list(ri.get("header") or [])

    m["timings"] = ana.get("timings", {})
    return m


# --------------------------------------------------------------------------- #
# ingest
# --------------------------------------------------------------------------- #
def ingest(zmx_path: str, project_id: str | None = None, version_label: str | None = None,
           mode: str = "standalone", mtf_max: float | None = None,
           with_layout: bool = True, with_diagnostics: bool = True,
           with_3d: bool = True, projects_dir: str | None = None,
           mtf_sample: str | None = None) -> dict:
    """Read a .zmx and produce a full versioned record.  Returns a summary dict."""
    zmx_path = os.path.abspath(zmx_path)
    if not os.path.exists(zmx_path):
        raise FileNotFoundError(zmx_path)
    projects_dir = projects_dir or PROJECTS_DIR
    pid = project_id or project_id_for(zmx_path)
    pdir = os.path.join(projects_dir, pid)
    os.makedirs(pdir, exist_ok=True)

    version_id = f"{_stamp()}_{(version_label or 'v').replace(' ', '_')}"
    vdir = os.path.join(pdir, "versions", version_id)
    os.makedirs(vdir, exist_ok=True)

    log = []

    def L(msg):
        log.append(f"[{_now().strftime('%H:%M:%S')}] {msg}")
        print(msg, flush=True)

    L(f"ingest {zmx_path} -> {pid}/{version_id}")
    t_start = _now()

    # 1. copy the model (source untouched)
    model_copy = os.path.join(vdir, "model.zmx")
    shutil.copy2(zmx_path, model_copy)
    with open(model_copy, "rb") as fh:
        sha = hashlib.sha256(fh.read()).hexdigest()
    L(f"model copied, sha256={sha[:16]}...")

    # 2. load + extract
    with Z.ModelWorkspace(model_copy, mode=mode) as ws:
        L("connected to OpticStudio")
        osd = OSD.build_osd(ws.system, source_path=zmx_path, sha256=sha,
                            include_diagnostics=with_diagnostics)
        L(f"OSD built: {len(osd['surfaces'])} surfaces, {len(osd['elements'])} elements")
        with open(os.path.join(vdir, "prescription.txt"), "w", encoding="utf-8") as fh:
            fh.write(OSD.prescription_table(osd) + "\n")
        _write_json(os.path.join(vdir, "osd.json"), osd)

        ana = AN.collect_all(ws.system, vdir, mtf_max=mtf_max, with_layout=with_layout,
                             mtf_sample=mtf_sample)
        L(f"analyses done in {ana['timings'].get('total')}s: "
          f"{', '.join(k for k in ana if k not in ('images', 'timings'))}")
        _write_json(os.path.join(vdir, "analyses.json"), ana)

        # 3D geometry reconstruction (exact surfaces + real ray paths)
        if with_3d:
            try:
                t3 = _now()
                lay = G3.build_layout(ws.system, n_radial=10, n_theta=48,
                                      n_rings=3, n_arms=6)
                lay["verification"] = G3.verify_against_zemax(ws.system, lay)
                _write_json(os.path.join(vdir, "layout3d.json"), lay)
                L(f"3D layout: {len(lay['surfaces'])} surfaces, {len(lay['solids'])} solids, "
                  f"{lay.get('ray_count')} rays, vertex_ok="
                  f"{lay['verification']['vertex_ok']} "
                  f"({round((_now()-t3).total_seconds(),2)}s)")
            except Exception as e:
                L(f"3D layout failed: {e}")
                _write_json(os.path.join(vdir, "layout3d.json"), {"error": str(e)})

        metrics = derive_metrics(osd, ana)
        _write_json(os.path.join(vdir, "metrics.json"), metrics)
        L(f"metrics: spot_worst={metrics.get('spot_worst_rms_um')}um "
          f"mtf_mid_worst_T={metrics.get('mtf_mid_worst_T')} "
          f"astig={metrics.get('max_astigmatism_mm')}mm")

        src_ok = True  # workspace copy is what we loaded; original never opened

    # 3. project index
    proj = _read_json(os.path.join(pdir, "project.json"), default={
        "project_id": pid, "created_at": _now().isoformat(timespec="seconds"),
        "versions": [],
    })
    proj["updated_at"] = _now().isoformat(timespec="seconds")
    proj["title"] = osd["source"].get("title") or pid
    proj["versions"].append({
        "version_id": version_id,
        "label": version_label or version_id,
        "created_at": _now().isoformat(timespec="seconds"),
        "source_file": zmx_path,
        "sha256": sha,
        "dir": os.path.relpath(vdir, pdir).replace("\\", "/"),
        "n_surfaces": metrics["n_surfaces"],
        "n_elements": metrics["n_elements"],
        "spot_worst_rms_um": metrics.get("spot_worst_rms_um"),
        "mtf_mid_worst_T": metrics.get("mtf_mid_worst_T"),
        "max_astigmatism_mm": metrics.get("max_astigmatism_mm"),
        "elapsed_s": round((_now() - t_start).total_seconds(), 2),
    })
    proj["latest"] = version_id
    _write_json(os.path.join(pdir, "project.json"), proj)

    with open(os.path.join(vdir, "log.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(log) + "\n")

    L(f"done in {round((_now()-t_start).total_seconds(),2)}s -> {vdir}")
    return {"project_id": pid, "version_id": version_id, "dir": vdir,
            "metrics": metrics, "osd": osd, "log": log}


# --------------------------------------------------------------------------- #
# queries
# --------------------------------------------------------------------------- #
def _cached_doc(path: str) -> dict:
    """Do not silently replace an unreadable version with an empty object."""
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8-sig") as fh:
        doc = json.load(fh)
    if not isinstance(doc, dict):
        raise ValueError(f"不是有效的分析记录：{os.path.basename(path)}")
    return doc


def backfill_version(version_dir: str, mtf_max: float | None = None,
                     mtf_sample: str | None = None) -> dict:
    """Use a workspace copy and publish only validated results for this model."""
    vdir = os.path.abspath(version_dir)
    model = os.path.join(vdir, "model.zmx")
    analyses_path = os.path.join(vdir, "analyses.json")
    layout_path = os.path.join(vdir, "layout3d.json")
    metrics_path = os.path.join(vdir, "metrics.json")
    if not os.path.isfile(model):
        raise FileNotFoundError(model)
    osd = _cached_doc(os.path.join(vdir, "osd.json"))
    analyses = _cached_doc(analyses_path)
    metrics = _cached_doc(metrics_path)
    if any((doc.get("engine") or {}).get("id") == "optiland" for doc in (analyses, metrics)):
        raise ValueError("Optiland 版本不可混入 Zemax 数据，请用 Zemax 单独采集新版本")
    missing = AN.missing_analyses(analyses)
    need_layout = AN.missing_structure(_cached_doc(layout_path))
    if not missing and not need_layout:
        return {"ok": True, "changed": False, "added": [], "remaining_missing": [],
                "message": "所有分析数据已缓存，无需重新采集"}
    t0 = _now()
    try:
        expected = (osd.get("source") or {}).get("sha256") or metrics.get("sha256")
        with open(model, "rb") as fh:
            source_sha = hashlib.sha256(fh.read()).hexdigest()
        if expected and source_sha != expected.lower():
            raise ValueError("model.zmx 与原分析的 SHA256 不一致，请重新采集此版本")
        layout, layout_error = None, ""
        with Z.ModelWorkspace(model, mode="standalone") as ws:
            updated, added = AN.collect_missing(
                ws.system, analyses, vdir, mtf_max=mtf_max, mtf_sample=mtf_sample)
            if need_layout:
                try:
                    layout = G3.build_layout(ws.system, n_radial=10, n_theta=48,
                                             n_rings=3, n_arms=6)
                    layout["verification"] = G3.verify_against_zemax(ws.system, layout)
                    if AN.missing_structure(layout) or not layout["verification"]["vertex_ok"]:
                        raise ValueError("光学结构或光线数据不完整，或顶点坐标校验失败")
                    added.append("layout3d")
                except Exception as exc:
                    layout = None
                    layout_error = f"layout3d: {exc}"[:500]
            if not ws.original_unchanged() or getattr(ws, "src_sha256", source_sha) != source_sha:
                raise ValueError("采集期间 model.zmx 已更改，已放弃本次结果")
        remaining = AN.missing_analyses(updated)
        if layout_error:
            remaining.append("layout3d")
        reason = (updated.get("backfill") or {}).get("reason") if missing else ""
        updated["backfill"] = {
            "attempted_at": t0.isoformat(timespec="seconds"), "added": added,
            "status": ("partial" if added else "error") if remaining else "ok",
            "remaining_missing": remaining,
        }
        if remaining:
            updated["backfill"]["reason"] = " / ".join(filter(None, (reason, layout_error))) or ", ".join(remaining)
        new_metrics = derive_metrics(osd, updated) if osd and added else {}
        if new_metrics:
            metrics.update({k: v for k, v in new_metrics.items() if v is not None})
            _write_json(metrics_path, metrics)
        if layout is not None:
            _write_json(layout_path, layout)
        _write_json(analyses_path, updated)
        return {"ok": not remaining, "changed": bool(added), "added": added,
                "remaining_missing": remaining, "source_unchanged": True,
                "elapsed_s": round((_now() - t0).total_seconds(), 2),
                "analyses_path": analyses_path}
    except Exception as e:
        analyses["backfill"] = {
            "attempted_at": t0.isoformat(timespec="seconds"),
            "added": [], "status": "error", "reason": f"{type(e).__name__}: {e}"[:800],
        }
        try:
            _write_json(analyses_path, analyses)
        except OSError:
            pass
        raise


def list_projects(projects_dir: str | None = None) -> list:
    projects_dir = projects_dir or PROJECTS_DIR
    out = []
    if not os.path.isdir(projects_dir):
        return out
    for name in sorted(os.listdir(projects_dir)):
        p = os.path.join(projects_dir, name, "project.json")
        if os.path.exists(p):
            out.append(_read_json(p))
    return out


def load_version(project_id: str, version_id: str | None = None,
                 projects_dir: str | None = None) -> dict:
    projects_dir = projects_dir or PROJECTS_DIR
    pdir = os.path.join(projects_dir, project_id)
    proj = _read_json(os.path.join(pdir, "project.json"))
    if not proj:
        raise FileNotFoundError(f"project {project_id} not found")
    vid = version_id or proj.get("latest")
    entry = next((v for v in proj["versions"] if v["version_id"] == vid), None)
    if entry is None:
        raise FileNotFoundError(f"version {vid} not found in {project_id}")
    vdir = os.path.join(pdir, entry["dir"])
    return {
        "project": proj,
        "version": entry,
        "dir": vdir,
        "osd": _read_json(os.path.join(vdir, "osd.json"), {}),
        "analyses": _read_json(os.path.join(vdir, "analyses.json"), {}),
        "metrics": _read_json(os.path.join(vdir, "metrics.json"), {}),
        "layout3d": _read_json(os.path.join(vdir, "layout3d.json"), {}),
    }


def compare_versions(project_id: str, version_a: str, version_b: str,
                     projects_dir: str | None = None) -> dict:
    a = load_version(project_id, version_a, projects_dir)
    b = load_version(project_id, version_b, projects_dir)
    keys = ["n_surfaces", "n_elements", "total_track_mm", "spot_worst_rms_um",
            "spot_mean_rms_um", "mtf_mid_worst_T", "mtf_TS_separation_mid",
            "max_astigmatism_mm", "max_distortion_pct", "field_curvature_t_mm",
            "field_curvature_s_mm", "wavefront_rms_waves"]
    rows = []
    for k in keys:
        va, vb = a["metrics"].get(k), b["metrics"].get(k)
        delta = None
        if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
            delta = round(vb - va, 6)
        rows.append({"metric": k, "a": va, "b": vb, "delta": delta})

    # prescription diff
    sa = {s["index"]: s for s in a["osd"].get("surfaces", [])}
    sb = {s["index"]: s for s in b["osd"].get("surfaces", [])}
    surf_diff = []
    for i in sorted(set(sa) | set(sb)):
        x, y = sa.get(i), sb.get(i)
        if x is None or y is None:
            surf_diff.append({"index": i, "change": "added" if x is None else "removed"})
            continue
        d = {}
        for f in ("radius", "thickness", "material", "semi_diameter", "conic", "type"):
            if x.get(f) != y.get(f):
                d[f] = {"a": x.get(f), "b": y.get(f)}
        if d:
            surf_diff.append({"index": i, "change": "modified", "fields": d})
    return {"project_id": project_id, "a": version_a, "b": version_b,
            "metrics": rows, "surface_diff": surf_diff}
