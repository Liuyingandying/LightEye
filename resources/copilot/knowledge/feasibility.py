# -*- coding: utf-8 -*-
"""Requirement-level feasibility assessment (Phase 1, three levels).

This module judges *the requirement itself* — before any optical model exists:

  A. 物理一致性检查  — deterministic formulas (paraxial relations, diffraction
     limits).  If a formula can decide, code decides; AI never overrules it.
  B. 工程实现风险    — class-specific engineering heuristics with severity.
  C. 难度与资源粗评  — 低 / 中 / 高 / 研究级 with the contributing reasons.

Honesty contract:
* Every finding carries ``constraint`` (what it judged), ``basis`` (the formula
  or rule, stated), ``evidence`` (the actual numbers used), ``unverified``
  (premises that are NOT yet confirmed) and ``next_step``.
* Missing data never produces "conflict" — it produces ``unverified`` premises
  or an honest "信息不足" verdict.
* No probability-like numbers ("97% success") are ever emitted.  Difficulty is
  an ordinal rating with its reasons.

API::

    evaluate(params, context) -> {"findings": [...], "risks": [...],
                                  "difficulty": {...}, "verdict": {...}}

``params`` maps key -> {"value": float|str|list, "unit": str, "source": str}.
Only keys with a usable value are consulted; everything else is treated as
unknown.  ``context`` carries system_type / conjugate / usage_purpose.
"""
from __future__ import annotations

import math

# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


def _val(params, key):
    """Return float value or None."""
    cell = params.get(key)
    if not isinstance(cell, dict):
        return None
    v = cell.get("value")
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)) and math.isfinite(float(v)):
        return float(v)
    return None


def _src(params, key):
    cell = params.get(key)
    if isinstance(cell, dict):
        return str(cell.get("source") or "unknown")
    return "unknown"


def _finding(fid, severity, title, constraint, basis, evidence,
             unverified=None, next_step=""):
    return {
        "id": fid, "severity": severity, "title": title,
        "constraint": constraint, "basis": basis, "evidence": evidence,
        "unverified": list(unverified or []), "next_step": next_step,
    }


def _f(x, d=2):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(v):
        return "—"
    if v == int(v) and abs(v) < 1e6:
        return str(int(v))
    s = f"{v:.{d}f}".rstrip("0").rstrip(".")
    return s


def _immersion(params, context) -> str:
    for key in ("immersion", "immersion_type"):
        cell = params.get(key)
        if isinstance(cell, dict):
            s = str(cell.get("value") or "")
            if s:
                return s
    app = str(context.get("application") or "")
    text = str(context.get("raw_text") or "") + app
    if re_search(r"浸油|油浸|oil\s*immersion", text):
        return "oil"
    if re_search(r"浸水|water\s*immersion", text):
        return "water"
    if re_search(r"干式|dry", text):
        return "dry"
    return ""


def re_search(pattern, text):
    import re as _re
    return _re.search(pattern, text or "", _re.I)


# --------------------------------------------------------------------------- #
# A. 物理一致性（确定性公式）
# --------------------------------------------------------------------------- #

def check_na_fno(params, context):
    """A1: in air at infinite conjugate, F/# >= 1/(2·NA)."""
    na = _val(params, "na")
    fno = _val(params, "f_number")
    if na is None or fno is None:
        return None
    if na <= 0 or fno <= 0:
        return None
    fmin = 1.0 / (2.0 * na)
    # 0.05 tolerance for rounding in requirement text; finite conjugate
    # "working F/#" differs, so this check only fires at infinite conjugate.
    conj = str(context.get("conjugate") or "")
    if conj == "finite":
        return _finding(
            "PHYS-NAF-001", "info", "NA 与 F/# 共存（有限共轭）",
            "无限共轭下 F/# ≥ 1/(2·NA)；有限共轭时工作 F/# 与 NA 的关系依赖共轭距",
            "F/# = 1/(2·NA) 仅在无限共轭、像方空气中成立",
            f"NA={_f(na)}，F/#={_f(fno)}；共轭={conj or '未确认'}",
            ["共轭条件未最终确认，有限共轭时该关系需按真实近轴追迹核算"],
            "确认共轭条件后按近轴关系复核（Phase 1 只做需求级提示）")
    tol = 0.05 + fmin * 0.02
    if fno < fmin - tol:
        return _finding(
            "PHYS-NAF-002", "critical", "NA 与 F/# 物理冲突",
            f"F/# ≥ 1/(2·NA) = {_f(fmin)}（空气、无限共轭）",
            "像方 F/# 与 NA 受 n·sin(u) 上限约束；两者同时为用户指定且不相容",
            f"NA={_f(na)} ⇒ F/# 下限 {_f(fmin)}；用户给出 F/#={_f(fno)}，低于下限",
            [],
            "二选一：要么降低 NA，要么减小 F/#（或确认是否为有限共轭工作 F/#）。"
            "此冲突未解决前不得进入优化。")
    if fno > fmin * 1.6:
        return _finding(
            "PHYS-NAF-003", "low", "NA 与 F/# 偏保守",
            "F/# 显著高于 NA 允许的下限",
            "F/# = 1/(2·NA)；比值过大通常意味着两者之一并非用户本意",
            f"F/#={_f(fno)} > 1.6 × 下限 {_f(fmin)}（NA={_f(na)}）",
            ["两个参数可能来自不同语境（如系统 F/# 与局部孔径）"],
            "与需求方确认 F/# 与 NA 的口径一致性。")
    return None


def check_efl_fno_epd(params, context):
    """A2: EPD = EFL / F/# — three-way consistency."""
    efl = _val(params, "efl_mm")
    fno = _val(params, "f_number")
    epd = _val(params, "epd_mm")
    if efl is None or fno is None or epd is None:
        return None
    if efl <= 0 or fno <= 0 or epd <= 0:
        return None
    epd_ref = efl / fno
    if abs(epd - epd_ref) > 0.02 * epd_ref:
        return _finding(
            "PHYS-EPD-001", "critical", "EFL / F/# / EPD 三者不自洽",
            "EPD = EFL / F/#（近轴）",
            "入瞳直径、焦距与 F 数的定义关系；三者同时指定必须满足",
            f"EFL={_f(efl)} mm，F/#={_f(fno)} ⇒ EPD 应为 {_f(epd_ref)} mm；"
            f"用户给出 EPD={_f(epd)} mm（偏差 {abs(epd / epd_ref - 1) * 100:.0f}%）",
            [],
            "确认三者中哪一个是笔误或非近轴定义；修改后重新审查。")
    return _finding(
        "PHYS-EPD-002", "info", "EFL / F/# / EPD 自洽",
        "EPD = EFL / F/#",
        "近轴定义关系",
        f"EFL={_f(efl)} mm ÷ F/#={_f(fno)} = {_f(epd_ref)} mm ≈ 用户 EPD {_f(epd)} mm",
        [],
        "")


def check_diffraction_cutoff(params, context):
    """A7: requested MTF frequency must be below the diffraction cutoff."""
    freq = _val(params, "mtf_freq_lp_mm")
    na = _val(params, "na")
    fno = _val(params, "f_number")
    efl = _val(params, "efl_mm")
    epd = _val(params, "epd_mm")
    if freq is None or freq <= 0:
        return None
    eff_na = na
    if eff_na is None:
        if fno and fno > 0:
            eff_na = 1.0 / (2.0 * fno)
        elif efl and epd and efl > 0:
            eff_na = epd / (2.0 * efl)
    if eff_na is None or eff_na <= 0:
        return None
    lam_um = 0.55
    cell = params.get("primary_wavelength_um")
    if isinstance(cell, dict):
        try:
            v = float(cell.get("value"))
            if 0.2 <= v <= 2.0:
                lam_um = v
        except (TypeError, ValueError):
            pass
    cutoff = 2.0 * eff_na / (lam_um / 1000.0)  # lp/mm
    if freq >= cutoff:
        return _finding(
            "PHYS-DIF-001", "critical", "MTF 频率超过衍射截止",
            "非相干衍射截止频率 ν_c = 2·NA/λ = 1/(λ·F/#)",
            "超过截止频率的系统 MTF 恒为 0，任何优化都无法达到",
            f"要求评定 {_f(freq)} lp/mm；按 NA={_f(eff_na)}、λ={lam_um:.3f} µm，"
            f"截止频率 ≈ {_f(cutoff)} lp/mm",
            ["主波长未指定时按可见光 0.55 µm 估算"],
            "降低评定频率、增大 NA、或改用更短波长/更小 F/#；此冲突必须先解决。")
    # near-limit warning: diffraction MTF at the requested frequency
    x = freq / cutoff
    mtf_diff = (2.0 / math.pi) * (math.acos(x) - x * math.sqrt(max(0.0, 1.0 - x * x)))
    mtf_min = _val(params, "mtf_min")
    if mtf_min is not None and mtf_diff > 0 and mtf_min > 0.85 * mtf_diff:
        return _finding(
            "PHYS-DIF-002", "high", "MTF 指标接近衍射极限",
            f"理想衍射 MTF @{_f(freq)} lp/mm ≈ {_f(mtf_diff * 100, 0)}%",
            "无像差理想系统的 MTF 上限由衍射决定；真实系统必然更低",
            f"要求 MTF ≥ {_f(mtf_min)}，已占衍射上限的 {mtf_min / mtf_diff * 100:.0f}%",
            ["MTF 评定方向（T/S）与视场未确认；像差会进一步压低实际 MTF"],
            "放宽 MTF 指标，或按衍射受限系统设计（成本与公差要求都会显著上升）。")
    return None


def check_nyquist(params, context):
    """A8: MTF frequency vs sensor Nyquist."""
    freq = _val(params, "mtf_freq_lp_mm")
    pitch = _val(params, "pixel_pitch_um")
    if freq is None or pitch is None or pitch <= 0:
        return None
    nyq = 1000.0 / (2.0 * pitch)
    if freq > nyq:
        return _finding(
            "PHYS-NYQ-001", "critical", "MTF 频率超过传感器奈奎斯特频率",
            "ν_Nyquist = 1/(2·pitch)",
            "超过奈奎斯特频率的细节无法被该探测器分辨",
            f"要求 {_f(freq)} lp/mm；像元 {_f(pitch)} µm ⇒ 奈奎斯特 {_f(nyq)} lp/mm",
            [],
            "降低评定频率至奈奎斯特以下，或更换更小像元的探测器。")
    return None


def check_field_image_height(params, context):
    """A4: field definition vs image height (paraxial)."""
    efl = _val(params, "efl_mm")
    field_deg = _val(params, "field_deg")
    mode = str((params.get("field_mode") or {}).get("value") or "").strip().lower()
    obj_h = _val(params, "object_height_mm")
    img_h = _val(params, "image_height_mm")
    conj = str(context.get("conjugate") or "")
    mag = _val(params, "magnification")
    out = []
    if conj != "finite" and field_deg is not None and mode not in ("full", "half", "diagonal"):
        out.append(_finding(
            "PHYS-FLD-000", "info", "视场角语义未确认",
            "全视场 / 半视场 / 对角视场必须显式确认",
            "只给角度数值无法决定是全视场还是半视场；默认假设会让像高相差 2 倍",
            f"视场角 {_f(field_deg, 1)}°，但 field_mode 为空/未知",
            ["历史数据或自然语言可能只写了“视场 20°”"],
            "在澄清问题中确认全/半/对角视场；确认前不做像高换算。"))
    if conj != "finite" and field_deg is not None and efl is not None and efl > 0 \
            and field_deg > 0 and field_deg < 180 \
            and mode in ("full", "half", "diagonal"):
        half = field_deg if mode == "half" else field_deg / 2.0
        h = efl * math.tan(math.radians(half))
        label = {"half": "半视场", "diagonal": "对角视场（全对角）"}.get(mode, "全视场")
        note = _finding(
            "PHYS-FLD-001", "info", "视场角 ↔ 像高（近轴）",
            f"h = EFL·tan(ω_half)；{label} {_f(field_deg, 1)}° ⇒ 半视场 {_f(half, 2)}°",
            "无限共轭近轴关系，忽略畸变",
            f"EFL={_f(efl)} mm ⇒ 像高 ≈ {_f(h)} mm",
            ["未计入畸变；实际像高 = f·tan(ω+dist)"],
            "")
        if img_h is not None and img_h > 0 and abs(img_h - h) > 0.08 * h:
            return _finding(
                "PHYS-FLD-002", "critical", "像高与视场角/焦距不自洽",
                "h = EFL·tan(ω_half)（无限共轭近轴）",
                "用户同时指定的像高与视场角在给定焦距下不相容（>8% 偏差）",
                f"由视场推得 h ≈ {_f(h)} mm，用户像高 {_f(img_h)} mm",
                ["偏差可能来自畸变，但 8% 以上的偏差超出常见畸变量级"],
                "确认是广角畸变场景还是参数笔误；按真实畸变量级重新核算。")
        out.append(note)
    if conj == "finite" and mag is not None and obj_h is not None:
        h = abs(mag) * obj_h
        if img_h is not None and abs(img_h - h) > 0.08 * h:
            out.append(_finding(
                "PHYS-FLD-003", "critical", "像高与物高×放大率不自洽",
                "|m| = 像高 / 物高（近轴）",
                "有限共轭横向放大率定义",
                f"物高 {_f(obj_h)} mm × |m|={_f(abs(mag))} ⇒ 像高 {_f(h)} mm；用户像高 {_f(img_h)} mm",
                [],
                "确认三个参数中哪一个需要修正。"))
        else:
            out.append(_finding(
                "PHYS-FLD-004", "info", "物高 × 放大率 ↔ 像高（近轴）",
                "|m| = 像高 / 物高",
                "有限共轭近轴关系",
                f"物高 {_f(obj_h)} mm × |m|={_f(abs(mag))} ⇒ 像高 ≈ {_f(h)} mm",
                ["有限共轭像高不能套用 EFL·tan(ω)（无限共轭公式）"],
                ""))
    return out or None


def check_sensor_cover(params, context):
    """A5: required image height vs the relevant half-dimension.

    ``image_height_mm`` is a semi-image height (the usual optical convention),
    so it must be compared with *half* the sensor width/height/diagonal — not
    the full diagonal.  The axis is taken from ``field_axis`` when known.
    """
    w = _val(params, "sensor_width_mm")
    h = _val(params, "sensor_height_mm")
    diag = _val(params, "sensor_diagonal_mm")
    img_h = _val(params, "image_height_mm")
    axis = str((params.get("field_axis") or {}).get("value") or "").strip().lower()
    if diag is None and (w is None or h is None):
        return None
    if diag is None:
        diag = math.hypot(w, h)
    if img_h is None:
        required = (w / 2.0) if (axis == "horizontal" and w) else (
            (h / 2.0) if (axis == "vertical" and h) else diag / 2.0)
        return _finding(
            "PHYS-SEN-001", "info", "探测器尺寸已给出，像高待定",
            "半像高 ≥ 探测器相应半尺寸",
            "探测器边缘/四角必须落在像面以内",
            f"所需半像高约 {_f(required)} mm（方向 {axis or '未指定'}）",
            [],
            "由视场与焦距推算像高，或直接指定像高指标。")
    if axis == "horizontal" and w:
        required, dim_label = w / 2.0, "半宽"
    elif axis == "vertical" and h:
        required, dim_label = h / 2.0, "半高"
    else:
        required, dim_label = diag / 2.0, "半对角线"
    if img_h < required - 0.05:
        return _finding(
            "PHYS-SEN-002", "critical", "像高小于探测器所需半尺寸",
            f"半像高 ≥ 探测器{dim_label}",
            "像高覆盖不了探测器时边缘/四角无像",
            f"半像高 {_f(img_h)} mm < {dim_label} {_f(required)} mm",
            ["image_height_mm 按半像高解释；若实际给的是全像高需明确口径"],
            "增大视场/焦距，或明确接受边缘失光（需需求方书面确认）。")
    return _finding(
        "PHYS-SEN-003", "info", "像高覆盖探测器",
        f"半像高 ≥ 探测器{dim_label}",
        "探测器边缘/四角必须落在像面以内",
        f"半像高 {_f(img_h)} mm ≥ {dim_label} {_f(required)} mm（覆盖充分）",
        [],
        "")


def check_finite_conjugate(params, context):
    """A3: 1/l' - 1/l = 1/f and magnification consistency."""
    conj = str(context.get("conjugate") or "")
    if conj != "finite":
        return None
    efl = _val(params, "efl_mm")
    obj_d = _val(params, "object_distance_mm")
    img_d = _val(params, "image_distance_mm")
    mag = _val(params, "magnification")
    # Working distance is measured from the object plane to the first
    # curved lens vertex; it is NOT the Gaussian object distance from the
    # principal plane.  Using WD as s caused a false critical conflict for
    # high-NA microscope objectives (e.g. 100x/0.9, WD 1 mm, tube lens 200 mm).
    out = []
    s = obj_d if (obj_d is not None and obj_d != 0) else None
    if efl and efl > 0 and s and mag is not None:
        # |m| = |s'/s|; signed m<0 for real image.  s' = m·s (signed).
        s_prime = mag * s
        l_total = s_prime - s
        f_check = s_prime * s / (s - s_prime)  # from 1/s' - 1/s = 1/f -> f = s·s'/(s - s')
        if abs(f_check - efl) > 0.06 * efl:
            out.append(_finding(
                "PHYS-CON-001", "critical", "共轭距 / 放大率 / 焦距不自洽",
                "1/s' − 1/s = 1/f，m = s'/s（符号约定：s<0，实像 s'>0）",
                "高斯近轴共轭关系",
                f"物距 {_f(abs(s))} mm、放大率 {mag:g}× ⇒ 推得焦距 {_f(f_check)} mm，"
                f"与用户焦距 {_f(efl)} mm 不符（共轭距 {_f(l_total)} mm）",
                [],
                "确认放大率符号约定与物距定义；三选一修正后重新审查。"))
        else:
            out.append(_finding(
                "PHYS-CON-002", "info", "共轭关系自洽",
                "1/s' − 1/s = 1/f",
                "高斯近轴共轭关系",
                f"物距 {_f(abs(s))} mm × m={mag:g} ⇒ 像距 {_f(abs(s_prime))} mm，"
                f"共轭距 {_f(l_total)} mm，与 EFL {_f(efl)} mm 相容",
                ["有限共轭像高不能套用无限共轭公式"],
                ""))
    elif img_d and s and efl and efl > 0:
        f_check = s * img_d / (s - img_d)
        if abs(f_check - efl) > 0.06 * efl:
            out.append(_finding(
                "PHYS-CON-003", "critical", "物距 / 像距 / 焦距不自洽",
                "1/s' − 1/s = 1/f",
                "高斯近轴共轭关系",
                f"物距 {_f(abs(s))} mm、像距 {_f(img_d)} mm ⇒ 焦距 {_f(f_check)} mm，"
                f"与用户焦距 {_f(efl)} mm 不符",
                [],
                "确认物/像距的定义基准（主面/第一面）后重算。"))
    return out or None


def check_telescope(params, context):
    """A6: telescope is afocal — EFL belongs to the objective; magnification needed."""
    cls = str(context.get("system_type") or "")
    if cls != "telescope":
        return None
    out = []
    efl = _val(params, "efl_mm")
    mag = _val(params, "magnification")
    if efl is not None:
        out.append(_finding(
            "PHYS-TLS-001", "info", "望远镜为无焦系统",
            "目视望远镜整体无焦；'焦距'应指物镜焦距",
            "望远镜的放大率 = 物镜焦距 / 目镜焦距；整体不是有限焦距成像系统",
            f"给出 EFL={_f(efl)} mm，按物镜焦距处理；系统放大率待确认",
            ["放大率（或目镜焦距）缺失时整体倍率无法确定",
             "Zemax 中无焦系统需使用 afocal 模式，验收指标（MTF 频率）以像空间角度/出瞳定义"],
            "确认放大率或目镜焦距。"))
    if mag is None:
        out.append(_finding(
            "PHYS-TLS-002", "medium", "望远镜缺少放大率",
            "放大率 Γ = f_物 / f_目 = D / d_出瞳",
            "无焦系统的核心参数，决定观察分辨能力与视场",
            "需求未给出放大率或目镜焦距",
            [],
            "补充放大率（或目镜焦距、出瞳直径）。"))
    return out or None


def check_immersion_na(params, context):
    """A10: NA ≥ 1 requires immersion."""
    na = _val(params, "na")
    if na is None or na < 1.0:
        return None
    imm = _immersion(params, context)
    if imm in ("oil", "water"):
        return None
    return _finding(
        "PHYS-NAI-001", "critical", "干式系统 NA ≥ 1 物理不可行",
        "NA = n·sin(u)，空气中 n = 1 ⇒ NA < 1",
        "数值孔径受介质折射率限制；NA ≥ 1 必须油浸/水浸或固体浸没",
        f"NA={_f(na)} 且未声明浸液介质",
        ["若需求原文有浸液描述而未传入本检查，请修正输入"],
        "声明浸液类型（油/水），或将 NA 降至 1 以下（干式通常 ≤ 0.95）。")


def check_objective_wd(params, context):
    """A9-lite: WD must be positive; flag implausible values early."""
    wd = _val(params, "working_distance_mm")
    if wd is None:
        return None
    if wd <= 0:
        return _finding(
            "PHYS-WD-001", "critical", "工作距离非正值",
            "WD > 0（物面到第一面的空气间隔）",
            "几何约束",
            f"WD = {_f(wd)} mm",
            [],
            "修正工作距离（若含保护玻璃厚度请单独列出）。")
    return None


def run_level_a(params, context):
    checks = [
        check_na_fno, check_efl_fno_epd, check_diffraction_cutoff, check_nyquist,
        check_field_image_height, check_sensor_cover, check_finite_conjugate,
        check_telescope, check_immersion_na, check_objective_wd,
    ]
    findings = []
    for fn in checks:
        try:
            res = fn(params, context)
        except Exception as exc:  # a broken check must never fake a pass
            findings.append(_finding(
                f"PHYS-ERR-{fn.__name__}", "medium", f"检查 {fn.__name__} 未完成",
                "确定性公式检查", "引擎内部错误（已如实报告，未当作通过）",
                str(exc), [], "查看日志；该结论不作为依据。"))
            continue
        if not res:
            continue
        if isinstance(res, list):
            findings.extend(res)
        else:
            findings.append(res)
    findings.sort(key=lambda f: SEVERITY_ORDER.get(f["severity"], 9))
    return findings


# --------------------------------------------------------------------------- #
# B. 工程实现风险
# --------------------------------------------------------------------------- #

def run_level_b(params, context):
    cls = str(context.get("system_type") or "")
    risks = []
    na = _val(params, "na")
    fno = _val(params, "f_number")
    field_deg = _val(params, "field_deg")
    mode = str((params.get("field_mode") or {}).get("value") or "").strip().lower()
    half = (field_deg if mode == "half" else field_deg / 2.0) \
        if (field_deg and mode in ("full", "half", "diagonal")) else None
    wd = _val(params, "working_distance_mm")
    dia = _val(params, "max_diameter_mm")
    n_max = _val(params, "element_count_max")
    track = _val(params, "total_track_max_mm")
    efl = _val(params, "efl_mm")
    mtf_min = _val(params, "mtf_min")
    freq = _val(params, "mtf_freq_lp_mm")

    # B1 dry NA
    eff_na = na
    if eff_na is None and fno and fno > 0:
        eff_na = 1.0 / (2.0 * fno)
    if eff_na is not None and _immersion(params, context) in ("dry", ""):
        if eff_na > 0.9:
            risks.append(_finding(
                "RISK-NA-001", "high", "近极限干式 NA",
                f"干式 NA = {_f(eff_na)}（> 0.9）",
                "工程推断：干式高 NA 逼近折射率极限，需要非球面/高折射玻璃，公差敏感",
                f"NA={_f(eff_na)}，未声明浸液",
                ["若为油浸/水浸系统则此条不适用"],
                "确认介质；或预留非球面加工与高精度公差预算。"))
        elif eff_na > 0.8:
            risks.append(_finding(
                "RISK-NA-002", "medium", "高干式 NA",
                f"干式 NA = {_f(eff_na)}（0.8–0.9）",
                "工程推断：多片高折射组合，色差校正负担大",
                f"NA={_f(eff_na)}",
                [],
                "按 6 片以上结构预估；预留高级玻璃。"))

    # B2 wide FOV
    if half is not None and half >= 50:
        risks.append(_finding(
            "RISK-FOV-001", "high", "大视场角",
            f"半视场 {_f(half, 1)}°",
            "工程推断：> 50° 半视场通常需要反远距/多组元，畸变与照度下降需专项处理",
            f"视场角 {field_deg:g}°（{ {'half': '按半视场', 'diagonal': '按对角视场', 'full': '按全视场'}.get(mode, '语义未知') }）",
            ["视场全/半语义未确认时按更保守值评估"],
            "确认视场语义；大视场预留畸变校正预算（相对照度≥30% 通常难以同时满足）。"))
    elif half is not None and half >= 30:
        risks.append(_finding(
            "RISK-FOV-002", "medium", "中等偏大视场",
            f"半视场 {_f(half, 1)}°",
            "工程推断：像散/场曲校正负担上升",
            f"全视场 {field_deg:g}°",
            [],
            "预留 5 片以上结构。"))

    # B3 endoscope packaging
    if cls == "endoscope":
        if dia is not None and dia <= 3.5:
            risks.append(_finding(
                "RISK-PKG-001", "high", "内窥镜小外径",
                f"外径上限 {_f(dia)} mm",
                "工程推断：≤ 3.5 mm 外径下透镜口径 ≤ 2 mm 级，片数与像质强冲突",
                f"外径上限 {_f(dia)} mm",
                ["外径约束尚未确认为用户硬约束时按候选假设处理"],
                "确认插入部外径与可用长度；必要时放宽片数或像质指标。"))
        if wd is not None and wd > 100:
            risks.append(_finding(
                "RISK-WD-001", "medium", "内窥镜工作距离偏长",
                f"WD = {_f(wd)} mm",
                "工程推断：胃镜观察距离通常 3–50 mm；过长 WD 会放大所需视场/口径",
                f"WD={_f(wd)} mm",
                [],
                "确认观察方式（贴近观察 vs 具有一定距离）。"))

    # B4 track ratio (camera-like, infinite conjugate)
    if cls in ("camera_lens", "imaging_objective") and track and efl and efl > 0:
        ratio = track / efl
        if ratio < 1.1:
            risks.append(_finding(
                "RISK-TRK-001", "high", "总长限制接近长焦结构",
                f"总长/EFL = {_f(ratio)}（< 1.1）",
                "工程推断：常规折射成像系统总长 ≈ 1.2–2.5 × EFL；更小需长焦/折叠结构",
                f"总长上限 {track:g} mm，EFL {efl:g} mm",
                [],
                "确认是否需要长焦结构或反射/折反方案。"))

    # B6 element count feasibility
    if n_max is not None:
        need = 4
        if (half or 0) >= 30 or (eff_na or 0) > 0.7:
            need = 6
        if (half or 0) >= 50:
            need = 7
        if n_max < need:
            risks.append(_finding(
                "RISK-CNT-001", "medium", "片数上限偏紧",
                f"片数上限 {int(n_max)} 片",
                "工程推断：按视场/NA 组合估计至少需要 {0} 片左右（含胶合面）".format(need),
                f"半视场 {_f(half, 1)}°、NA {_f(eff_na)}",
                ["片数估计依赖结构选型；非球面/衍射面可减少片数但加工成本上升"],
                "确认片数是否为硬约束；或允许非球面。"))

    # B9 MTF near diffraction already in A; B10 wide band + small F#
    if fno and fno <= 2.0 and not context.get("monochromatic"):
        risks.append(_finding(
            "RISK-CHR-001", "medium", "大孔径色差负担",
            f"F/# = {_f(fno)}",
            "工程推断：小 F/# 下色球差与倍率色差显著，需要低色散玻璃/荧光结构",
            f"F/#={_f(fno)}",
            [],
            "预留高级玻璃（如萤石类）预算；确认波段宽度。"))

    risks.sort(key=lambda r: SEVERITY_ORDER.get(r["severity"], 9))
    return risks


# --------------------------------------------------------------------------- #
# C. 难度与资源粗评
# --------------------------------------------------------------------------- #

def assess_difficulty(params, context):
    """Ordinal rating with contributing reasons. No pseudo-precise probabilities."""
    contributions = []
    score = 0.0
    na = _val(params, "na")
    fno = _val(params, "f_number")
    eff_na = na if na is not None else (1.0 / (2.0 * fno) if fno and fno > 0 else None)
    if eff_na is not None:
        if eff_na > 0.9:
            s = 30; contributions.append(f"干式 NA {eff_na:g}（近极限）→ +{s}")
        elif eff_na > 0.8:
            s = 22; contributions.append(f"高 NA {eff_na:g} → +{s}")
        elif eff_na > 0.6:
            s = 12; contributions.append(f"NA {eff_na:g} → +{s}")
        else:
            s = 5; contributions.append(f"NA {eff_na:g} → +{s}")
        score += s
    field_deg = _val(params, "field_deg")
    mode = str((params.get("field_mode") or {}).get("value") or "").strip().lower()
    half = (field_deg if mode == "half" else field_deg / 2.0) \
        if (field_deg and mode in ("full", "half", "diagonal")) else None
    if half is not None:
        s = 5 + min(45.0, half)  # 0..50
        contributions.append(f"半视场 {half:g}° → +{s:.0f}")
        score += s
    cell = params.get("wavelengths_nm")
    n_wl = 0
    if isinstance(cell, dict):
        v = cell.get("value")
        if isinstance(v, list):
            n_wl = len(v)
    if n_wl >= 3:
        s = 10; contributions.append(f"多色复消色差要求（{n_wl} 色以上）→ +{s}")
        score += s
    elif n_wl == 0:
        contributions.append("波段未指定（按可见光假设评估）")
    wd = _val(params, "working_distance_mm")
    if wd is not None and wd < 1.0:
        s = 12; contributions.append(f"短工作距离 {wd:g} mm → +{s}")
        score += s
    track = _val(params, "total_track_max_mm")
    efl = _val(params, "efl_mm")
    if track and efl and efl > 0 and track / efl < 1.5:
        s = 12; contributions.append(f"总长/EFL = {track / efl:.2f}（结构紧凑）→ +{s}")
        score += s
    dia = _val(params, "max_diameter_mm")
    if dia is not None and dia <= 4:
        s = 15; contributions.append(f"外径 ≤ {dia:g} mm（微型化）→ +{s}")
        score += s
    mtf_min = _val(params, "mtf_min")
    freq = _val(params, "mtf_freq_lp_mm")
    if mtf_min is not None and mtf_min >= 0.5 and freq:
        s = 12; contributions.append(f"MTF ≥ {mtf_min:g} @{freq:g} lp/mm（高反差要求）→ +{s}")
        score += s
    if (context.get("conjugate")) == "finite":
        s = 6; contributions.append("有限共轭（需要明确的物像关系）→ +6")
        score += s

    # 信息不足时不给评级
    cls = context.get("system_type")
    if not cls:
        return {
            "level": "无法评级", "score": None, "contributions": contributions,
            "reason": "系统类型未识别，无法给出难度评级。请先确认系统类型与核心参数。",
            "resource_note": "",
        }
    if score < 30:
        level, note = "低", "常规课程设计量级，典型结构可直接适配。"
    elif score < 55:
        level, note = "中", "需要认真的结构选型与分阶段优化，课程/小型项目可完成。"
    elif score < 80:
        level, note = "高", "需要专项像差校正与公差预算，接近工程项目。"
    else:
        level, note = "研究级", "多项指标同时逼近物理/工艺极限，需要研究性投入与迭代。"
    resource = {
        "低": "预计 1–2 轮优化；常规库存玻璃；无非球面。",
        "中": "预计 3–5 轮优化；可能用到 1–2 种高级玻璃。",
        "高": "预计多轮分阶段优化；公差敏感；建议做公差分析。",
        "研究级": "需要专项攻关；非球面/特种材料；必须做公差与杂散光分析。",
    }.get(level, "")
    return {
        "level": level, "score": round(score, 1), "contributions": contributions,
        "reason": note, "resource_note": resource,
    }


# --------------------------------------------------------------------------- #
# verdict
# --------------------------------------------------------------------------- #

def evaluate(params: dict, context: dict | None = None) -> dict:
    context = dict(context or {})
    findings = run_level_a(params, context)
    risks = run_level_b(params, context)
    difficulty = assess_difficulty(params, context)

    critical = [f for f in findings if f["severity"] == "critical"]
    high_findings = [f for f in findings if f["severity"] in ("critical", "high")]
    high_risks = [r for r in risks if r["severity"] in ("critical", "high")]

    missing_critical = not context.get("system_type")

    if critical:
        verdict = {
            "status": "conflict",
            "label": "存在已确认的约束冲突",
            "detail": f"{len(critical)} 项物理一致性冲突（{ '；'.join(f['title'] for f in critical) }）。"
                      "冲突解决前，任何设计结果都无法同时满足需求。",
            "next_step": "按 A 级检查逐项修正需求（通常为参数二选一）。",
        }
    elif missing_critical:
        verdict = {
            "status": "insufficient",
            "label": "信息不足，需进一步确认",
            "detail": "系统类型/用途尚未确认，无法给出可靠可行性结论。",
            "next_step": "先补充系统类型、用途与核心参数（视场/孔径/共轭）。",
        }
    elif high_findings or high_risks or difficulty.get("level") in ("高", "研究级"):
        verdict = {
            "status": "risky",
            "label": "有关键风险",
            "detail": f"高风险结论 {len(high_findings) + len(high_risks)} 项，难度评级 {difficulty.get('level')}。",
            "next_step": "逐项确认风险对应的约束是否可放宽；确认后进入初步设计。",
        }
    else:
        verdict = {
            "status": "feasible",
            "label": "初步可行",
            "detail": f"未发现物理冲突；难度评级 {difficulty.get('level')}。"
                      "结论基于需求级检查，不代表最终成像性能。",
            "next_step": "补齐待确认项后生成设计任务书，进入初始结构选择。",
        }
    return {
        "findings": findings,
        "risks": risks,
        "difficulty": difficulty,
        "verdict": verdict,
        "meta": {
            "n_checks_a": 10,
            "lam_um": 0.55,
            "note": "本结果只评审需求本身；无真实模型时不给出任何成像性能预测。",
        },
    }
