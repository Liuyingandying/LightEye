# -*- coding: utf-8 -*-
"""Phase 4-R1 独立测量汇总 + 几何/约束门禁 + Bundle 归档。"""
from __future__ import annotations

import hashlib
import math
import json
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
R1 = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_R1"
OUT = ROOT / "docs" / "evidence" / "P4_R1"
MODELS = {"seed": "P4R1_seed", "A": "P4R1_A", "B": "P4R1_B"}


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def latest(project: str) -> Path:
    return sorted((R1 / "measurements" / project / "versions").glob("*"))[-1]


def sag(radius: float, sd: float):
    """带符号矢高：z(r) = R - sign(R)*sqrt(R^2 - r^2)。"""
    if radius is None or radius == 0 or radius == float("inf"):
        return 0.0
    if abs(radius) < sd:
        return None
    return radius - math.copysign((radius * radius - sd * sd) ** 0.5, radius)


def edge_thickness(element: dict, surfaces: dict) -> dict:
    s1 = surfaces.get(element["first_surface"], {})
    s2 = surfaces.get(element["last_surface"], {})
    sd = max(float(s1.get("semi_diameter") or 0), float(s2.get("semi_diameter") or 0),
             float(element.get("semi_diameter") or 0))
    g1 = sag(s1.get("radius"), sd)
    g2 = sag(s2.get("radius"), sd)
    ct = float(element.get("thickness") or 0)
    if g1 is None or g2 is None:
        return {"sd_mm": sd, "ct_mm": ct, "et_mm": None,
                "note": "semi-diameter exceeds |R| (invalid geometry)"}
    return {"sd_mm": round(sd, 3), "ct_mm": round(ct, 4),
            "et_mm": round(ct + g2 - g1, 4)}


def mtf_worst(vdir: Path, component: str):
    a = json.loads((vdir / "analyses.json").read_text(encoding="utf-8"))
    worst = None
    for f in (a.get("mtf") or {}).get("fields") or []:
        pairs = [(fq, t) for fq, t in zip(f.get("freq_lpmm") or [],
                                         f.get(component) or []) if fq >= 50]
        if not pairs:
            continue
        fq, t = min(pairs, key=lambda x: x[0])
        if worst is None or t < worst[1]:
            worst = (fq, t, f.get("description"))
    return ({"freq_lpmm": worst[0], "T_or_S": worst[1], "field": worst[2]}
            if worst else {"unknown": True})


def summarize(name: str) -> dict:
    vdir = latest(MODELS[name])
    m = json.loads((vdir / "metrics.json").read_text(encoding="utf-8"))
    osd = json.loads((vdir / "osd.json").read_text(encoding="utf-8"))
    fo = m.get("first_order") or {}
    astig = m.get("astigmatism") or []
    dist = [a.get("max_distortion_pct") for a in astig
            if a.get("max_distortion_pct") is not None]
    surfaces = {s["index"]: s for s in osd.get("surfaces") or []}
    edges = []
    for el in osd.get("elements") or []:
        e = edge_thickness(el, surfaces)
        e["material"] = el.get("material")
        e["first_surface"] = el["first_surface"]
        edges.append(e)
    et_min = min((e["et_mm"] for e in edges if e["et_mm"] is not None), default=None)
    mtfT = mtf_worst(vdir, "T")
    mtfS = mtf_worst(vdir, "S")
    metrics = {
        "efl_mm": fo.get("efl"), "working_fno": fo.get("working_fno"),
        "spot_worst_rms_um": m.get("spot_worst_rms_um"),
        "spot_mean_rms_um": m.get("spot_mean_rms_um"),
        "spot_per_field": m.get("spot_rms_um"),
        "mtf50_worst_T": mtfT, "mtf50_worst_S": mtfS,
        "distortion_pct": max(dist) if dist else None,
        "n_surfaces": m.get("n_surfaces"), "n_elements": m.get("n_elements"),
        "total_track_mm": m.get("total_track_mm"),
        "wavelengths_nm": m.get("wavelengths_nm"),
        "glasses": m.get("glasses"),
        "stop_surface": m.get("stop_surface"),
        "edge_thickness": edges, "edge_min_mm": et_min,
        "zemax_version": m.get("zemax_version"),
    }
    constraints = {
        "efl_ok": metrics["efl_mm"] is not None
        and abs(metrics["efl_mm"] - 50.0) <= 0.5,
        "fno_ok": metrics["working_fno"] is not None
        and abs(metrics["working_fno"] - 5.0) <= 0.1,
        "structure_ok": metrics["n_surfaces"] == 8 and metrics["n_elements"] == 3,
        "glasses_ok": sorted(metrics["glasses"] or []) == ["F2", "SK16"],
        "stop_ok": metrics["stop_surface"] == 4,
        "edge_ok": et_min is not None and et_min >= 0.5,
        "center_ok": all(e["ct_mm"] >= 0.7 for e in edges),
        "distortion_ok": metrics["distortion_pct"] is not None
        and metrics["distortion_pct"] <= 1.0,
        "ray_trace_ok": metrics["spot_worst_rms_um"] is not None
        and metrics["spot_worst_rms_um"] > 0,
        "mtf_target_0p2": (metrics["mtf50_worst_T"].get("T_or_S", 0) >= 0.2
                           if "T_or_S" in metrics["mtf50_worst_T"] else False),
    }
    unknown = ["chromatic_axial_color: 当前 Bundle 无逐波长第一阶量/焦移，UNKNOWN",
               "vignetting: OSD diagnostics 为空，未量化渐晕/截断，UNKNOWN"]
    return {
        "name": name, "project": MODELS[name], "version_dir": str(vdir),
        "model_sha256": m.get("sha256"), "metrics": metrics,
        "constraints": constraints,
        "valid": all(constraints[k] for k in (
            "efl_ok", "fno_ok", "structure_ok", "glasses_ok", "stop_ok",
            "edge_ok", "center_ok", "ray_trace_ok")),
        "unknown": unknown,
    }


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    results = {n: summarize(n) for n in ("seed", "A", "B")}

    # Bundle 归档（唯一命名，不覆盖）
    for name, item in results.items():
        src = Path(item["version_dir"])
        dst = R1 / "bundles" / name
        if dst.exists():
            raise FileExistsError(dst)
        shutil.copytree(src, dst)
        item["bundle_dir"] = str(dst)
        item["bundle_sha256"] = {
            f.name: sha(f) for f in sorted(dst.glob("*")) if f.is_file()}

    doc = {
        "schema": "oda.p4r1.measurements/1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "models": results,
        "measurement_config": {
            "tool": "core.cli ingest (OpticStudio 2024 R1)",
            "same_fields": [0, 14, 20], "same_wavelengths_nm": [480, 550, 650],
            "note": "三份处方使用同一 ingest 配置；MTF50 取 >=50 lp/mm 最低频点、全视场最差",
        },
    }
    (R1 / "measurements/summary.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / "measurements.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    for n, r in results.items():
        print(n, "valid=", r["valid"], "RMS=", r["metrics"]["spot_worst_rms_um"],
              "MTF50T=", r["metrics"]["mtf50_worst_T"],
              "et_min=", r["metrics"]["edge_min_mm"],
              "constraints=", {k: v for k, v in r["constraints"].items() if not v})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
