# -*- coding: utf-8 -*-
"""Aberration diagnosis from measured Zemax data.

The diagnosis is a *ranking*, not a verdict: it says which aberration the data
points at, how confident that is, and which numbers support it.  Every claim
carries the measurement that produced it.

Evidence model
--------------
Each candidate aberration is scored from one or more **signatures**, each of
which is a number computed from the data plus a rule for turning it into a
0..1 confidence contribution.  The signatures are documented in
``skill/optical-design-copilot/references/aberration-signatures.md``.

Nothing here is a textbook formula applied blindly -- the thresholds are
engineering judgements and are labelled as such in the output.
"""
from __future__ import annotations

import datetime
import math

from . import measure as M


def _f(x, d=0.0):
    try:
        v = float(x)
        return d if (v != v or v in (float("inf"), float("-inf"))) else v
    except Exception:
        return d


def _clamp01(x):
    return max(0.0, min(1.0, x))


# --------------------------------------------------------------------------- #
# signature extraction
# --------------------------------------------------------------------------- #
def _mtf_ts_separation(analyses: dict) -> dict:
    """Mean |T - S| MTF across fields, normalised by the on-axis T value.

    Astigmatism separates the tangential and sagittal MTF curves.  On-axis the
    two must be identical for any rotationally symmetric system, so any on-axis
    separation indicates a non-symmetric model (decentre/tilt) rather than
    astigmatism.
    """
    mt = analyses.get("mtf") or {}
    fields = mt.get("fields") or []
    if len(fields) < 2:
        return {"value": None, "per_field": []}
    per_field = []
    for f in fields:
        t, s = f.get("T") or [], f.get("S") or []
        n = min(len(t), len(s))
        if n == 0:
            continue
        # use the mid-band, where the difference is most visible
        lo, hi = int(n * 0.2), int(n * 0.8)
        diffs = [abs(_f(t[i]) - _f(s[i])) for i in range(lo, hi)]
        per_field.append({
            "description": f.get("description", ""),
            "mean_separation": sum(diffs) / len(diffs) if diffs else 0.0,
            "max_separation": max(diffs) if diffs else 0.0,
        })
    if not per_field:
        return {"value": None, "per_field": []}
    # edge field separation is the astigmatism indicator
    edge = per_field[-1]["mean_separation"]
    axis = per_field[0]["mean_separation"]
    return {"value": edge, "axis_value": axis, "per_field": per_field}


def _fcd_split(analyses: dict) -> dict:
    """T vs S focus-shift split at the edge field, per wavelength."""
    ast = (analyses.get("astigmatism") or {}).get("per_wavelength") or []
    if not ast:
        return {"value": None, "rows": []}
    rows = []
    for r in ast:
        t = _f(r.get("max_field_shift_t_mm"))
        s = _f(r.get("max_field_shift_s_mm"))
        rows.append({
            "wavelength": r.get("series", ""),
            "t_shift_mm": t,
            "s_shift_mm": s,
            "split_mm": t - s,
            "astig_mm": _f(r.get("max_astigmatism_mm")),
            "height_mm": _f(r.get("at_height_mm")),
        })
    worst = max(rows, key=lambda r: abs(r["astig_mm"]))
    return {"value": worst["astig_mm"], "worst": worst, "rows": rows}


def _field_curvature(analyses: dict) -> dict:
    """How much the T and S focus shift together across the field."""
    ast = (analyses.get("astigmatism") or {}).get("per_wavelength") or []
    if not ast:
        return {"value": None}
    # mean of |T| and |S| edge shifts = overall field curvature
    vals = []
    for r in ast:
        t = _f(r.get("max_field_shift_t_mm"))
        s = _f(r.get("max_field_shift_s_mm"))
        vals.append((t + s) / 2.0)
    mean_shift = sum(vals) / len(vals)
    spread = max(vals) - min(vals)
    return {"value": mean_shift, "wavelength_spread_mm": spread}


def _spot_vs_field(analyses: dict) -> dict:
    """Spot RMS growth with field: linear -> coma, quadratic -> astigmatism."""
    sp = analyses.get("spot") or {}
    fields = sp.get("fields") or []
    if len(fields) < 3:
        return {"value": None}
    rms = []
    for f in fields:
        vals = [_f(w.get("rms_um")) for w in f.get("per_wavelength") or []]
        vals = [v for v in vals if v > 0]
        rms.append(sum(vals) / len(vals) if vals else 0.0)
    axis = rms[0] if rms else 0.0
    edge = rms[-1] if rms else 0.0
    # ratio of the growth: if the edge is much larger than the axis, the
    # aberration is field dependent
    growth = (edge / axis) if axis > 1e-9 else None
    return {"axis_um": axis, "edge_um": edge, "growth_ratio": growth, "per_field": rms}


def _chromatic_spread(analyses: dict) -> dict:
    """Spread of spot RMS across wavelengths, relative to the mean."""
    sp = analyses.get("spot") or {}
    fields = sp.get("fields") or []
    if not fields:
        return {"value": None}
    spreads = []
    for f in fields:
        vals = [_f(w.get("rms_um")) for w in f.get("per_wavelength") or []]
        vals = [v for v in vals if v > 0]
        if len(vals) < 2:
            continue
        mean = sum(vals) / len(vals)
        spreads.append((max(vals) - min(vals)) / mean if mean > 1e-9 else 0.0)
    if not spreads:
        return {"value": None}
    return {"value": max(spreads), "per_field": spreads}


def _ray_fan_asymmetry(analyses: dict) -> dict:
    """Odd vs even symmetry of the ray fan at the on-axis field.

    For the axial field, a purely spherical system gives an odd function of the
    pupil coordinate (f(-p) = -f(p)).  Coma adds an even component.  We measure
    the even part as a fraction of the odd part.
    """
    rf = analyses.get("ray_fan") or {}
    series = rf.get("series") or []
    if not series:
        return {"value": None}
    # first series is the tangential fan of field 1 (axial)
    s0 = series[0]
    pupil = s0.get("pupil") or []
    cols = s0.get("columns") or []
    if not pupil or not cols:
        return {"value": None}
    y = cols[0]
    n = min(len(pupil), len(y))
    if n < 5:
        return {"value": None}
    # sample symmetric pupil pairs
    even_energy = 0.0
    odd_energy = 0.0
    for i in range(n):
        p = _f(pupil[i])
        j = None
        for k in range(n):
            if abs(_f(pupil[k]) + p) < 1e-6:
                j = k
                break
        if j is None:
            continue
        a, b = _f(y[i]), _f(y[j])
        even_energy += abs(a + b)
        odd_energy += abs(a - b)
    ratio = even_energy / odd_energy if odd_energy > 1e-9 else None
    return {"value": ratio, "even_energy": even_energy, "odd_energy": odd_energy}


def _distortion(metrics: dict) -> dict:
    d = metrics.get("max_distortion_pct")
    return {"value": _f(d) if d is not None else None}


# --------------------------------------------------------------------------- #
# scoring
# --------------------------------------------------------------------------- #
def _score_astigmatism(sigs: dict) -> tuple[float, list]:
    ev = []
    conf = 0.0
    ts = sigs.get("mtf_ts")
    if ts.get("value") is not None:
        v = ts["value"]
        # T/S MTF separation > 0.05 is clearly visible; > 0.15 is severe
        c = _clamp01((v - 0.02) / 0.13)
        conf = max(conf, c)
        ev.append({"signature": "MTF T/S 分离（边缘视场）", "value": round(v, 4),
                   "unit": "MTF", "contribution": round(c, 2),
                   "note": "T 与 S 曲线分离是像散的直接表现"})
    fcd = sigs.get("fcd")
    if fcd.get("value") is not None:
        v = abs(fcd["value"])
        h = fcd["worst"]["height_mm"] if fcd.get("worst") else 0.0
        # astigmatism of >0.05 mm at the edge field is significant
        c = _clamp01((v - 0.01) / 0.5)
        conf = max(conf, c)
        ev.append({"signature": "T/S 焦移差（边缘视场）", "value": round(v, 6),
                   "unit": "mm", "at_height_mm": h, "contribution": round(c, 2),
                   "note": "像散 = |T 焦移 − S 焦移|"})
    return conf, ev


def _score_field_curvature(sigs: dict) -> tuple[float, list]:
    ev = []
    conf = 0.0
    fc = sigs.get("field_curvature")
    if fc.get("value") is not None:
        v = abs(fc["value"])
        c = _clamp01((v - 0.02) / 0.8)
        conf = max(conf, c)
        ev.append({"signature": "边缘视场平均焦移", "value": round(v, 6),
                   "unit": "mm", "contribution": round(c, 2),
                   "note": "T 与 S 同向弯曲即为场曲"})
    return conf, ev


def _score_coma(sigs: dict) -> tuple[float, list]:
    ev = []
    conf = 0.0
    sp = sigs.get("spot")
    if sp.get("growth_ratio") is not None:
        g = sp["growth_ratio"]
        # spot growing roughly linearly with field points at coma
        c = _clamp01((g - 1.3) / 3.0)
        conf = max(conf, c * 0.8)
        ev.append({"signature": "点列图随视场增长率", "value": round(g, 3),
                   "unit": "×", "contribution": round(c * 0.8, 2),
                   "note": "线性增长指向彗差，平方增长指向像散"})
    rf = sigs.get("ray_fan")
    if rf.get("value") is not None:
        v = rf["value"]
        c = _clamp01((v - 0.1) / 0.6)
        conf = max(conf, c * 0.6)
        ev.append({"signature": "轴上光线扇形图偶对称分量", "value": round(v, 4),
                   "unit": "ratio", "contribution": round(c * 0.6, 2),
                   "note": "偶对称分量来自彗差"})
    return conf, ev


def _score_spherical(sigs: dict) -> tuple[float, list]:
    """Spherical aberration needs a *large axial spot AND little field growth*.

    A big on-axis spot on its own is not evidence of spherical aberration -- it
    could be axial colour, a defocus, or simply a system that is not optimised.
    The distinguishing feature is that spherical aberration is **field
    independent**: the axial spot is bad but the off-axis spot is not much
    worse.  We therefore require both conditions and take the *product*, so a
    system with a large axial spot that also degrades badly off axis does not
    score high here.
    """
    ev = []
    conf = 0.0
    sp = sigs.get("spot")
    axis = sp.get("axis_um")
    growth = sp.get("growth_ratio")
    if axis is not None:
        # how far the axial spot is above a "diffraction-ish" floor
        axial_severity = _clamp01((axis - 2.0) / 40.0)
        # field independence: growth ~1 means the axis is as bad as the edge
        independence = _clamp01((2.0 - (growth if growth is not None else 2.0)) / 1.0)
        c = axial_severity * independence
        conf = max(conf, c)
        ev.append({
            "signature": "轴上 RMS 光斑 × 视场无关性",
            "value": round(axis, 4), "unit": "µm",
            "axis_severity": round(axial_severity, 2),
            "field_independence": round(independence, 2),
            "growth_ratio": round(growth, 3) if growth is not None else None,
            "contribution": round(c, 2),
            "note": "球差与视场无关：轴上差而轴外不明显更差，才指向球差",
        })
    # chromatic contamination: if the axial spot varies a lot with wavelength,
    # the axial error is at least partly axial colour, not pure spherical
    ch = sigs.get("chromatic")
    if ch.get("value") is not None and conf > 0:
        chroma = _clamp01(ch["value"])
        conf = conf * (1.0 - 0.5 * chroma)
        ev.append({
            "signature": "轴向色差对球差判定的折扣",
            "value": round(ch["value"], 4), "unit": "ratio",
            "contribution": round(-0.5 * chroma, 2),
            "note": "轴上光斑随波长变化大时，轴上误差含色差成分，球差置信度下调",
        })
    return conf, ev


def _score_chromatic(sigs: dict) -> tuple[float, list]:
    ev = []
    conf = 0.0
    ch = sigs.get("chromatic")
    if ch.get("value") is not None:
        v = ch["value"]
        c = _clamp01((v - 0.15) / 0.85)
        conf = max(conf, c)
        ev.append({"signature": "点列图 RMS 的波长相对离散", "value": round(v, 4),
                   "unit": "ratio", "contribution": round(c, 2),
                   "note": "各波长光斑差异大 → 色差显著"})
    return conf, ev


def _score_distortion(sigs: dict) -> tuple[float, list]:
    ev = []
    conf = 0.0
    d = sigs.get("distortion")
    if d.get("value") is not None:
        v = abs(d["value"])
        c = _clamp01((v - 0.1) / 3.0)
        conf = max(conf, c)
        ev.append({"signature": "最大畸变", "value": round(v, 6),
                   "unit": "%", "contribution": round(c, 2),
                   "note": "畸变不影响锐度，只影响位置精度"})
    return conf, ev


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #
ABERRATION_CN = {
    "astigmatism": "像散",
    "field_curvature": "场曲",
    "coma": "彗差",
    "spherical": "球差",
    "chromatic": "色差",
    "distortion": "畸变",
}

REMEDY = {
    "astigmatism": "把光阑移近透镜组（像散 ∝ 主光线高度²），或在光阑附近加正透镜；"
                   "同时用分离正负透镜控制 Petzval 和。",
    "field_curvature": "增加负光焦度元件、用高折射率玻璃做正透镜，或在像面前加平场片。",
    "coma": "优化光阑位置（彗差对光阑位置极敏感）、透镜弯曲（bending）、采用对称结构。",
    "spherical": "分裂透镜、增加弯月形正透镜、使用非球面、优化玻璃配对。",
    "chromatic": "消色差双胶合（冕牌+火石）；复消色差需引入异常部分色散玻璃（CaF₂、S-FPL53）。",
    "distortion": "把光阑移近透镜组，或采用更对称的结构。",
}


def diagnose(osd: dict, analyses: dict, metrics: dict) -> dict:
    """Rank the aberrations the data points at."""
    sigs = {
        "mtf_ts": _mtf_ts_separation(analyses),
        "fcd": _fcd_split(analyses),
        "field_curvature": _field_curvature(analyses),
        "spot": _spot_vs_field(analyses),
        "chromatic": _chromatic_spread(analyses),
        "ray_fan": _ray_fan_asymmetry(analyses),
        "distortion": _distortion(metrics),
    }

    scorers = {
        "astigmatism": _score_astigmatism,
        "field_curvature": _score_field_curvature,
        "coma": _score_coma,
        "spherical": _score_spherical,
        "chromatic": _score_chromatic,
        "distortion": _score_distortion,
    }

    ranked = []
    for key, fn in scorers.items():
        conf, ev = fn(sigs)
        ranked.append({
            "aberration": key,
            "name_cn": ABERRATION_CN[key],
            "confidence": round(conf, 3),
            "confidence_label": ("高" if conf >= 0.6 else
                                 "中" if conf >= 0.3 else "低"),
            "evidence": ev,
            "remedy": REMEDY[key],
        })
    ranked.sort(key=lambda r: -r["confidence"])

    primary = ranked[0] if ranked and ranked[0]["confidence"] >= 0.25 else None
    secondary = [r for r in ranked[1:] if r["confidence"] >= 0.25]

    return {
        "schema_version": "1.0",
        "generated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "primary": primary,
        "secondary": secondary,
        "ranked": ranked,
        "signatures": {
            "mtf_ts_separation": sigs["mtf_ts"],
            "fcd_split": sigs["fcd"],
            "field_curvature": sigs["field_curvature"],
            "spot_vs_field": sigs["spot"],
            "chromatic_spread": sigs["chromatic"],
            "ray_fan_asymmetry": sigs["ray_fan"],
            "distortion": sigs["distortion"],
        },
        "note": ("置信度由数据特征强度计算，阈值属工程经验（inference），"
                 "不是教科书判据。主导像差为空表示数据不足以判定。"),
        "provenance": {
            "model_sha256": (osd.get("source") or {}).get("sha256"),
            "source_file": (osd.get("source") or {}).get("file"),
        },
    }


def format_text(dg: dict) -> str:
    lines = []
    lines.append("=" * 72)
    lines.append("像差诊断")
    lines.append("=" * 72)
    p = dg.get("primary")
    if p:
        lines.append(f"主导像差：{p['name_cn']}（置信度 {p['confidence_label']} "
                     f"{p['confidence']:.2f}）")
    else:
        lines.append("主导像差：数据不足以判定")
    lines.append("")
    lines.append("排序：")
    for i, r in enumerate(dg.get("ranked", []), 1):
        bar = "█" * int(round(r["confidence"] * 20))
        lines.append(f"  {i}. {r['name_cn']:<6} {r['confidence']:.2f} {bar}")
    lines.append("")
    if p:
        lines.append("-" * 72)
        lines.append(f"{p['name_cn']} 的支撑证据：")
        for e in p["evidence"]:
            lines.append(f"  · {e['signature']}: {e['value']} {e.get('unit','')}"
                         f"（贡献 {e['contribution']}）")
            if e.get("note"):
                lines.append(f"      {e['note']}")
        lines.append("")
        lines.append(f"建议：{p['remedy']}")
    if dg.get("secondary"):
        lines.append("")
        lines.append("次要像差：" + "、".join(
            f"{r['name_cn']}({r['confidence']:.2f})" for r in dg["secondary"]))
    lines.append("")
    lines.append(dg.get("note", ""))
    return "\n".join(lines)
