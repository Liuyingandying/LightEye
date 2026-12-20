# -*- coding: utf-8 -*-
"""Natural-language optical requirement parsing.

Turns free-form Chinese/English requirements into a normalized spec, then into
a professional design prompt.

Design rule: **never invent a missing number.**  Anything not stated by the user
goes into ``missing`` (must be asked) or ``assumptions`` (a stated default with
its reason).  A spec with a silent guess is worse than no spec.
"""
from __future__ import annotations

import datetime
import re

# --------------------------------------------------------------------------- #
# system class detection
# --------------------------------------------------------------------------- #
# NOTE: order matters — the most specific patterns must be tested first.
# "内窥镜物镜" contains the generic "物镜", so generic-objective patterns must
# never shadow a specific system class (Phase 1 fix: endoscope used to be
# misclassified as a microscope objective).
CLASS_PATTERNS = [
    ("endoscope", [r"内窥镜", r"endoscope", r"腹腔镜", r"胃镜"]),
    ("telescope", [r"望远镜", r"telescope", r"双筒"]),
    ("microscope_objective", [
        r"显微物镜", r"显微", r"microscope\s*objective", r"objective\s*lens",
        r"干式", r"浸[液油水]", r"盖玻片", r"cover\s*glass",
    ]),
    ("imaging_objective", [r"成像物镜", r"成像镜头", r"imaging\s*(?:lens|objective)"]),
    ("camera_lens", [r"照相物镜", r"摄影", r"微单", r"单反",
                     r"广角", r"长焦", r"变焦", r"zoom", r"camera\s*lens"]),
    ("scan_lens", [r"扫描", r"f-?theta", r"fθ", r"激光扫描"]),
    ("spectrograph", [r"光谱仪", r"spectrograph", r"摄谱"]),
]

DEFAULT_WAVELENGTHS = {
    # F, d, C  — the standard visible set, plus e-line as primary for microscopy
    "visible": [486.1327, 546.0740, 587.5618, 656.2725],
    "microscope": [486.1327, 546.0740, 587.5618, 656.2725],
    "single": [587.5618],
}


def _find_class(text: str) -> tuple[str | None, list]:
    hits = []
    for cls, pats in CLASS_PATTERNS:
        for p in pats:
            if re.search(p, text, re.I):
                hits.append((cls, p))
    if not hits:
        return None, []
    # the first class in CLASS_PATTERNS order that matched wins (most specific first)
    order = [c for c, _ in CLASS_PATTERNS]
    hits.sort(key=lambda h: order.index(h[0]))
    return hits[0][0], [h[1] for h in hits]


# --------------------------------------------------------------------------- #
# numeric extraction
# --------------------------------------------------------------------------- #
def _num(patterns, text, cast=float):
    for p in patterns:
        m = re.search(p, text, re.I)
        if m:
            try:
                return cast(m.group(1).replace("×", "").replace("x", ""))
            except Exception:
                continue
    return None


def _field_axis(text: str) -> str:
    """Best-effort axis label; empty when the text does not say."""
    t = text or ""
    if re.search(r"对角(?:线)?视场|diagonal\s*(?:field|fov)", t, re.I):
        return "diagonal"
    if re.search(r"水平(?:方向)?视场|horizontal\s*(?:field|fov)", t, re.I):
        return "horizontal"
    if re.search(r"垂直(?:方向)?视场|vertical\s*(?:field|fov)", t, re.I):
        return "vertical"
    return ""


def _parse_field_angle(text: str):
    """Return (field dict, status) without guessing full/half semantics.

    status: full | half | diagonal | unspecified | None
    """
    t = text or ""
    angle = r"(\d+(?:\.\d+)?)\s*(?:°|度|deg)"
    full = _num([rf"(?:全视场|全角|full\s*(?:field|fov))[^\d]{{0,24}}{angle}"], t)
    half = _num([rf"(?:半视场|半角|half\s*(?:field|fov))[^\d]{{0,24}}{angle}"], t)
    diag = _num([rf"(?:对角(?:线)?视场|diagonal\s*(?:field|fov))[^\d]{{0,24}}{angle}"], t)
    plain = _num([rf"(?:视场|FOV|field)\s*[:：=]?\s*{angle}"], t)
    axis = _field_axis(t)
    if diag is not None:
        return {"type": "diagonal_field_angle", "value_deg": diag,
                "axis": "diagonal"}, "diagonal"
    if full is not None:
        return {"type": "full_field_angle", "value_deg": full, "axis": axis}, "full"
    if half is not None:
        return {"type": "half_field_angle", "value_deg": half, "axis": axis}, "half"
    if plain is not None:
        # "视场 20°" / "水平视场 20°" without full/half: keep the number but
        # do NOT invent a semantic.  The contract question engine must ask.
        return {"type": "unspecified_field_angle", "value_deg": plain, "axis": axis}, "unspecified"
    return None, None


def parse_requirements(text: str) -> dict:
    """Parse a free-form requirement string into a normalized spec."""
    t = text.strip()
    cls, matched = _find_class(t)
    assumptions = []
    missing = []
    efl_derived = False

    # ---- magnification ----
    mag = _num([
        r"(\d+(?:\.\d+)?)\s*[×xX]\s*(?:(?:干式|油浸|水浸|平场|复消色差|消色差|有限共轭|无限共轭)\s*)*(?:显微|物镜|放大|倍|望远镜|目镜|$)",
        r"(\d+(?:\.\d+)?)\s*倍",
        r"magnification\s*[:：=]?\s*(-?\d+(?:\.\d+)?)",
        r"(\d+(?:\.\d+)?)\s*x\s*(?:objective|microscope)",
    ], t)
    # Sign: microscope objectives (finite conjugate) invert; a telescope's
    # stated magnification is the visual |Γ| and must stay positive.
    if mag is not None and mag > 0 and cls in ("microscope_objective", "endoscope"):
        mag = -mag
        assumptions.append(f"放大率取负号（{mag:g}×），表示倒像")

    # ---- NA ----
    na = _num([r"NA\s*[:：=]?\s*(0?\.\d+)", r"数值孔径\s*[:：=]?\s*(0?\.\d+)",
               r"n\.?a\.?\s*[:：=]?\s*(0?\.\d+)"], t)

    # ---- EPD / aperture ----
    epd = _num([r"(?:入瞳直径|入瞳|EPD|通光口径|有效口径)\s*[:：=]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?",
                r"口径\s*[:：=]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)"], t)

    # ---- MTF ----
    mtf_freq = _num([r"MTF\D{0,24}?(\d+(?:\.\d+)?)\s*lp\s*/\s*mm",
                     r"(\d+(?:\.\d+)?)\s*lp\s*/\s*mm"], t)
    mtf_min = _num([r"MTF.{0,40}?(?:≥|>=|不低于|不小于|大于等于|不低)\s*(\d*\.?\d+)",
                    r"(\d*\.?\d+)\s*(?:的)?\s*MTF"], t)

    # ---- distortion / track / element count / RMS spot ----
    dist = _num([r"畸变.{0,24}?(?:≤|<=|不超过|小于等于|不大于|小于)\s*(\d*\.?\d+)",
                 r"畸变.{0,16}?(\d*\.?\d+)\s*%"], t)
    track = _num([r"(?:总长|全长|总长度).{0,16}?(?:≤|<=|不超过|小于等于|不大于|小于|以内)\s*(\d+(?:\.\d+)?)",
                  r"总长.{0,6}?(\d+(?:\.\d+)?)\s*mm"], t)
    elems = _num([r"(?:片数|透镜片数).{0,12}?(?:≤|<=|不超过|小于等于|不大于)\s*(\d+)",
                  r"不超过\s*(\d+)\s*片"], t, cast=int) if re.search(r"片", t) else None
    spot = _num([r"RMS\s*(?:Spot|spot)?\D{0,16}(\d+(?:\.\d+)?)\s*(?:µm|μm|um|微米)"], t)

    # ---- F number ----
    fno = _num([r"[Ff]\s*/\s*(\d+(?:\.\d+)?)", r"[Ff]\s*数\s*[:：=]?\s*(\d+(?:\.\d+)?)",
                r"f-number\s*[:：=]?\s*(\d+(?:\.\d+)?)"], t)

    # ---- EFL ----
    # "管镜焦距 200 mm" is the tube-lens focal length, not the objective EFL.
    efl = _num([r"(?<!管镜)(?:EFL|焦距|focal\s*length)\s*[:：=]?\s*(\d+(?:\.\d+)?)\s*mm",
                r"f\s*=\s*(\d+(?:\.\d+)?)\s*mm"], t)

    # ---- working distance ----
    wd = _num([r"(?:WD|工作距离|working\s*distance)\s*[:：=]?\s*(\d+(?:\.\d+)?)\s*mm"], t)

    # ---- field ----
    field = None
    field, field_status = _parse_field_angle(t)
    if field_status == "unspecified":
        missing.append("视场角语义（全视场 / 半视场 / 对角视场）")
    obj_h = _num([r"(?:物高|object\s*height)\s*[:：=]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)"], t)
    if obj_h is not None:
        field = {"type": "object_height", "value_mm": obj_h}
    img_h = _num([r"(?:像高|image\s*height)\s*[:：=]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)"], t)
    if img_h is not None:
        field = {"type": "image_height", "value_mm": img_h}

    # ---- tube lens ----
    tube = _num([r"(?:管镜|tube\s*lens)(?:\s*焦距)?\s*[:：=]?\s*(\d+(?:\.\d+)?)\s*mm",
                 r"(\d+(?:\.\d+)?)\s*mm\s*(?:的)?\s*(?:管镜|tube\s*lens)"], t)

    # ---- cover glass ----
    cover = None
    if re.search(r"盖玻片|cover\s*glass|干式", t, re.I):
        # The thickness may precede or follow the noun ("0.17 mm 盖玻片",
        # "盖玻片 0.17 mm", "盖玻片厚度 0.17 mm").  Only a stated number is
        # user data; the 0.17 mm default is an assumption when it is absent.
        cg_t = _num([
            r"(?:盖玻片|cover\s*glass)\s*厚(?:度)?\s*(?:为|是|[:：=])?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?",
            r"(?:盖玻片|cover\s*glass)\s*[:：=]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?",
            r"(\d+(?:\.\d+)?)\s*(?:mm|毫米)\s*(?:厚(?:度)?)?\s*(?:的)?\s*(?:盖玻片|cover\s*glass)",
        ], t)
        cover = {"present": True, "thickness_mm": cg_t if cg_t else 0.17,
                 "explicit_thickness": cg_t is not None,
                 "material": "N-BK7"}
        if cg_t is None:
            assumptions.append("盖玻片厚度取 0.17 mm（国标 G 型标准值）")

    # ---- sensor / detector (CCD·CMOS 靶面) ----
    # A stated "CCD 靶面 W × H mm" is the *image-plane* size — it must be
    # recorded as the detector, never as the object-side field or an aperture.
    sensor = None
    m = re.search(
        r"(?:CCD|CMOS|靶面|传感器|探测器|sensor|detector)[^\d]{0,16}"
        r"(\d+(?:\.\d+)?)\s*[×xX]\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)", t, re.I)
    if m:
        sensor = {"width_mm": float(m.group(1)), "height_mm": float(m.group(2)),
                  "description": f"CCD/CMOS {m.group(1)} × {m.group(2)} mm"}
    else:
        m = re.search(
            r"(?:靶面|探测器|传感器)\s*[:：]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)"
            r"(?:\s*[×xX]\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?)?", t)
        if m:
            sensor = {"width_mm": float(m.group(1)),
                      "height_mm": float(m.group(2)) if m.group(2) else None,
                      "description": f"{m.group(1)} mm 探测器"}

    # ---- wavelengths ----
    wls = None
    if re.search(r"可见光|visible|白光", t, re.I):
        wls = DEFAULT_WAVELENGTHS["visible"]
        assumptions.append("波长取 F/d/C 加 587.6 nm 主波长（用户只说'可见光'）")
    else:
        # Support a list such as "486.1327 / 546.074 / 587.5618 / 656.2725 nm"
        # as well as the single "587.6 nm" form.  Only the final entry needs
        # to carry the nm unit.
        found = []
        for m in re.finditer(
                r"(?:\d{3,4}(?:\.\d+)?\s*(?:[/,，、;；]|和|及|与|\s)\s*)*"
                r"\d{3,4}(?:\.\d+)?\s*(?:nm|纳米)", t, re.I):
            nums = [float(x) for x in re.findall(r"\d{3,4}(?:\.\d+)?", m.group(0))]
            for n in nums:
                if 200.0 <= n <= 2000.0 and n not in found:
                    found.append(n)
        if found:
            wls = found
    if not wls:
        wls = DEFAULT_WAVELENGTHS["visible"]
        assumptions.append("未指定波长，默认 F/d/C 可见光波段")

    # ---- microscope MTF frequency assumption ----
    mtf_freq_assumed = False
    if cls == "microscope_objective" and mtf_min is not None and mtf_freq is None:
        mtf_freq = 20.0
        mtf_freq_assumed = True
        assumptions.append(
            "工程假设：MTF 评价频率取 20 lp/mm（项目 100× 显微物镜报告口径；"
            "图像侧截止频率约 34 lp/mm）")

    # ---- derived EFL for microscope ----
    if cls == "microscope_objective" and efl is None and mag and tube:
        efl = round(tube / abs(mag), 4)
        efl_derived = True
        assumptions.append(f"EFL = 管镜焦距 / 倍率 = {tube:g} / {abs(mag):g} = {efl} mm")

    # ---- missing ----
    if cls is None:
        missing.append("系统类型（显微物镜 / 望远镜 / 照相物镜 / 内窥镜 / …）")
    if cls == "microscope_objective":
        if na is None:
            missing.append("物方数值孔径 NA")
        if wd is None:
            missing.append("工作距离 WD")
        if mag is None:
            missing.append("放大率")
    elif cls == "endoscope":
        if wd is None:
            missing.append("工作距离 WD（观察部位与距离）")
        if field is None:
            missing.append("视场（全视场角或像方视场）")
        if fno is None and na is None:
            missing.append("F 数或数值孔径（照明与景深相关）")
        if sensor is None:
            missing.append("探测器规格（靶面尺寸/像元）")
    elif cls == "camera_lens":
        if efl is None:
            missing.append("有效焦距 EFL")
        if fno is None:
            missing.append("F 数")
        if img_h is None and sensor is None:
            missing.append("像高 / 传感器尺寸")
    elif cls == "imaging_objective":
        if efl is None:
            missing.append("有效焦距 EFL")
        if fno is None and na is None:
            missing.append("F 数或 NA")
        if img_h is None and field is None:
            missing.append("视场（角度或像高）")
    elif cls == "telescope":
        if mag is None:
            missing.append("放大率（或物镜/目镜焦距）")
    if field is None:
        missing.append("视场范围（物高 / 半视场角 / 像高）")

    # ---- confidence ----
    n_missing = len(missing)
    confidence = "high" if n_missing == 0 else ("medium" if n_missing <= 2 else "low")

    return {
        "schema_version": "1.0",
        "parsed_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "input_text": text,
        "system_class": cls,
        "system_class_cn": {
            "microscope_objective": "显微物镜", "endoscope": "内窥镜物镜",
            "telescope": "望远镜", "camera_lens": "照相物镜",
            "imaging_objective": "成像物镜",
            "scan_lens": "扫描物镜", "spectrograph": "光谱仪镜头",
        }.get(cls, "未识别"),
        "matched_keywords": matched,
        "magnification": mag,
        "na": na,
        "f_number": fno,
        "epd_mm": epd,
        "efl_mm": efl,
        "efl_derived": efl_derived,
        "working_distance_mm": wd,
        "field": field,
        "tube_lens_focal_mm": tube,
        "cover_glass": cover,
        "sensor": sensor,
        "wavelengths_nm": wls,
        "mtf_freq_lp_mm": mtf_freq,
        "mtf_freq_assumed": mtf_freq_assumed,
        "mtf_min": mtf_min,
        "distortion_max_pct": dist,
        "track_max_mm": track,
        "element_count_max": elems,
        "spot_rms_max_um": spot,
        "assumptions": assumptions,
        "missing": missing,
        "confidence": confidence,
        "note": ("缺失项必须向用户确认；假设项已在 assumptions 中写明理由。"
                 "不要用编造的数值填补缺失项。"),
    }


# --------------------------------------------------------------------------- #
# design prompt
# --------------------------------------------------------------------------- #
CLASS_STRUCTURE = {
    "microscope_objective": {
        "structure": "反远距前组 + 场平后组（大 NA 干式物镜的典型结构）",
        "seed": ["Zemax 官方示例 Objectives 目录",
                 "ZEBASE 库 microscope_100x/research/zebase_zmx/",
                 "专利处方 microscope_100x/research/02_patent_prescriptions.json"],
        "acceptance": [
            ("轴上 RMS 光斑", "≤ 0.5 µm", "主波长，视场 0"),
            ("边缘视场 RMS 光斑", "≤ 2.0 µm", "主波长，最大视场"),
            ("MTF @ 20 lp/mm", "≥ 0.30", "全视场"),
            ("最大像散", "≤ 2.0 mm", "全视场"),
            ("最大畸变", "≤ 1.0 %", "全视场"),
        ],
    },
    "camera_lens": {
        "structure": "双高斯 / 天塞 / 反远距（按 F 数与视场选择）",
        "seed": ["Zemax 官方示例 Sequential 目录", "ZEBASE 库"],
        "acceptance": [
            ("MTF @ 传感器 Nyquist", "≥ 0.30", "全视场"),
            ("相对照度", "≥ 50 %", "边缘视场"),
            ("最大畸变", "≤ 2.0 %", "全视场"),
        ],
    },
    "telescope": {
        "structure": "开普勒式（物镜 + 目镜），应为无焦系统",
        "seed": ["Zemax 官方示例", "ZEBASE 库"],
        "acceptance": [
            ("轴上波前 RMS", "≤ λ/14", "主波长"),
            ("出瞳距离", "≥ 15 mm", "—"),
        ],
    },
    "endoscope": {
        "structure": "反远距 + 中继（大视场、短总长、小外径）",
        "seed": ["ZEBASE 库 endoscope 分类", "专利处方"],
        "acceptance": [
            ("相对照度", "≥ 30 %", "边缘视场"),
            ("最大外径", "按规格", "—"),
        ],
    },
}


def design_prompt(spec: dict) -> str:
    """Generate the first-round design prompt from a parsed spec."""
    cls = spec.get("system_class")
    info = CLASS_STRUCTURE.get(cls, {
        "structure": "待定（需先确认系统类型）",
        "seed": ["Zemax 官方示例", "ZEBASE 库"],
        "acceptance": [],
    })
    L = []
    A = L.append
    A(f"# 光学设计任务：{spec.get('system_class_cn') or '未识别系统'}")
    A("")
    A("## 目标")
    A("")
    A(f"设计一个 {spec.get('system_class_cn') or '光学系统'}"
      + (f"，放大率 {spec['magnification']:g}×" if spec.get("magnification") else "")
      + (f"，NA {spec['na']:g}" if spec.get("na") else "")
      + (f"，F/{spec['f_number']:g}" if spec.get("f_number") else "")
      + "。")
    A("")

    A("## 规格")
    A("")
    A("| 参数 | 值 | 单位 | 来源 |")
    A("|---|---|---|---|")
    rows = [
        ("系统类型", spec.get("system_class_cn"), "—", "用户指定" if cls else "**未识别**"),
        ("放大率", spec.get("magnification"), "×", "用户指定"),
        ("物方 NA", spec.get("na"), "—", "用户指定"),
        ("F 数", spec.get("f_number"), "—", "用户指定"),
        ("EFL", spec.get("efl_mm"), "mm", "用户指定或推算"),
        ("工作距离", spec.get("working_distance_mm"), "mm", "用户指定"),
        ("管镜焦距", spec.get("tube_lens_focal_mm"), "mm", "用户指定"),
        ("视场", (spec.get("field") or {}).get("value_mm")
         or (spec.get("field") or {}).get("value_deg"), "mm / °", "用户指定"),
        ("波长", ", ".join(str(w) for w in spec.get("wavelengths_nm") or []), "nm", "用户指定或假设"),
    ]
    for name, val, unit, src in rows:
        if val is None:
            continue
        A(f"| {name} | {val} | {unit} | {src} |")
    cg = spec.get("cover_glass")
    if cg:
        A(f"| 盖玻片 | {cg.get('thickness_mm')} mm {cg.get('material')} | — | 假设 |")
    A("")

    if spec.get("assumptions"):
        A("## 假设（需确认）")
        A("")
        for a in spec["assumptions"]:
            A(f"- {a}")
        A("")

    if spec.get("missing"):
        A("## 缺失信息（必须补充）")
        A("")
        for m in spec["missing"]:
            A(f"- {m}")
        A("")
        A("> **在补齐这些信息之前，不要开始优化。**"
          "缺失的规格会让设计方向完全错误。")
        A("")

    A("## 初始结构建议")
    A("")
    A(f"**结构类型**：{info['structure']}")
    A("")
    A("**种子模型来源**（按优先级）：")
    for i, s in enumerate(info["seed"], 1):
        A(f"{i}. {s}")
    A("")
    A("> 不要从零开始画透镜。光学设计是「选种子 → 适配 → 优化」，不是「凭空生成」。")
    A("")

    A("## 约束")
    A("")
    A("| 约束 | 值 | 理由 |")
    A("|---|---|---|")
    A("| 边缘厚度 | ≥ 0.3 mm | 可加工 |")
    A("| 中心厚度 | ≥ 0.5 mm | 可加工 |")
    A("| 曲率半径/半口径 | ≥ 1.5 | 可加工 |")
    A("| 玻璃种类 | ≤ 6 种 | 成本 |")
    A("")

    if info["acceptance"]:
        A("## 验收标准")
        A("")
        A("| 指标 | 目标 | 测量条件 |")
        A("|---|---|---|")
        for name, target, cond in info["acceptance"]:
            A(f"| {name} | {target} | {cond} |")
        A("")

    A("## 设计流程")
    A("")
    A("1. 选种子模型，适配到目标规格（缩放、改 F/#、改视场）")
    A("2. 采集基线数据（`mcp__optics__ingest_model`）")
    A("3. 审查结构合理性（`review`）")
    A("4. 分阶段优化（可行性 → 轴上 → 轴外 → 平衡）")
    A("5. 每阶段采集数据并对比")
    A("6. 生成报告")
    A("")
    A("---")
    A("")
    A(f"*置信度：{spec.get('confidence')}。"
      f"缺失 {len(spec.get('missing') or [])} 项，假设 {len(spec.get('assumptions') or [])} 项。*")
    return "\n".join(L)


def format_text(spec: dict) -> str:
    return design_prompt(spec)
