# -*- coding: utf-8 -*-
"""Contract-driven unified evaluation (Phase 1).

The evaluator no longer contains a Cooke-specific truth.  It receives the
project's Design Contract and evaluates only the targets that contract actually
states.  A candidate with no contract, or with required data missing, cannot
become ``PASS``:

* ``PASS``       — every required check passed and every required metric is
                   independently measured;
* ``FAIL``       — at least one required check failed;
* ``UNVERIFIED`` — no contract, no machine-checkable target, or required data
                   missing/incomparable.  Never treated as a pass.

Cross-engine metric statuses (VERIFIED / INCOMPARABLE / MISSING / FAILED) are
kept separate: an INCOMPARABLE metric can never satisfy a contract check.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime

from . import design_contract as DC

SCHEMA = "oda.evaluation_unified/2"
STATUSES = ("VERIFIED", "INCOMPARABLE", "MISSING", "FAILED")
CONTRACT_STATUSES = ("PASS", "FAIL", "UNVERIFIED")

# Pre-registered cross-engine tolerances (P4-R3 experiment); these are for
# *cross-engine comparability*, not for contract acceptance.
TOL = {"rms_rel_pct": 10.0, "distortion_abs_pct": 0.01,
       "efl_abs_mm": 0.01, "mtf50_rel_pct": 10.0}


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True,
                                     default=str).encode("utf-8")).hexdigest()


def _metric(value, status, source, note="", zemax=None, optiland=None):
    assert status in STATUSES
    return {"value": value, "status": status, "source": source, "note": note,
            "zemax": zemax, "optiland": optiland}


def _cell(contract: dict, key: str):
    cell = (contract.get("parameters") or {}).get(key)
    if isinstance(cell, dict) and cell.get("value") not in (None, "", []):
        return cell
    return None


def _num(contract: dict, key: str):
    cell = _cell(contract, key)
    if not cell:
        return None
    try:
        return float(cell.get("value"))
    except (TypeError, ValueError):
        return None


def _text(contract: dict, key: str) -> str:
    cell = _cell(contract, key)
    return str(cell.get("value") or "") if cell else ""


def _half_field_deg(contract: dict) -> tuple[float | None, str]:
    """Contract field angle → semi-field angle; (None, reason) if unknown."""
    deg = _num(contract, "field_deg")
    if deg is None:
        return None, ""
    mode = _text(contract, "field_mode").strip().lower()
    if mode not in ("full", "half", "diagonal"):
        return None, "field_mode 未确认（全/半/对角），不能比较视场"
    return (deg if mode == "half" else deg / 2.0), ""


def _check(key: str, label: str, measured, target, unit: str, op: str,
           status: str, detail: str, source: str = "contract") -> dict:
    assert status in CONTRACT_STATUSES
    return {"key": key, "label": label, "measured": measured, "target": target,
            "unit": unit, "operator": op, "status": status, "detail": detail,
            "source": source}


def _cmp(measured, target, op: str, *, rel: float | None = None,
         abs_tol: float | None = None):
    """(status, detail) for a scalar comparison, or UNVERIFIED if missing."""
    if measured is None:
        return "UNVERIFIED", "无独立实测值"
    try:
        m = float(measured)
        t = float(target)
    except (TypeError, ValueError):
        return "UNVERIFIED", "目标值不是数字"
    if op in ("~=", "=="):
        diff = abs(m - t)
        limit = abs_tol
        if limit is None and rel is not None:
            limit = abs(t) * rel
        if limit is None:
            limit = 1e-9
        return ("PASS" if diff <= limit else "FAIL",
                f"|{m:g} - {t:g}| = {diff:g}（允差 {limit:g}）")
    if op == "<=":
        return ("PASS" if m <= t else "FAIL", f"{m:g} <= {t:g}")
    if op == ">=":
        return ("PASS" if m >= t else "FAIL", f"{m:g} >= {t:g}")
    return "UNVERIFIED", f"未知比较符 {op}"


def _target_number(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    m = re.search(r"[-+]?\d+(?:\.\d+)?", str(value or ""))
    return float(m.group(0)) if m else None


def _target_op(text: str, default: str = ">=") -> str:
    t = str(text or "")
    if "≤" in t or "<=" in t or "不超过" in t or "不大于" in t:
        return "<="
    if "≥" in t or ">=" in t or "不低于" in t or "不小于" in t:
        return ">="
    return default


def _measure_for(key: str, z: dict):
    """Map a contract/acceptance key to one Zemax measurement."""
    if key in ("efl", "efl_mm"):
        return z.get("efl_mm"), "mm"
    if key in ("f_number", "fno", "working_fno"):
        return z.get("working_fno"), ""
    if key in ("na", "numeric_aperture"):
        return z.get("na"), ""
    if key in ("magnification", "pmag"):
        return z.get("magnification"), "×"
    if key in ("epd", "epd_mm", "enpd"):
        return z.get("enpd"), "mm"
    if key in ("rms", "spot", "spot_rms_max_um", "rms_worst_um"):
        return z.get("rms_worst_um"), "µm"
    if key in ("distortion", "distortion_max_pct", "distortion_pct"):
        return z.get("distortion_pct"), "%"
    if key in ("track", "track_max_mm", "total_track_mm"):
        return z.get("total_track_mm"), "mm"
    if key in ("elements", "element_count", "element_count_max", "n_elements"):
        return z.get("n_elements"), "片"
    if key in ("max_diameter", "max_diameter_mm"):
        return z.get("max_diameter_mm"), "mm"
    if key in ("mtf", "mtf_min"):
        return z.get("mtf_at_req_T_worst"), ""
    if key in ("wavelengths", "wavelengths_nm"):
        return z.get("wavelengths_nm"), "nm"
    if key in ("field", "field_deg"):
        return z.get("field_max_abs"), "°"
    if key in ("working_distance_mm", "working_distance", "wd"):
        return z.get("working_distance_mm"), "mm"
    if key in ("tube_lens_focal_mm", "tube_lens_focal"):
        return z.get("tube_lens_focal_mm"), "mm"
    if key in ("cover_glass_mm", "cover_glass"):
        return z.get("cover_glass_mm"), "mm"
    return None, ""


def _contract_checks(contract: dict | None, acceptance: dict | None,
                     z: dict, legacy_hard: dict | None) -> list[dict]:
    checks: list[dict] = []
    if not isinstance(contract, dict) or not contract:
        if legacy_hard and legacy_hard.get("edge_min_mm") is not None:
            st, detail = _cmp(legacy_hard["edge_min_mm"], 0.5, ">=")
            checks.append(_check("edge_min_mm", "最小边缘厚度",
                                 legacy_hard["edge_min_mm"], 0.5, "mm", ">=",
                                 st, detail, "legacy"))
        return checks

    params = contract.get("parameters") or {}

    def add_param(key: str, label: str, measured, op: str, unit: str,
                  rel: float | None = None, abs_tol: float | None = None):
        cell = params.get(key) if isinstance(params, dict) else None
        if not isinstance(cell, dict) or cell.get("value") in (None, "", []):
            return
        # Derived cells are engineering annotations (e.g. EFL = tube/|mag|),
        # not independent user acceptance targets with their own tolerance.
        if str(cell.get("source") or "") == "derived":
            return
        target = cell.get("value")
        st, detail = _cmp(measured, target, op, rel=rel, abs_tol=abs_tol)
        checks.append(_check(key, label, measured, target, unit, op, st, detail,
                             str(cell.get("source") or "contract")))

    add_param("efl_mm", "EFL", z.get("efl_mm"), "~=", "mm", rel=0.02)
    add_param("f_number", "F/#", z.get("working_fno"), "~=", "", rel=0.02)
    add_param("na", "NA", z.get("na"), "~=", "", abs_tol=0.01)
    mag_cell = params.get("magnification") if isinstance(params, dict) else None
    if isinstance(mag_cell, dict) and mag_cell.get("value") not in (None, "", []):
        measured_mag = z.get("magnification")
        target_mag = mag_cell.get("value")
        try:
            m_abs = abs(float(measured_mag)) if measured_mag is not None else None
            t_abs = abs(float(target_mag))
        except (TypeError, ValueError):
            m_abs, t_abs = None, None
        if m_abs is None or t_abs is None:
            checks.append(_check("magnification", "放大率", measured_mag, target_mag,
                                 "×", "~=", "UNVERIFIED", "一侧缺少放大率"))
        else:
            st, detail = _cmp(m_abs, t_abs, "~=", rel=0.01)
            if st == "PASS" and float(measured_mag) * float(target_mag) < 0:
                detail += f"；按 |PMAG| 比较，实测倒像符号 {float(measured_mag):g}×"
            checks.append(_check("magnification", "放大率", measured_mag, target_mag,
                                 "×", "~=", st, detail,
                                 str(mag_cell.get("source") or "contract")))
    add_param("epd_mm", "EPD", z.get("enpd"), "~=", "mm", rel=0.02)
    add_param("spot_rms_max_um", "RMS Spot 上限", z.get("rms_worst_um"), "<=", "µm")
    add_param("distortion_max_pct", "畸变上限", z.get("distortion_pct"), "<=", "%")
    add_param("track_max_mm", "总长上限", z.get("total_track_mm"), "<=", "mm")
    add_param("element_count_max", "片数上限", z.get("n_elements"), "<=", "片")
    add_param("max_diameter_mm", "最大外径", z.get("max_diameter_mm"), "<=", "mm")

    # Object/image height: finite-conjugate microscope/endoscope fields are
    # often ObjectHeight, so compare the contract height in mm directly.
    obj_h = _num(contract, "object_height_mm")
    if obj_h is not None:
        ftype_h = str(z.get("field_type") or "")
        if "height" in ftype_h.lower():
            st, detail = _cmp(z.get("field_max_abs"), obj_h, "~=", rel=0.05)
            checks.append(_check("object_height_mm", "物方半视场高度",
                                 z.get("field_max_abs"), obj_h, "mm", "~=",
                                 st, detail))
        else:
            checks.append(_check("object_height_mm", "物方半视场高度",
                                 z.get("field_max_abs"), obj_h, "mm", "~=",
                                 "UNVERIFIED",
                                 f"Zemax 场类型为 {ftype_h or '未知'}，不是高度场"))

    # Field: compare the contract semi-field with Zemax's maximum field
    # coordinate, but only if Zemax's field type is an angle.
    if _num(contract, "field_deg") is not None:
        half, reason = _half_field_deg(contract)
        ftype = str(z.get("field_type") or "")
        if half is None:
            checks.append(_check("field_deg", "视场角", z.get("field_max_abs"),
                                 _num(contract, "field_deg"), "°", "~=",
                                 "UNVERIFIED", reason or "视场语义未确认"))
        elif "angle" not in ftype.lower():
            checks.append(_check("field_deg", "视场角", z.get("field_max_abs"),
                                 half, "°", "~=", "UNVERIFIED",
                                 f"Zemax 场类型为 {ftype or '未知'}，不是角度场；不能直接比较"))
        else:
            st, detail = _cmp(z.get("field_max_abs"), half, "~=", rel=0.05,
                              abs_tol=0.1)
            checks.append(_check("field_deg", "半视场角", z.get("field_max_abs"),
                                 round(half, 6), "°", "~=", st, detail))

    # Wavelength set: every contract wavelength must exist in Zemax (1 nm tol).
    wl = _cell(contract, "wavelengths_nm")
    if wl and isinstance(wl.get("value"), list):
        wanted = [float(x) for x in wl["value"] if isinstance(x, (int, float))]
        measured = [float(x) for x in z.get("wavelengths_nm") or []]
        if not measured:
            checks.append(_check("wavelengths_nm", "波长", None, wanted, "nm",
                                 "==", "UNVERIFIED", "Zemax 未返回波长"))
        else:
            missing = [x for x in wanted if not any(abs(x - y) <= 1.0 for y in measured)]
            extra = [y for y in measured if not any(abs(x - y) <= 1.0 for x in wanted)]
            st = "PASS" if not missing else "FAIL"
            checks.append(_check("wavelengths_nm", "波长", measured, wanted, "nm",
                                 "==", st,
                                 f"缺少 {missing}" if missing else
                                 f"合同波长均存在" + (f"；Zemax 另有 {extra}" if extra else "")))

    # MTF: require both the frequency and the minimum; no frequency = no check.
    if _num(contract, "mtf_min") is not None:
        freq = _num(contract, "mtf_freq_lp_mm")
        target = _num(contract, "mtf_min")
        if freq is None:
            checks.append(_check("mtf_min", "MTF 下限", None, target, "",
                                 ">=", "UNVERIFIED", "合同未给出 MTF 频率"))
        elif z.get("mtf_at_req_freq_lpmm") is None:
            checks.append(_check("mtf_min", "MTF 下限", None, target, "",
                                 ">=", "UNVERIFIED", "Zemax 未提供该频率 MTF"))
        elif abs(float(z["mtf_at_req_freq_lpmm"]) - float(freq)) > 1e-6:
            checks.append(_check("mtf_min", "MTF 下限", None, target, "",
                                 ">=", "UNVERIFIED", "MTF 频率与合同不一致"))
        else:
            st, detail = _cmp(z.get("mtf_at_req_T_worst"), target, ">=")
            checks.append(_check("mtf_min", f"MTF @{freq:g} lp/mm 下限",
                                 z.get("mtf_at_req_T_worst"), target, "",
                                 ">=", st, detail))

    # Fields that are stated but have no independent measurement: keep them
    # visible as UNVERIFIED instead of silently dropping or assuming zero.
    for key, label, unit in (
            ("working_distance_mm", "工作距离", "mm"),
            ("relative_illumination_min_pct", "相对照度下限", "%"),
            ("exit_pupil_mm", "出瞳直径", "mm"),
            ("cover_glass_mm", "盖玻片厚度", "mm")):
        cell = params.get(key) if isinstance(params, dict) else None
        if isinstance(cell, dict) and cell.get("value") not in (None, "", []):
            if key == "cover_glass_mm":
                measured = z.get("cover_glass_mm")
                if measured is None:
                    checks.append(_check(
                        key, label, None, cell.get("value"), unit, "~=",
                        "UNVERIFIED",
                        f"未确认盖玻片角色/厚度（role={z.get('cover_glass_role')}；"
                        f"{z.get('cover_glass_evidence') or '无证据'}）"))
                else:
                    st, detail = _cmp(measured, cell.get("value"), "~=", abs_tol=0.01)
                    checks.append(_check(
                        key, label, measured, cell.get("value"), unit, "~=", st,
                        f"{detail}；{z.get('cover_glass_evidence') or ''}"))
            elif key == "working_distance_mm":
                measured = z.get("working_distance_mm")
                if measured is None:
                    checks.append(_check(
                        key, label, None, cell.get("value"), unit, "~=",
                        "UNVERIFIED", "Evaluation pipeline did not measure working distance"))
                else:
                    try:
                        tgt = float(cell.get("value"))
                        st, detail = _cmp(measured, tgt, "~=", rel=0.02,
                                          abs_tol=0.02)
                    except (TypeError, ValueError):
                        st, detail = "UNVERIFIED", "工作距离目标不是数值"
                    checks.append(_check(
                        key, label, measured, cell.get("value"), unit, "~=", st,
                        f"{detail}；定义：物面到首片曲面顶点"))
            else:
                checks.append(_check(key, label, None, cell.get("value"), unit,
                                     "==", "UNVERIFIED", "评价管线未采集该指标"))

    # Tube lens focal length: measured from a paraxial lens surface in the OSD.
    tube_cell = params.get("tube_lens_focal_mm") if isinstance(params, dict) else None
    if isinstance(tube_cell, dict) and tube_cell.get("value") not in (None, "", []):
        measured_tube = z.get("tube_lens_focal_mm")
        if measured_tube is None:
            checks.append(_check("tube_lens_focal_mm", "管镜焦距", None,
                                 tube_cell.get("value"), "mm", "~=", "UNVERIFIED",
                                 "Zemax OSD 中没有可识别的近轴管镜面"))
        else:
            try:
                tgt = float(tube_cell.get("value"))
                st, detail = _cmp(measured_tube, tgt, "~=", rel=0.02, abs_tol=0.01)
            except (TypeError, ValueError):
                st, detail = "UNVERIFIED", "管镜焦距目标不是数值"
            checks.append(_check("tube_lens_focal_mm", "管镜焦距", measured_tube,
                                 tube_cell.get("value"), "mm", "~=", st, detail))

    # Structured hard constraints (key/label/value); text-only constraints
    # cannot be machine-verified and must not be reported as passed.
    for i, h in enumerate(contract.get("hard_constraints") or []):
        if not isinstance(h, dict):
            checks.append(_check(f"hard_text_{i}", "硬约束", None, str(h), "",
                                 "==", "UNVERIFIED", "文本硬约束无法机器核验"))
            continue
        key = str(h.get("key") or "")
        measured, unit = _measure_for(key, z)
        target = _target_number(h.get("value"))
        if measured is not None and target is not None:
            op = str(h.get("comparator") or ">=")
            st, detail = _cmp(measured, target, op)
            checks.append(_check(f"hard_{key}_{i}", h.get("label") or key,
                                 measured, target, unit, op, st, detail,
                                 "hard_constraint"))
        else:
            checks.append(_check(f"hard_text_{i}", h.get("label") or key or "硬约束",
                                 None, h.get("value"), h.get("unit") or "",
                                 "==", "UNVERIFIED",
                                 "硬约束不是可机检的数值/指标"))

    # Acceptance criteria may repeat/override parameter targets; keep both but
    # mark the source.  Unknown metrics are UNVERIFIED, never ignored.
    crit = (acceptance or {}).get("criteria") if isinstance(acceptance, dict) else None
    if crit is None:
        acc = contract.get("acceptance") or {}
        crit = acc.get("criteria") if isinstance(acc, dict) else None
    for i, c in enumerate(crit or []):
        if not isinstance(c, dict):
            checks.append(_check(f"accept_{i}", "验收项", None, str(c), "",
                                 "==", "UNVERIFIED", "验收项格式无法识别"))
            continue
        metric = str(c.get("metric") or "")
        measured, unit = _measure_for(metric, z)
        target = _target_number(c.get("target"))
        op = _target_op(str(c.get("target") or ""), ">=")
        if measured is None or target is None:
            checks.append(_check(f"accept_{metric or i}", metric or "验收项",
                                 measured, c.get("target"), unit or c.get("unit") or "",
                                 op, "UNVERIFIED",
                                 "验收指标无可比实测值或目标非数值"))
        else:
            st, detail = _cmp(measured, target, op)
            checks.append(_check(f"accept_{metric or i}", metric, measured,
                                 target, unit or c.get("unit") or "", op, st,
                                 detail, "acceptance"))

    if legacy_hard and legacy_hard.get("edge_min_mm") is not None:
        st, detail = _cmp(legacy_hard["edge_min_mm"], 0.5, ">=")
        checks.append(_check("edge_min_mm", "最小边缘厚度",
                             legacy_hard["edge_min_mm"], 0.5, "mm", ">=",
                             st, detail, "legacy"))
    return checks


def _contract_status(checks: list[dict], contract_present: bool) -> tuple[str, list[dict]]:
    if not contract_present:
        return "UNVERIFIED", []
    if not checks:
        return "UNVERIFIED", []
    failed = [c for c in checks if c["status"] == "FAIL"]
    if failed:
        return "FAIL", failed
    unverified = [c for c in checks if c["status"] == "UNVERIFIED"]
    if unverified:
        return "UNVERIFIED", unverified
    return "PASS", []


def contract_checks(contract: dict | None, zemax: dict,
                    acceptance: dict | None = None,
                    hard_constraints: dict | None = None) -> dict:
    """Public view of the contract checks for any measured model.

    Used both for the seed readiness gate (before optimisation) and for the
    candidate evaluation, so the same contract semantics apply to both and
    there is no second PASS/FAIL implementation.
    """
    has_contract = bool(contract) and bool(
        (contract.get("parameters") or {}) or
        (contract.get("acceptance") or {}).get("criteria") or
        contract.get("hard_constraints"))
    checks = _contract_checks(contract if has_contract else None, acceptance,
                              zemax or {}, hard_constraints)
    status, blocking = _contract_status(checks, has_contract)
    return {
        "checks": checks,
        "status": status,
        "blocking": blocking,
        "contract_present": has_contract,
        "contract_rev": (contract or {}).get("version", 0) if has_contract else 0,
        "contract_sha256": DC.contract_sha256(contract) if has_contract else "",
    }


def build_unified(source_zmx_sha256: str, zemax: dict, optiland: dict, *,
                  contract: dict | None = None,
                  acceptance: dict | None = None,
                  baseline: dict | None = None,
                  mtf_correlation: dict | None = None,
                  hard_constraints: dict | None = None) -> dict:
    z = zemax or {}
    o = optiland or {}
    oz = (o.get("mtf_metrics") or {})
    metrics: dict[str, dict] = {}

    # ---- cross-engine one-order metrics ----
    efl_z, efl_o = z.get("efl_mm"), (o.get("paraxial_metrics") or {}).get("efl_mm")
    if efl_z is None or efl_o is None:
        metrics["efl_mm"] = _metric(None, "MISSING", "both", "一侧缺少 EFL")
    else:
        ok = abs(efl_o - efl_z) <= TOL["efl_abs_mm"]
        metrics["efl_mm"] = _metric(
            efl_z, "VERIFIED" if ok else "INCOMPARABLE", "zemax+optiland",
            f"Δ={abs(efl_o-efl_z):.6f} mm", zemax=efl_z, optiland=efl_o)

    fno_z = z.get("working_fno")
    fno_o = (o.get("paraxial_metrics") or {}).get("working_fno")
    if fno_z is None or fno_o is None:
        metrics["f_number"] = _metric(None, "MISSING", "both", "一侧缺少 F/#")
    else:
        metrics["f_number"] = _metric(
            fno_z, "INCOMPARABLE", "zemax+optiland",
            "Zemax working F/# 与 Optiland 近轴 FNO 定义不同",
            zemax=fno_z, optiland=fno_o)

    # ---- RMS ----
    rms_z = z.get("rms_worst_um")
    spots = (o.get("spot_metrics") or {}).get("per_field") or []
    rms_o = max((x.get("rms_um_poly") for x in spots if x.get("rms_um_poly") is not None),
                default=None)
    if rms_z is None or rms_o is None:
        metrics["rms_worst_um"] = _metric(None, "MISSING", "both", "一侧缺少 RMS")
    else:
        rel = abs(rms_o - rms_z) / rms_z * 100 if rms_z else None
        ok = rel is not None and rel <= TOL["rms_rel_pct"]
        metrics["rms_worst_um"] = _metric(
            rms_z, "VERIFIED" if ok else "INCOMPARABLE", "zemax+optiland",
            f"相对差 {rel:.2f}%（阈值 {TOL['rms_rel_pct']}%）" if rel is not None
            else "无法计算相对差", zemax=rms_z, optiland=rms_o)

    # ---- MTF ----
    mtf_bundle = z.get("mtf50_T_worst")
    mtf_z = z.get("mtf50_T_worst_mono")
    mtf_o = (oz.get("fft_mtf") or {}).get("worst_T")
    corr = (mtf_correlation or {}).get("summary") or {}
    if mtf_z is None or mtf_o is None:
        metrics["mtf50_T_worst"] = _metric(
            mtf_bundle, "INCOMPARABLE", "zemax+optiland",
            "未提供 Zemax 单色 MTF；Bundle MTF 与 Optiland 单色口径不同")
    elif corr.get("passed") is True:
        mae = corr.get("mae_mean")
        rel = corr.get("mtf50_rel_pct_max")
        metrics["mtf50_T_worst"] = _metric(
            mtf_z, "VERIFIED", "zemax_mono+optiland_mono",
            "同口径（0.55 µm、同采样）全曲线通过："
            + (f"MAE={mae:.4f}，" if isinstance(mae, (int, float)) else "")
            + (f"MTF50 相对差={rel:.2f}%" if isinstance(rel, (int, float)) else ""),
            zemax=mtf_z, optiland=mtf_o)
    else:
        metrics["mtf50_T_worst"] = _metric(
            mtf_z, "INCOMPARABLE", "zemax_mono+optiland_mono",
            "单色同采样对照未通过；多色口径未统一",
            zemax=mtf_z, optiland=mtf_o)
    if mtf_bundle is not None:
        metrics["mtf50_T_bundle_poly"] = _metric(
            mtf_bundle, "INCOMPARABLE", "zemax_bundle",
            "Zemax Bundle 的 MTF 可能为多色合并；不与单色 Optiland 直接比较")

    # ---- contract-frequency MTF: same frequency, wavelengths and sampling ----
    # Both sides use full-weight polychromatic FFT MTF at the contract frequency;
    # Zemax ingest uses S_256x256 and Optiland uses FFTMTF num_rays=128, the
    # previously verified equivalent sampling pair (see P4-R3 sampling report).
    mtf_freq_contract = _num(contract, "mtf_freq_lp_mm") if isinstance(contract, dict) else None
    if mtf_freq_contract is not None and _num(contract, "mtf_min") is not None:
        mtf_req_z = z.get("mtf_at_req_T_worst")
        mtf_req_o = (oz.get("fft_mtf_poly") or {}).get("worst_T")
        o_freq = oz.get("mtf_freq_lpmm")
        settings = {
            "frequency_lp_mm": float(mtf_freq_contract),
            "zemax": {"source": "core.cli ingest FFT MTF", "sample_size": "S_256x256",
                      "wavelengths": "all model wavelengths with model weights",
                      "worst_tangential": mtf_req_z},
            "optiland": {"source": "FFTMTF multi-wavelength weighted",
                         "num_rays": 128, "frequency_lp_mm": o_freq,
                         "worst_tangential": mtf_req_o},
        }
        if mtf_req_z is None:
            metrics["mtf_at_req_T_worst"] = _metric(
                None, "MISSING", "zemax+optiland",
                f"Zemax Bundle 在 {mtf_freq_contract:g} lp/mm 无 MTF 数据")
        elif mtf_req_o is None or o_freq is None or abs(float(o_freq) - float(mtf_freq_contract)) > 1e-6:
            metrics["mtf_at_req_T_worst"] = _metric(
                mtf_req_z, "INCOMPARABLE", "zemax+optiland",
                "Optiland 未提供同频率多色 MTF，不能跨引擎验证",
                zemax=mtf_req_z, optiland=mtf_req_o)
        else:
            rel_o = abs(float(mtf_req_o) - float(mtf_req_z)) / max(abs(float(mtf_req_z)), 1e-9) * 100.0
            ok = rel_o <= TOL["mtf50_rel_pct"]
            metrics["mtf_at_req_T_worst"] = _metric(
                mtf_req_z, "VERIFIED" if ok else "INCOMPARABLE",
                "zemax_bundle_poly+optiland_fft_poly",
                f"@{mtf_freq_contract:g} lp/mm 全波长 FFT MTF："
                f"Zemax S_256x256 vs Optiland num_rays=128，相对差 {rel_o:.2f}%"
                + ("≤" if ok else ">") + f"{TOL['mtf50_rel_pct']}%",
                zemax=mtf_req_z, optiland=mtf_req_o)
        metrics["mtf_at_req_T_worst"]["settings"] = settings
        metrics["mtf_at_req_T_worst"]["frequency_lp_mm"] = float(mtf_freq_contract)

    wd_z = z.get("working_distance_mm")
    if wd_z is not None:
        metrics["working_distance_mm"] = _metric(
            wd_z, "INCOMPARABLE", "zemax_osd",
            "Zemax OSD 实测（物面到首片曲面顶点）；Optiland 未提供同口径工作距离")

    # ---- distortion ----
    dist_z = z.get("distortion_pct")
    dist_o = (o.get("distortion_metrics") or {}).get("max_pct")
    if dist_z is None or dist_o is None:
        metrics["distortion_pct"] = _metric(None, "MISSING", "both", "一侧缺少畸变")
    else:
        ok = abs(dist_o - dist_z) <= TOL["distortion_abs_pct"]
        metrics["distortion_pct"] = _metric(
            dist_z, "VERIFIED" if ok else "INCOMPARABLE", "zemax+optiland",
            f"绝对差 {abs(dist_o-dist_z):.6f} pp", zemax=dist_z, optiland=dist_o)

    # ---- OPD / PSF (Optiland only) ----
    opd = (o.get("wavefront_metrics") or {}).get("opd_rms_waves")
    metrics["opd_rms_waves"] = _metric(
        opd, "INCOMPARABLE" if opd is not None else "MISSING", "optiland",
        "仅 Optiland 单引擎；Zemax 无同口径测量，不能跨引擎验证")
    psf = (o.get("psf_metrics") or {}).get("strehl_ratio")
    metrics["psf_strehl"] = _metric(
        psf, "INCOMPARABLE" if psf is not None else "MISSING", "optiland",
        "仅 Optiland 单引擎；未与 Zemax PSF 对照")

    # ---- contract checks (the only source of PASS/FAIL) ----
    has_contract = bool(contract) and bool(
        (contract.get("parameters") or {}) or
        (contract.get("acceptance") or {}).get("criteria") or
        contract.get("hard_constraints"))
    checks = _contract_checks(contract if has_contract else None, acceptance, z,
                              hard_constraints)
    contract_status, blocking = _contract_status(checks, has_contract)
    passed = True if contract_status == "PASS" else (
        False if contract_status == "FAIL" else None)

    # ---- baseline comparison (relationship, not acceptance) ----
    comparison = {}
    if baseline:
        for key, better in (("rms_worst_um", "lower"),
                            ("mtf50_T_worst", "higher"),
                            ("mtf_at_req_T_worst", "higher"),
                            ("working_distance_mm", "higher"),
                            ("distortion_pct", "lower")):
            if key not in metrics and key != "mtf50_T_worst":
                continue
            b = baseline.get(key)
            c = metrics.get(key, {}).get("value")
            if b is None or c is None:
                comparison[key] = {"baseline": b, "candidate": c,
                                   "delta_pct": None, "verdict": "MISSING"}
                continue
            dp = (c - b) / abs(b) * 100 if b else None
            status = metrics[key]["status"]
            if status != "VERIFIED":
                verdict = "INCOMPARABLE"
            elif dp is None:
                verdict = "UNKNOWN"
            elif better == "lower":
                verdict = "BETTER" if dp <= -5 else ("WORSE" if dp >= 5 else "EQUIVALENT")
            else:
                verdict = "BETTER" if dp >= 10 else ("WORSE" if dp <= -10 else "EQUIVALENT")
            comparison[key] = {"baseline": b, "candidate": c,
                               "delta_pct": dp, "verdict": verdict}

    if contract_status == "FAIL":
        verdict = "INVALID"
    elif contract_status == "UNVERIFIED":
        verdict = "UNVERIFIED"
    elif any(v.get("verdict") == "WORSE" for v in comparison.values()):
        verdict = "WORSE_THAN_BASELINE"
    elif any(v.get("verdict") == "BETTER" for v in comparison.values()):
        verdict = "BETTER_THAN_BASELINE"
    elif comparison:
        verdict = "EQUIVALENT_TO_BASELINE"
    else:
        verdict = "EVALUATED_NO_BASELINE"

    mtf_status = (metrics["mtf_at_req_T_worst"]["status"]
                  if "mtf_at_req_T_worst" in metrics
                  else metrics["mtf50_T_worst"]["status"])
    legacy_overall = ("INVALID" if contract_status == "FAIL" else
                      ("UNVERIFIED" if contract_status == "UNVERIFIED" else
                       ("PASS_WITH_INCOMPARABLE_MTF" if mtf_status != "VERIFIED"
                        else "PASS")))
    contract_sha = DC.contract_sha256(contract) if has_contract else ""
    # NOTE: generated_at is intentionally excluded from result_sha256 so the
    # hash identifies the evaluation content, not the timestamp.
    core_doc = {
        "schema": SCHEMA,
        "source_zmx_sha256": source_zmx_sha256,
        "metrics": metrics,
        "hard_constraints": {
            "checks": checks,
            "passed": passed,
            "status": contract_status,
            "blocking": blocking,
            "contract_present": has_contract,
            "contract_rev": (contract or {}).get("version", 0) if has_contract else 0,
            "contract_sha256": contract_sha,
        },
        "comparison_to_baseline": comparison,
        "verdict": verdict,
        "overall_status": contract_status,
        "evaluation_status": contract_status,
        "legacy_overall_status": legacy_overall,
        "mtf_status": mtf_status,
        "contract": {
            "present": has_contract,
            "revision": (contract or {}).get("version", 0) if has_contract else 0,
            "sha256": contract_sha,
            "n_checks": len(checks),
            "n_failed": sum(1 for c in checks if c["status"] == "FAIL"),
            "n_unverified": sum(1 for c in checks if c["status"] == "UNVERIFIED"),
        },
        "policy": {"tolerances": TOL,
                   "note": "PASS 只由合同检查产生；INCOMPARABLE/MISSING 不得当作通过"},
    }
    doc = {"generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
           **core_doc}
    doc["result_sha256"] = _sha(core_doc)
    return doc
