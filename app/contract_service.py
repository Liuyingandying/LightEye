"""Unified contract service (Phase 1).

Single owner of every requirement-level computation — the web frontend no
longer duplicates the parse/review logic (closes the 1.2 double-truth risk):

* NL parsing  → ``knowledge.requirements`` (the copilot knowledge layer, used
  as-is so the desktop and the CLI share one parser);
* clarification → a per-class question catalog with route-relevant ordering
  (one question at a time in Guided mode);
* feasibility  → ``knowledge.feasibility`` (deterministic formulas first);
* prompts      → stage-tagged compilation straight from the contract, so every
  number in a generated prompt traces back to a contract cell.

The service is **stateless**: every call receives the current contract JSON
and returns the (possibly updated) contract plus the call result.  Mutating
calls with ``save=True`` persist through ``design_contract.save_contract``.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from . import design_contract as DC

# --------------------------------------------------------------------------- #
# knowledge layer import (resources/copilot ships with the app)
# --------------------------------------------------------------------------- #

_knowledge_ready = False


def _load_knowledge():
    global _knowledge_ready
    if _knowledge_ready:
        return True
    from . import config
    if config.ensure_copilot_path() is None:
        return False
    _knowledge_ready = True
    return True


def parse_rules(text: str) -> dict:
    """Rule-based parse via the knowledge layer. Raises RuntimeError if absent."""
    if not _load_knowledge():
        raise RuntimeError("知识层不可用（resources/copilot 缺失）")
    from knowledge import requirements as K
    return K.parse_requirements(text)


# --------------------------------------------------------------------------- #
# parameter registry
# --------------------------------------------------------------------------- #

PARAM_LABELS = {
    "system_type": "系统类型", "conjugate": "共轭", "efl_mm": "有效焦距 EFL",
    "f_number": "F 数", "epd_mm": "入瞳直径 EPD", "na": "数值孔径 NA",
    "magnification": "放大率", "field_mode": "视场语义", "field_deg": "视场角",
    "field_axis": "视场方向", "object_height_mm": "物高", "image_height_mm": "像高",
    "wavelengths_nm": "波段", "band": "波段", "sensor": "探测器",
    "sensor_width_mm": "靶面宽", "sensor_height_mm": "靶面高",
    "sensor_diagonal_mm": "靶面对角线", "pixel_pitch_um": "像元尺寸",
    "working_distance_mm": "工作距离", "cover_glass_mm": "盖玻片厚度",
    "mtf_freq_lp_mm": "MTF 频率", "mtf_min": "MTF 下限",
    "distortion_max_pct": "畸变上限", "track_max_mm": "总长上限",
    "element_count_max": "片数上限", "spot_rms_max_um": "RMS Spot 上限",
    "max_diameter_mm": "最大外径", "exit_pupil_mm": "出瞳直径",
    "relative_illumination_min_pct": "相对照度下限",
    "object_distance_mm": "物距", "image_distance_mm": "像距",
    "immersion": "浸液介质", "primary_wavelength_um": "主波长",
    "tube_lens_focal_mm": "管镜焦距",
}

SOURCE_CN = {
    "user_specified": "用户指定", "derived": "推算", "assumed": "假设",
    "suggested": "建议", "measured": "实测", "unknown": "未提供",
}

_PARAM_ORDER = [
    "system_type", "conjugate", "magnification", "na", "f_number", "epd_mm",
    "efl_mm", "object_distance_mm", "image_distance_mm", "working_distance_mm",
    "field_mode", "field_deg", "field_axis", "object_height_mm", "image_height_mm",
    "band", "wavelengths_nm", "sensor", "sensor_width_mm", "sensor_height_mm",
    "sensor_diagonal_mm", "pixel_pitch_um", "immersion", "cover_glass_mm",
    "tube_lens_focal_mm", "exit_pupil_mm", "mtf_freq_lp_mm", "mtf_min",
    "distortion_max_pct", "spot_rms_max_um", "relative_illumination_min_pct",
    "track_max_mm", "element_count_max", "max_diameter_mm",
]


# --------------------------------------------------------------------------- #
# parse → contract
# --------------------------------------------------------------------------- #

_OVERWRITABLE = ("unknown", "suggested", "assumed", "derived")


def _set_param(contract: dict, key: str, value: Any, unit: str, source: str,
               evidence: str, confirmed: bool = False,
               overwrite_user: bool = False) -> bool:
    """Set a parameter cell unless a confirmed user value already exists."""
    if value is None or value == "" or value == []:
        return False
    existing = contract["parameters"].get(key)
    if existing and isinstance(existing, dict):
        if existing.get("source") == "user_specified" and existing.get("confirmed") \
                and not overwrite_user:
            return False
        if existing.get("source") == "user_specified" and not overwrite_user \
                and source != "user_specified":
            return False
    contract["parameters"][key] = DC.new_cell(
        value, unit or DC.PARAM_UNITS.get(key, ""), source, evidence, confirmed)
    return True


def _infer_conjugate(spec: dict, text: str) -> tuple[str, str]:
    """(conjugate, reason) — honest inference, marked derived."""
    t = text or ""
    if re.search(r"有限共轭|有限远|共轭距", t):
        return "finite", "原文明确提到有限共轭/共轭距"
    if re.search(r"无限共轭|无限远|物方无限", t):
        return "infinite", "原文明确提到无限共轭"
    cls = spec.get("system_class")
    if cls == "telescope":
        return "afocal", "望远镜为无焦系统（推算）"
    if cls in ("microscope_objective", "endoscope"):
        return "finite", "显微/内窥镜物镜为有限共轭成像（推算）"
    if spec.get("field", {}) and isinstance(spec.get("field"), dict) \
            and spec["field"].get("type") == "semi_field_angle":
        return "infinite", "以视场角定义视场，通常为无限共轭（推算）"
    return "", ""


def apply_parse(contract: dict, text: str, source_label: str = "rules",
                model: str = "") -> tuple[dict, list[str]]:
    """Parse ``text`` and merge into the contract.  Returns (contract, notes).

    Never overwrites a confirmed user value; assumption-backed defaults are
    recorded as ``assumed`` with their reason in evidence.
    """
    contract = DC.normalize(contract)
    text = str(text or "").strip()
    notes: list[str] = []
    if not text:
        return contract, ["输入为空，未解析"]
    spec = parse_rules(text)

    contract.setdefault("raw_inputs", [])
    contract["raw_inputs"].append({"text": text, "time": _now_str(), "origin": source_label})

    cls = spec.get("system_class") or ""
    if cls and not contract.get("system_class"):
        contract["system_class"] = cls
        contract["system_type"] = spec.get("system_class_cn") or DC.SYSTEM_CLASS_CN.get(cls, cls)
    elif cls and contract.get("system_class") != cls:
        # a re-parse with a different class is recorded, not silently applied
        notes.append(f"识别类型 {spec.get('system_class_cn')} 与已有 {contract.get('system_type')} 不同，保留原判定；可用专家模式修改")

    conj, conj_why = _infer_conjugate(spec, text)
    if conj and not contract.get("conjugate"):
        contract["conjugate"] = conj
        notes.append(f"共轭：{conj}（{conj_why}）")

    ev = "需求原文提取"
    if spec.get("magnification") is not None:
        _set_param(contract, "magnification", float(spec["magnification"]), "×",
                   "user_specified", ev)
    if spec.get("na") is not None:
        _set_param(contract, "na", float(spec["na"]), "", "user_specified", ev)
    if spec.get("f_number") is not None:
        _set_param(contract, "f_number", float(spec["f_number"]), "", "user_specified", ev)
    if spec.get("epd_mm") is not None:
        _set_param(contract, "epd_mm", float(spec["epd_mm"]), "mm", "user_specified", ev)
    if spec.get("efl_mm") is not None:
        if spec.get("efl_derived"):
            _set_param(contract, "efl_mm", float(spec["efl_mm"]), "mm",
                       "derived", "由管镜焦距 / 倍率推导", confirmed=False)
        else:
            _set_param(contract, "efl_mm", float(spec["efl_mm"]), "mm", "user_specified", ev)
    if spec.get("working_distance_mm") is not None:
        _set_param(contract, "working_distance_mm", float(spec["working_distance_mm"]),
                   "mm", "user_specified", ev)
    if spec.get("tube_lens_focal_mm") is not None:
        _set_param(contract, "tube_lens_focal_mm", float(spec["tube_lens_focal_mm"]),
                   "mm", "user_specified", ev)
    for key, unit in (("mtf_freq_lp_mm", "lp/mm"), ("mtf_min", ""),
                      ("distortion_max_pct", "%"), ("track_max_mm", "mm"),
                      ("element_count_max", "片"), ("spot_rms_max_um", "µm")):
        if spec.get(key) is not None:
            if key == "mtf_freq_lp_mm" and spec.get("mtf_freq_assumed"):
                _set_param(contract, key, float(spec[key]), unit, "assumed",
                           "工程假设：沿用项目 100× 显微物镜报告 MTF 评价频率 "
                           "20 lp/mm（图像侧截止频率约 34 lp/mm）",
                           confirmed=False)
            else:
                _set_param(contract, key, float(spec[key]), unit, "user_specified", ev)

    field = spec.get("field") or {}
    ftype = field.get("type")
    axis = str(field.get("axis") or "").strip().lower()
    if ftype in ("semi_field_angle", "half_field_angle"):
        _set_param(contract, "field_mode", "half", "", "user_specified", "原文为半视场语义")
        _set_param(contract, "field_deg", float(field.get("value_deg")), "°", "user_specified", ev)
        if axis:
            _set_param(contract, "field_axis", axis, "", "user_specified", "原文视场方向")
    elif ftype == "full_field_angle":
        _set_param(contract, "field_mode", "full", "", "user_specified", "原文为全视场语义")
        _set_param(contract, "field_deg", float(field.get("value_deg")), "°", "user_specified", ev)
        if axis:
            _set_param(contract, "field_axis", axis, "", "user_specified", "原文视场方向")
    elif ftype == "diagonal_field_angle":
        # "对角视场 N°" is read as the full diagonal field; half-angle = N/2.
        _set_param(contract, "field_mode", "full", "", "user_specified",
                   "原文为对角视场（按全对角语义）")
        _set_param(contract, "field_deg", float(field.get("value_deg")), "°", "user_specified", ev)
        _set_param(contract, "field_axis", "diagonal", "", "user_specified", "原文为对角视场")
    elif ftype == "unspecified_field_angle":
        # Keep the number (it is user data) but do not invent full/half.
        _set_param(contract, "field_deg", float(field.get("value_deg")), "°",
                   "user_specified", "原文只给出视场角数值，未说明全/半/对角")
        if axis:
            _set_param(contract, "field_axis", axis, "", "user_specified", "原文视场方向")
        contract.setdefault("pending", [])
        if not any(p.get("key") == "field_mode" for p in contract["pending"]):
            contract["pending"].append({
                "key": "field_mode",
                "question": "这个视场角是全视场、半视场还是对角视场？",
                "why": "全/半/对角语义不同，像高与视场检查会相差 2 倍；不能靠数值猜测",
                "priority": 90,
            })
    elif ftype == "object_height":
        _set_param(contract, "object_height_mm", float(field.get("value_mm")), "mm",
                   "user_specified", ev)
    elif ftype == "image_height":
        _set_param(contract, "image_height_mm", float(field.get("value_mm")), "mm",
                   "user_specified", ev)

    sensor = spec.get("sensor") or {}
    if sensor.get("width_mm") is not None:
        _set_param(contract, "sensor_width_mm", float(sensor["width_mm"]), "mm",
                   "user_specified", "探测器靶面尺寸（原文提取）")
    if sensor.get("height_mm") is not None:
        _set_param(contract, "sensor_height_mm", float(sensor["height_mm"]), "mm",
                   "user_specified", "探测器靶面尺寸（原文提取）")
    if sensor.get("description"):
        _set_param(contract, "sensor", str(sensor["description"]), "", "user_specified", ev)

    cover = spec.get("cover_glass") or {}
    if cover.get("present"):
        # A thickness taken from the user's own text is user data, even if it
        # never received a second confirmation.  Only the silent 0.17 mm
        # default is an engineering assumption.
        explicit = bool(cover.get("explicit_thickness"))
        _set_param(contract, "cover_glass_mm", float(cover.get("thickness_mm") or 0.17), "mm",
                   "user_specified" if explicit else "assumed",
                   "原文提取" if explicit else "默认 G 型盖玻片 0.17 mm（假设，可修改）",
                   confirmed=explicit)

    wls = spec.get("wavelengths_nm")
    if wls:
        assumed = any("默认" in a or "未指定" in a for a in (spec.get("assumptions") or []))
        _set_param(contract, "wavelengths_nm", [float(w) for w in wls], "nm",
                   "assumed" if assumed else "user_specified",
                   "可见光默认 F/d/C（假设，可修改）" if assumed else ev,
                   confirmed=not assumed)

    for a in spec.get("assumptions") or []:
        contract.setdefault("assumptions", []).append({
            "key": "text", "label": "假设", "value": str(a), "unit": "", "reason": str(a)})
    contract["assumptions"] = contract["assumptions"][-20:]

    contract.setdefault("pending", [])
    for m in spec.get("missing") or []:
        key = _missing_key(m)
        if not key:
            continue
        cell = contract["parameters"].get(key) or {}
        if cell.get("value") not in (None, "", []):
            continue  # already answered by this parse (e.g. field_deg present)
        if not any(p.get("key") == key for p in contract["pending"]):
            contract["pending"].append({
                "key": key, "question": m, "why": "需求解析未从原文找到该条件",
                "priority": 50,
            })
    contract.setdefault("provenance", {})
    contract["provenance"]["parse_source"] = source_label
    contract["provenance"]["parse_model"] = model or ""
    contract["provenance"]["ai_used"] = source_label == "ai"
    if notes:
        contract.setdefault("conversation", []).append({
            "role": "assistant", "time": _now_str(), "text": "；".join(notes)})
    return sync_pending(contract), notes


def _missing_key(text_cn: str) -> str:
    table = [
        ("系统类型", "system_type"), ("F 数", "f_number"), ("数值孔径", "na"),
        ("NA", "na"), ("放大率", "magnification"), ("工作距离", "working_distance_mm"),
        ("视场", "field_deg"), ("像高", "image_height_mm"),
        ("传感器", "sensor"), ("探测器", "sensor"), ("焦距", "efl_mm"),
    ]
    for pat, key in table:
        if pat in text_cn:
            return key
    return ""


def apply_ai(contract: dict, ai: dict) -> tuple[dict, list[str]]:
    """Normalize a real AI response into contract cells (source=ai-extracted user_specified)."""
    contract = DC.normalize(contract)
    notes: list[str] = []
    if not isinstance(ai, dict):
        return contract, ["AI 响应不是对象"]
    text = str(ai.get("_raw_text") or "")
    if text:
        contract.setdefault("raw_inputs", []).append(
            {"text": text, "time": _now_str(), "origin": "ai"})
    num = lambda k: float(ai[k]) if isinstance(ai.get(k), (int, float)) else None  # noqa: E731
    ev = "AI 解析（以用户复核为准）"
    if isinstance(ai.get("system_type"), str) and ai["system_type"]:
        cn = ai["system_type"]
        contract["system_type"] = cn
        contract["system_class"] = DC.CN_TO_CLASS.get(cn, "other" if cn else "")
    conj = str(ai.get("conjugate") or "")
    if conj in ("infinite", "finite", "afocal"):
        contract["conjugate"] = conj
    m = num("magnification")
    if m:
        _set_param(contract, "magnification", m, "×", "user_specified", ev)
    for k in DC.NUMERIC_KEYS:
        if k == "magnification":
            continue
        v = num(k)
        if v is not None:
            _set_param(contract, k, v, DC.PARAM_UNITS.get(k, ""), "user_specified", ev)
    if ai.get("field_mode") in ("full", "half"):
        _set_param(contract, "field_mode", ai["field_mode"], "", "user_specified", ev)
    if isinstance(ai.get("wavelengths_nm"), list) and ai["wavelengths_nm"]:
        _set_param(contract, "wavelengths_nm",
                   [float(x) for x in ai["wavelengths_nm"] if isinstance(x, (int, float))],
                   "nm", "user_specified", ev)
    for key in ("sensor", "immersion", "band", "field_axis"):
        if isinstance(ai.get(key), str) and ai[key]:
            _set_param(contract, key, ai[key], "", "user_specified", ev)
    for key in ("application", "usage_purpose"):
        if isinstance(ai.get(key), str) and ai[key]:
            contract[key] = ai[key]
    for item in ai.get("hard_constraints") or []:
        contract.setdefault("hard_constraints", []).append({
            "key": "text", "label": "硬约束", "value": str(item), "unit": "",
            "source": "user_specified", "evidence": "AI 解析（以用户复核为准）"})
    for item in ai.get("assumptions") or []:
        contract.setdefault("assumptions", []).append({
            "key": "text", "label": "假设", "value": str(item), "unit": "", "reason": str(item)})
    contract.setdefault("provenance", {})
    contract["provenance"]["parse_source"] = "ai"
    contract["provenance"]["parse_model"] = str(ai.get("_model") or "")
    contract["provenance"]["ai_used"] = True
    return sync_pending(contract), notes


def _now_str() -> str:
    from datetime import datetime
    return datetime.now().isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# question engine (Guided mode — one question at a time)
# --------------------------------------------------------------------------- #

def _q(key, question, why, qtype="number", unit="", choices=None, route_note=""):
    return {"key": key, "question": question, "why": why, "type": qtype,
            "unit": unit, "choices": choices or [], "route_note": route_note}


QUESTION_CATALOGS = {
    "telescope": [
        _q("usage_purpose", "望远镜的主要用途是目视观察还是摄影成像？",
           "用途决定技术路线：目视需要目镜/出瞳设计（无焦系统），摄影需要镜像面与法兰/探测器约束，两者验收指标完全不同。",
           "choice", "",
           ["目视观察（月球环形山）", "摄影成像（接相机/手机）", "两者兼有"],
           "目视 → 开普勒/伽利略 + 目镜；摄影 → 物镜 + 镜像面（需按有限焦距系统验收）"),
        _q("magnification", "期望的目视放大率是多少（×）？",
           "放大率 Γ = f_物/f_目。注意：分辨率由物镜口径决定，放大率只是把已分辨的细节放大到人眼可辨；过高倍率只会让像变暗变糊。",
           "number", "×", [],
           "决定物镜与目镜焦距配比；口径未定时需与口径联合确认"),
        _q("epd_mm", "物镜通光口径（有效口径）大概是多少（mm）？",
           "口径 D 决定衍射分辨极限（θ ≈ 1.22 λ/D，口径越大分辨越细）与集光力（∝D²）；也直接决定成本与体积。",
           "number", "mm", [],
           "与放大率共同决定出瞳直径 d = D/Γ；口径不足时倍率再高也分辨不出新细节"),
        _q("field_deg", "需要的视场有多大（全视场角，°）？",
           "观察月球主体约需 0.5°–1°；更大视场便于寻星但边缘像差负担上升。",
           "number", "°", [],
           "视场角决定目镜型式与边缘像差预算"),
        _q("exit_pupil_mm", "对出瞳距离有要求吗（mm，目视时眼睛到目镜的距离）？",
           "戴眼镜观察通常需要 ≥ 15 mm；出瞳直径 D/Γ 约 2–7 mm 亮度最佳。",
           "number", "mm", [],
           "决定目镜焦距与镜目距结构"),
    ],
    "endoscope": [
        _q("working_distance_mm", "物镜到胃壁的观察距离（工作距离）大约是多少（mm）？",
           "有限共轭物镜的核心参数：与视场、口径共同决定结构；胃壁观察通常数毫米到数十毫米。",
           "number", "mm", [],
           "有限共轭系统的像高/放大率由真实物像距离决定，不能套用无限共轭公式"),
        _q("field_deg", "需要的全视场角是多少（°）？",
           "胃壁检查通常 70°–140°；视场越大，边缘照度与像差校正越难。",
           "number", "°", [],
           "大于 90° 需要超广角（负前组）结构，路线完全不同"),
        _q("max_diameter_mm", "插入部/物镜外径上限是多少（mm）？",
           "外径限制透镜最大口径与片数，是内窥镜最紧的机械约束。",
           "number", "mm", [],
           "≤ 3 mm 时需要高折射率小口径方案，像质预算要相应调整"),
        _q("f_number", "对 F 数（光圈）有要求吗？",
           "F 数决定集光量（照明源在内）与景深；内窥镜常用 F/3–F/6。",
           "number", "", [],
           "决定照度预算与景深；与传感器灵敏度联动"),
        _q("pixel_pitch_um", "CCD 像元尺寸是多少（µm）？",
           "像元决定奈奎斯特频率（1/(2·pitch)）与所需 MTF 评定频率。",
           "number", "µm", [],
           "靶面 1.2 × 1.2 mm 已记录；像元决定分辨率验收频率"),
    ],
    "microscope_objective": [
        _q("magnification", "放大率是多少（×）？", "与管镜焦距一起决定物镜焦距 f = 管镜/|Γ|。",
           "number", "×", [], "决定 NA/焦距组合"),
        _q("na", "物方数值孔径 NA 是多少？", "NA 决定分辨率（0.61λ/NA）与结构复杂度。",
           "number", "", [], "NA>0.9 接近干式极限"),
        _q("working_distance_mm", "工作距离要求（mm）？", "决定前组结构与是否需要长工作距离修正。",
           "number", "mm", [], "短 WD 与高 NA 相互制约"),
        _q("cover_glass_mm", "是否在盖玻片后观察（厚度 mm）？", "0.17 mm 盖玻片引入球差需校正。",
           "number", "mm", [], "决定前片设计"),
        _q("tube_lens_focal_mm", "管镜焦距（mm，如 200）？", "显微系统标准管镜 180/200 mm。",
           "number", "mm", [], "决定物镜焦距"),
    ],
    "camera_lens": [
        _q("efl_mm", "焦距是多少（mm）？", "决定视角与体积。",
           "number", "mm", [], "决定结构选型（广角/标准/长焦）"),
        _q("f_number", "最大光圈 F 数？", "决定口径与照度。",
           "number", "", [], "小 F# 大孔径，色差负担上升"),
        _q("sensor", "探测器规格（型号或靶面尺寸）？", "决定像高与 MTF 频率。",
           "text", "", [], "像圆必须覆盖对角线"),
        _q("field_deg", "全视场角（°，可选）？", "与焦距/像高互相约束。",
           "number", "°", [], "与像高校验"),
    ],
}

QUESTION_CATALOGS["imaging_objective"] = QUESTION_CATALOGS["camera_lens"]

GENERIC_FIRST_QUESTION = _q(
    "system_type", "这个光学系统是用来做什么的？（例如：望远镜观察月球 / 内窥镜观察胃壁 / 显微物镜 / 照相物镜…）",
    "系统类型决定后续所有问题的方向与设计路线。",
    "text", "", [],
    "识别类型后，澄清问题会按该类系统的关键缺口逐项提出")


def _unanswered_questions(contract: dict) -> list[dict]:
    """Catalog order is shared by every mode and explanation profile."""
    cls = contract.get("system_class") or ""
    params = contract["parameters"]

    def answered(key: str) -> bool:
        cell = params.get(key)
        return bool(cell and cell.get("value") not in (None, "", []))

    if not cls:
        return [GENERIC_FIRST_QUESTION]
    out = []
    # A number alone does not define full/half/diagonal field semantics.
    if answered("field_deg") and not answered("field_mode"):
        out.append(_q("field_mode", "这个视场角是全视场、半视场还是对角视场？",
                      "全/半/对角语义不同，像高和视场检查会相差 2 倍；不能靠数值猜测。",
                      "choice", "", ["全视场", "半视场", "对角视场"],
                      "全视场/半视场按水平或垂直方向；对角视场按靶面对角线"))
    for q in QUESTION_CATALOGS.get(cls, []):
        if q["key"] == "usage_purpose" and contract.get("usage_purpose"):
            continue
        if not answered(q["key"]):
            out.append(q)
    if not answered("mtf_min") and not answered("spot_rms_max_um"):
        out.append(_q("mtf_min", "需要什么样的成像质量目标？（如 MTF ≥ 0.3 @ 50 lp/mm，或 RMS Spot ≤ 5 µm）",
                      "没有像质目标就无法验收；目标应来自用途（人眼观察/探测器分辨），不是拍脑袋。",
                      "number", "", [],
                      "写入验收标准；未设定时提示词会如实标注'未设定'"))
    return out


def _deferred_keys(contract: dict) -> set[str]:
    """Replay append-only events; pending remains the existing missing-item list."""
    keys: set[str] = set()
    for item in contract.get("conversation") or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "")
        if item.get("event") == "question_deferred" and key:
            keys.add(key)
        elif item.get("event") in ("question_answered", "questions_resumed"):
            if key:
                keys.discard(key)
            elif item.get("event") == "questions_resumed":
                keys.clear()
    return keys


def _queue_pending(contract: dict) -> list[dict]:
    """Project pending confirmations from the live, actionable question queue.

    ``pending`` used to be an append-only parser list, so a key the parser
    called missing could survive after it was answered, or could refer to a
    condition the system type never asks about.  That produced a non-zero
    pending count with no executable next action.  The queue is now the single
    source: every pending item is a question the assistant can still ask, and
    a deferred item is still visible but not re-asked.
    """
    deferred = _deferred_keys(contract)
    out: list[dict] = []
    for question in _unanswered_questions(contract):
        key = question["key"]
        deferred_now = key in deferred
        out.append({
            "key": key,
            "question": question["question"],
            "why": "用户选择稍后确认" if deferred_now else (question.get("why") or "尚未确认"),
            "priority": 40.0 if deferred_now else 50.0,
        })
    return out


def sync_pending(contract: dict) -> dict:
    """Replace stale pending entries with the live question-queue projection."""
    contract["pending"] = _queue_pending(contract)
    return contract


def _question_event(contract: dict, event: str, key: str, text: str, **data) -> None:
    contract.setdefault("conversation", []).append({
        "role": "assistant", "time": _now_str(), "event": event,
        "key": key, "text": text, **data})


_SUGGESTED_DEFAULTS = {
    ("endoscope", "working_distance_mm"): (15, "mm", "内窥镜胃壁观察通常为数毫米到数十毫米；15 mm 仅作起始假设，需按实际观察距离修改"),
    ("endoscope", "f_number"): (4, "", "内窥镜常用 F/3–F/6；F/4 仅作照度与景深权衡的起始假设"),
    ("microscope_objective", "cover_glass_mm"): (0.17, "mm", "常见标准盖玻片厚度为 0.17 mm；仅在确实使用该规格盖玻片时采用"),
    ("microscope_objective", "tube_lens_focal_mm"): (200, "mm", "常见显微管镜焦距为 180/200 mm；200 mm 仅为候选，需按配套管镜确认"),
}

_PLAIN_EXPLANATIONS = {
    "system_type": "先说明用来观察或拍摄什么，才能判断还需要哪些条件。",
    "usage_purpose": "用眼睛看和接相机拍照需要不同的结构，请先选主要用途。",
    "magnification": "这个数表示希望把目标放大多少倍；倍率要和口径一起选择。",
    "epd_mm": "这是收集光线的有效口径，会影响能看清多细的细节和设备大小。",
    "efl_mm": "焦距影响能拍多宽的范围，也影响镜头的尺寸。",
    "f_number": "光圈影响画面亮度和清晰范围，需要结合照明与探测器选择。",
    "na": "数值孔径表示收光能力，会影响分辨细节的能力与设计难度。",
    "working_distance_mm": "请估计镜头前端到被观察物体的距离，它会直接影响结构选择。",
    "field_deg": "视场表示一次能看到多大的范围；范围越大，边缘成像通常越难做好。",
    "field_mode": "同一个角度可能指整个范围或一半范围，请确认含义，避免计算差一倍。",
    "sensor": "探测器的尺寸决定镜头需要覆盖多大的画面。",
    "pixel_pitch_um": "每个像素有多大，会影响需要检查多细的图像细节。",
    "max_diameter_mm": "请给出镜头能占用的最大直径，便于选择装得下的结构。",
    "cover_glass_mm": "盖玻片会改变光路；请按实际使用的厚度填写。",
    "tube_lens_focal_mm": "物镜需要与配套管镜一起工作，请优先填写设备的实际规格。",
    "exit_pupil_mm": "出瞳直径影响观察时的亮度与眼瞳匹配",
    "mtf_min": "请说明怎样才算看得清或拍得清；验收标准需要由用途确定。",
}


def _decorate_question(contract: dict, question: dict,
                       assistant_context: dict | None) -> dict:
    q = dict(question)
    if not _unified_context(assistant_context):
        return q
    if not _load_knowledge():
        raise RuntimeError("知识层不可用")
    from knowledge.prompt_compiler import assistant_profile
    profile = assistant_profile(assistant_context)
    depth = profile["explanation_depth"]
    q["explanation_depth"] = depth
    q["explanation"] = (
        _PLAIN_EXPLANATIONS.get(q["key"], q["why"]) if depth == "plain" else
        q["why"] + ((" " + q["route_note"]) if depth == "technical" and q["route_note"] else ""))
    # Existing keyed assignment assumptions take precedence over type defaults.
    for item in contract.get("assumptions") or []:
        if isinstance(item, dict) and item.get("key") == q["key"] \
                and item.get("value") not in (None, "", []) and item.get("reason"):
            if q["type"] != "number" or (isinstance(item["value"], (int, float))
                                             and not isinstance(item["value"], bool)
                                             and math.isfinite(item["value"])):
                q["suggestion"] = {"value": item["value"], "unit": item.get("unit") or q["unit"],
                                   "reason": item["reason"]}
                break
    if "suggestion" not in q:
        default = _SUGGESTED_DEFAULTS.get((contract.get("system_class"), q["key"]))
        if default:
            value, unit, reason = default
            q["suggestion"] = {"value": value, "unit": unit, "reason": reason}
    return q


def _unified_context(assistant_context: dict | None) -> bool:
    return isinstance(assistant_context, dict) and assistant_context.get("unified") is True


def next_question(contract: dict, assistant_context: dict | None = None) -> dict | None:
    """The highest-impact unanswered, non-deferred question."""
    contract = DC.normalize(contract)
    deferred = _deferred_keys(contract)
    return next((_decorate_question(contract, q, assistant_context)
                 for q in _unanswered_questions(contract) if q["key"] not in deferred), None)


def resume_questions(contract: dict, keys: list[str] | None = None) -> dict:
    """Restore all deferred questions (or selected keys), retaining every event."""
    contract = DC.normalize(contract)
    deferred = _deferred_keys(contract)
    selected = deferred if keys is None else deferred.intersection(str(k) for k in keys)
    if keys is None and selected:
        _question_event(contract, "questions_resumed", "", "已恢复所有稍后确认的问题",
                        keys=sorted(selected))
    else:
        for key in sorted(selected):
            _question_event(contract, "questions_resumed", key,
                            f"已恢复确认：{PARAM_LABELS.get(key, key)}")
    return sync_pending(contract)


def missing_requirements(contract: dict | None) -> list[dict]:
    """Machine-readable gaps for the no-contract / incomplete-contract banner.

    This is advisory: it lists what the existing question engine would ask.
    It never invents a value or marks a missing spec as confirmed.
    """
    c = DC.normalize(contract or {})
    params = c.get("parameters") or {}
    answered = lambda k: bool(params.get(k) and
                              params[k].get("value") not in (None, "", []))
    out: list[dict] = []
    cls = str(c.get("system_class") or "")
    if not cls:
        out.append({"key": "system_type", "label": PARAM_LABELS.get("system_type", "系统类型"),
                    "why": "没有系统类型，无法确定需要哪些关键参数"})
        out.append({"key": "core_specs", "label": "关键指标",
                    "why": "至少需要焦距/F#或 NA、视场、波长和像质目标"})
        return out
    if answered("field_deg") and not answered("field_mode"):
        out.append({"key": "field_mode", "label": PARAM_LABELS["field_mode"],
                    "why": "全/半/对角语义未确认，像高会相差 2 倍"})
    for q in QUESTION_CATALOGS.get(cls, []):
        if q["key"] == "usage_purpose" and c.get("usage_purpose"):
            continue
        if not answered(q["key"]):
            out.append({"key": q["key"], "label": PARAM_LABELS.get(q["key"], q["key"]),
                        "why": q.get("why") or q.get("question") or "尚未确认"})
    if not answered("mtf_min") and not answered("spot_rms_max_um"):
        out.append({"key": "mtf_min", "label": "像质目标",
                    "why": "没有 MTF 或 RMS Spot 目标，评价无法判断是否达标"})
    return out


def contract_health(contract: dict | None) -> dict:
    """UI-facing contract gate: present? which required cells are missing?"""
    contract = contract if isinstance(contract, dict) else {}
    present = bool(contract) and bool(
        (contract.get("parameters") or {}) or
        (contract.get("acceptance") or {}).get("criteria") or
        contract.get("hard_constraints"))
    missing = missing_requirements(contract)
    return {
        "present": present,
        "rev": int((contract or {}).get("version") or 0),
        "missing": missing,
        "missing_count": len(missing),
        "message": ("尚无 Design Contract：评价只能返回 UNVERIFIED"
                    if not present else
                    ("合同已建立，但仍有待确认项" if missing else "合同关键项已收齐")),
    }


def answer_question(contract: dict, key: str, value: Any, as_source: str = "user") -> dict:
    """Apply one clarification answer.  as_source ∈ user|assumed|skip."""
    return sync_pending(_answer_question(contract, key, value, as_source))


def _answer_question(contract: dict, key: str, value: Any, as_source: str = "user") -> dict:
    contract = DC.normalize(contract)
    key = str(key or "")
    if not key:
        return contract
    params = contract["parameters"]
    if as_source == "skip":
        question = next((q for q in _unanswered_questions(contract) if q["key"] == key), None)
        contract["pending"] = [p for p in contract.get("pending") or [] if p.get("key") != key]
        contract["pending"].append({
            "key": key, "question": (question or {}).get("question") or PARAM_LABELS.get(key, key),
            "why": "用户选择稍后确认", "priority": 40})
        _question_event(contract, "question_deferred", key,
                        f"稍后确认：{PARAM_LABELS.get(key, key)}")
        return contract
    if value in (None, "", []):
        return contract
    source = "assumed" if as_source == "assumed" else "user_specified"
    ev = "澄清回答（用户采用建议值，假设，待验证）" if source == "assumed" else "澄清回答"

    def answered(text: str) -> None:
        contract["pending"] = [p for p in contract.get("pending") or [] if p.get("key") != key]
        _question_event(contract, "question_answered", key, text, source=source,
                        confirmed=source == "user_specified", value=value)

    if key == "usage_purpose":
        contract["usage_purpose"] = str(value)
        answered(f"用途已{'记录为假设' if source == 'assumed' else '确认'}：{value}。技术路线按此调整。")
        return contract
    if key == "system_type":
        txt = str(value)
        contract["system_type"] = txt
        cls = _guess_class(txt)
        if cls:
            contract["system_class"] = cls
        answered(f"系统类型已{'记录为假设' if source == 'assumed' else '确认'}：{txt}。")
        return contract
    if key == "field_mode":
        txt = str(value or "").strip().lower()
        mode, axis, note = "", "", ""
        if txt in ("半视场", "半", "half"):
            mode, note = "half", "半视场"
        elif txt in ("对角视场", "对角", "对角线视场", "diagonal"):
            mode, axis, note = "full", "diagonal", "对角视场（全对角）"
        elif txt in ("全视场", "全", "full"):
            mode, note = "full", "全视场"
        if not mode:
            contract.setdefault("pending", [])
            if not any(p.get("key") == "field_mode" for p in contract["pending"]):
                contract["pending"].append({
                    "key": "field_mode",
                    "question": "这个视场角是全视场、半视场还是对角视场？",
                    "why": "无法识别的视场语义",
                    "priority": 90,
                })
            return contract
        _set_param(contract, "field_mode", mode, "", source,
                   f"{ev}：{note}", confirmed=source == "user_specified", overwrite_user=True)
        if axis:
            _set_param(contract, "field_axis", axis, "", source,
                       f"{ev}：对角视场", confirmed=source == "user_specified", overwrite_user=True)
        answered(f"视场语义已{'记录为假设' if source == 'assumed' else '确认'}：{note}。")
        return contract
    num = None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        num = float(value)
    else:
        try:
            num = float(str(value))
        except (TypeError, ValueError):
            num = None
    if num is not None and not math.isfinite(num):
        raise ValueError("回答必须为有限数值")
    if isinstance(value, list):
        _set_param(contract, key, value, "nm" if key == "wavelengths_nm" else DC.PARAM_UNITS.get(key, ""),
                   source, ev, confirmed=source == "user_specified", overwrite_user=True)
    elif num is not None:
        _set_param(contract, key, num, DC.PARAM_UNITS.get(key, ""), source, ev,
                   confirmed=source == "user_specified", overwrite_user=True)
    else:
        _set_param(contract, key, str(value), DC.PARAM_UNITS.get(key, ""), source, ev,
                   confirmed=source == "user_specified", overwrite_user=True)
    answered(f"{'已采用假设' if source == 'assumed' else '已回答'}：{PARAM_LABELS.get(key, key)} = {value}")
    return contract


def _guess_class(text: str) -> str:
    t = str(text or "")
    if not _load_knowledge():
        return ""
    from knowledge import requirements as K
    cls, _matched = K._find_class(t)
    return cls or ""


# --------------------------------------------------------------------------- #
# Assignment mode digest
# --------------------------------------------------------------------------- #

def assignment_digest(contract: dict) -> dict:
    """Four honest buckets: 题目规定 / 项目历史确认 / 系统建议 / 设计自由度."""
    contract = DC.normalize(contract)
    given, confirmed, suggested = [], [], []
    for key in _PARAM_ORDER:
        cell = contract["parameters"].get(key)
        if not (cell and cell.get("value") not in (None, "", [])):
            continue
        row = {"key": key, "label": PARAM_LABELS.get(key, key),
               "value": cell["value"], "unit": cell.get("unit") or "",
               "evidence": cell.get("evidence") or ""}
        src = cell.get("source")
        if src == "user_specified":
            row["origin"] = cell.get("evidence") or "需求原文/澄清回答"
            given.append(row)
        elif src in ("assumed", "suggested"):
            row["reason"] = cell.get("evidence") or ""
            suggested.append(row)
    for c in contract.get("confirmed_constraints") or []:
        confirmed.append({
            "label": c.get("label") or "项目约束", "value": c.get("value"),
            "origin": c.get("origin") or "项目历史（已确认）",
            "evidence": c.get("evidence") or ""})
    if (contract.get("glass") or {}).get("domestic_only"):
        confirmed.append({
            "label": "玻璃限制", "value": "仅使用国产玻璃牌号",
            "origin": "项目历史（已确认）",
            "evidence": (contract.get("glass") or {}).get("notes") or ""})
    hard = [{"label": h.get("label") or h.get("key") or "硬约束",
             "value": h.get("value"), "unit": h.get("unit") or "",
             "origin": h.get("evidence") or "需求硬性约束"}
            for h in contract.get("hard_constraints") or []]
    freedom = [p for p in contract.get("pending") or []]
    unset = [PARAM_LABELS.get(k, k) for k in _PARAM_ORDER
             if k not in contract["parameters"]
             or contract["parameters"][k].get("value") in (None, "", [])]
    return {
        "assignment_given": given,
        "hard_constraints": hard,
        "project_confirmed": confirmed,
        "suggested": suggested,
        "design_freedom": freedom,
        "unset_keys": unset[:14],
        "note": "题目规定的条件不得由系统改写；系统建议必须显式标注并可修改；"
                "设计自由度是尚未确定的部分，不是默认值。",
    }


# --------------------------------------------------------------------------- #
# Learning mode
# --------------------------------------------------------------------------- #

def _fmt_cell(contract: dict, key: str) -> str:
    cell = contract["parameters"].get(key)
    if not (cell and cell.get("value") not in (None, "", [])):
        return "（未设定）"
    v = cell["value"]
    if isinstance(v, list):
        v = "/".join(str(x) for x in v)
    u = cell.get("unit") or ""
    return f"{v}{(' ' + u) if u else ''}（{SOURCE_CN.get(cell.get('source'), cell.get('source'))}）"


def learning_lessons(contract: dict, lesson_id: str | None = None) -> dict:
    """Static-but-parameterized lessons: teach Zemax with the current task."""
    contract = DC.normalize(contract)
    efl = DC.cell_number(contract, "efl_mm")
    fno = DC.cell_number(contract, "f_number")
    epd = DC.cell_number(contract, "epd_mm")
    na = DC.cell_number(contract, "na")
    half = _half_field(contract)
    cls = contract.get("system_class")

    lessons = [
        {"id": "first_order", "title": "一阶光学参数及其联系"},
        {"id": "conjugate", "title": "共轭条件：无限/有限/无焦"},
        {"id": "initial_structure", "title": "怎样建立初始结构"},
        {"id": "lde", "title": "Lens Data Editor 怎么用"},
        {"id": "wl_field", "title": "怎样设置波长与视场"},
        {"id": "analyses", "title": "怎样分析 MTF / Spot / Ray Fan"},
        {"id": "merit", "title": "怎样构造和理解 Merit Function"},
        {"id": "judge", "title": "怎样判断优化结果"},
    ]
    bodies = {}

    deriv = []
    if efl and fno:
        deriv.append(f"EPD = EFL / F/# = {efl:g} / {fno:g} = {efl / fno:.3f} mm")
    if efl and fno and not na:
        deriv.append(f"NA ≈ 1/(2·F/#) = {1 / (2 * fno):.3f}（无限共轭、空气）")
    if na and not fno and not efl:
        deriv.append(f"F/# ≈ 1/(2·NA) = {1 / (2 * na):.3f}（无限共轭、空气）")
    if efl and half:
        h = efl * math.tan(math.radians(half))
        deriv.append(f"像高 ≈ EFL·tan(半视场) = {efl:g}·tan({half:g}°) = {h:.3f} mm（无限共轭近轴）")

    bodies["first_order"] = f"""
**本项目的当前值**：EFL { _fmt_cell(contract, 'efl_mm') }，F/# { _fmt_cell(contract, 'f_number') }，NA { _fmt_cell(contract, 'na') }，放大率 { _fmt_cell(contract, 'magnification') }。

1. **焦距 EFL** 决定系统对角度/尺寸的"放大"能力。
2. **F 数** = EFL / EPD，控制像面照度（∝ 1/F#²）与衍射光斑（艾里斑直径 ≈ 2.44·λ·F/#）。
3. **NA** = n·sin(u)，与 F/# 在无限共轭空气中满足 F/# ≈ 1/(2·NA)；显微物镜习惯用 NA。
4. **放大率**（有限共轭）m = 像高/物高 = 像距/物距；显微物镜 f = 管镜焦距/|m|。
5. **视场**与焦距给出像高 h = f·tan(ω_half)（无限共轭）；有限共轭用 h = |m|·物高。

**由你的需求推得**：
{chr(10).join('- ' + d for d in deriv) if deriv else '- （参数尚不足，先回答澄清问题）'}

**验证方式**：在 Zemax 中用 System Explorer / 预览窗口读取 EFL、F/#，与上表对比。
"""
    bodies["conjugate"] = f"""
**本项目共轭**：{contract.get('conjugate') or '（未确认——先回答澄清问题）'}

- **无限共轭**（照相物镜、望远物镜对无穷远）：物方平行光入射，用视场角+焦距描述。
- **有限共轭**（显微物镜、内窥镜、投影）：物像都在有限距离，用物距/像距/放大率描述；1/s' − 1/s = 1/f。
- **无焦**（望远镜整体）：没有单一焦距，用放大率 Γ = f_物/f_目 描述；Zemax 里用 afocal 模式。

**常见错误**：把内窥镜（有限共轭）按无限共轭公式 h = f·tan(ω) 机械套用——本项目当前任务{'需要注意这一点' if cls == 'endoscope' else '如属无限共轭则可正常使用该公式'}。
"""
    cls_struct = {
        "telescope": "开普勒式（正像镜筒内倒像，加正像棱镜/目镜）、伽利略式（直视正像、视场小）。观察月球环形山通常用开普勒式。",
        "endoscope": "负前组（广角）+ 中继转像组；硬镜常为多组中继棒状镜。",
        "microscope_objective": "平场消色差（∞校正需加管镜）；大 NA 前组接近半球。",
        "camera_lens": "双高斯（对称、中小视场）、天塞（廉价大光圈）、反远距（广角、长后焦）。",
    }.get(cls, "先确认系统类型，再按类型选典型结构。")
    bodies["initial_structure"] = f"""
**光学设计是「选种子 → 适配 → 优化」，不是凭空画透镜。**

**适合本项目的结构**：{cls_struct}

**步骤**：
1. 从 Zemax 官方样例（Sequential → Objectives）/ ZEBASE 库找规格接近的种子。
2. 用「缩放焦距」把种子缩放到目标 EFL；改 F/# 与视场到需求值。
3. 先看 3D Layout 与 Spot 是否发散，再谈优化。

**不要**：在没有初始结构的情况下直接对空白 LDE 跑优化——局部极小会把你引向完全错误的方向。
"""
    bodies["lde"] = """
**Lens Data Editor（LDE）逐列说明**：

| 列 | 含义 | 常见坑 |
|---|---|---|
| Surf: Type | 面型（Standard/Even Asphere…） | 非球面要选对类型 |
| Comment | 注释（OBJ/STO/IMA 惯例） | 光阑面标注 STO |
| Radius | 曲率半径（∞ 写 Infinity） | 符号约定：光从左往右，凸向左为正 |
| Thickness | 到下一面的厚度 | 负厚度=反射后反向 |
| Material | 玻璃牌号或模型玻璃 | 空气写空/「AIR」 |
| Semi-Diameter | 半口径 | 自动模式随光线变化，定版前要固定 |

**操作顺序**：插入面（Insert）→ 填曲率/厚度/材料 → 设光阑（右键 → Make Aperture Stop）→ 检查 3D Layout 无全反射/无交叠。
"""
    bodies["wl_field"] = f"""
**波长**（System Explorer → Wavelengths）：多色系统至少 3 个波长并设主波长（本任务波段 {_fmt_cell(contract, 'wavelengths_nm')}）。
权重一般按探测器响应/人眼视见函数，课程作业常取等权。

**视场**（System Explorer → Fields）：三种定义——角度（无限共轭）、物高（有限共轭）、像高。
0 视场（轴上）必须包含；边缘视场按归一化 0/0.7/1 设三环。
本项目视场 {_fmt_cell(contract, 'field_deg')}（{_fmt_cell(contract, 'field_mode')} 语义）。

**验证**：Settings 里看「F/#」与「Total Track」；2D Layout 拖动视场滑块确认每个视场都能通过系统。
"""
    bodies["analyses"] = """
**Spot Diagram**（Analyze → Rays & Spots）：看 RMS 半径与 GEO 半径；与艾里斑尺寸对比判断是否接近衍射极限。
**MTF**（Analyze → MTF）：衍射 MTF 是上限；看 0/0.7/1 视场的 T/S 曲线，读指定频率处数值。
**Ray Fan**（Analyze → Aberrations → Ray Fan）：曲线过零点的斜率=离焦；S 形=球差；随视场线性倾斜=畸变/彗差分离。
**顺序建议**：先 Spot 判断量级，再 Ray Fan 认像差种类，最后 MTF 对照验收。
"""
    bodies["merit"] = """
**Merit Function = 一串 operand**，每行是一个"目标"：

- `EFCL`（有效焦距）、`AMAG`（角放大率，无焦系统用）
- `RSCE`（RMS 光斑，质心参考）、`RSRH`（RMS 波前）
- `MTFA/MTFT/MTFS`（MTF 平均/切向/弧矢）
- 默认评价函数向导（Optimization Wizard）：RMS 光斑 + 边界条件（厚度上下限）一步生成

**结构建议**：分阶段——先控制焦距/光阑 → 再消球差（轴上）→ 再管像散/场曲（轴外）→ 最后色差。
**每一行都要能说出"为什么存在"**，否则优化会把你不需要的东西优化掉。
"""
    bodies["judge"] = """
**优化收敛 ≠ 设计成功。** 按这个清单判断：

1. Merit Function 值下降并趋于平稳；如果反复震荡，检查变量是否过多/约束冲突。
2. 边界检查：边缘/中心厚度、玻璃 available、半口径不为负。
3. 独立复核：用分析窗口（不是 Merit 值）读 MTF/Spot 实际数值，对照需求验收表。
4. 结构合理性：光线没有非正常折转，没有幽灵面，玻璃种类是否可控。
5. 回滚点：每次大改前保存 ZMX 版本；优化不理想可以退回。

**诚实原则**：没有真实采集（Ingest）之前，任何"性能达标"的结论都不成立——本项目 UI 只显示真实 Zemax 数据。
"""
    if lesson_id:
        body = bodies.get(lesson_id)
        if not body:
            return {"lessons": lessons, "error": f"未知课时 {lesson_id}"}
        return {"lessons": lessons, "lesson": {"id": lesson_id, "title": next(
            l["title"] for l in lessons if l["id"] == lesson_id), "body": body.strip()}}
    return {"lessons": lessons, "lesson": {"id": "first_order", "title": lessons[0]["title"],
                                           "body": bodies["first_order"].strip()}}


def _half_field(contract: dict) -> float | None:
    deg = DC.cell_number(contract, "field_deg")
    if deg is None:
        return None
    mode = str(DC.cell_value(contract, "field_mode") or "").strip().lower()
    if mode not in ("full", "half", "diagonal"):
        return None  # never guess full vs half
    return deg if mode == "half" else deg / 2.0


# --------------------------------------------------------------------------- #
# Expert validation
# --------------------------------------------------------------------------- #

def validate_contract(contract: dict) -> dict:
    """Expert-mode unit/dependency checks. errors block save; warnings don't."""
    contract = DC.normalize(contract)
    errors, warnings = [], []
    params = contract["parameters"]

    numeric_checks = [
        ("efl_mm", (0.01, 5000), "焦距应在 0.01–5000 mm"),
        ("f_number", (0.5, 64), "F 数通常在 0.5–64"),
        ("epd_mm", (0.05, 2000), "入瞳直径应在 0.05–2000 mm"),
        ("na", (0.0, 1.5), "NA 应在 0–1.5（浸液上限约 1.45）"),
        ("field_deg", (0.0, 179.0), "视场角应在 0–179°"),
        ("working_distance_mm", (0.001, 10000), "工作距离应为正且合理"),
        ("mtf_min", (0.0, 1.0), "MTF 下限应在 0–1"),
        ("mtf_freq_lp_mm", (1.0, 5000), "MTF 频率应在 1–5000 lp/mm"),
        ("distortion_max_pct", (0.0, 100.0), "畸变上限应为 0–100%"),
        ("element_count_max", (1, 30), "片数上限应在 1–30"),
        ("magnification", (-5000, 5000), "放大率不应为 0"),
    ]
    # A numeric draft with a typo must not disappear from validation merely
    # because cell_number() could not parse it. Missing cells remain allowed.
    for key in DC.NUMERIC_KEYS:
        cell = params.get(key) or {}
        if cell.get("value") in (None, "", []):
            continue
        number = DC.cell_number(contract, key)
        if number is None or not math.isfinite(number):
            errors.append(f"{PARAM_LABELS.get(key, key)}：请输入有限数值")
    wavelengths = DC.cell_value(contract, "wavelengths_nm")
    if wavelengths not in (None, "", []):
        if not isinstance(wavelengths, list) or any(
                isinstance(w, bool) or not isinstance(w, (int, float))
                or not math.isfinite(w) or w <= 0 for w in wavelengths):
            errors.append("波长：应为正的有限数值列表（nm）")
    field_mode = DC.cell_value(contract, "field_mode")
    if field_mode and field_mode not in ("full", "half", "diagonal"):
        errors.append("视场语义：应为 full / half / diagonal")
    for key, (lo, hi), msg in numeric_checks:
        v = DC.cell_number(contract, key)
        if v is None:
            continue
        if key == "magnification" and v == 0:
            errors.append(f"{PARAM_LABELS.get(key, key)}：放大率不能为 0")
        elif not (lo <= v <= hi):
            errors.append(f"{PARAM_LABELS.get(key, key)} = {v:g}：{msg}")

    if DC.cell_number(contract, "field_deg") is not None and \
            not str(DC.cell_value(contract, "field_mode") or ""):
        warnings.append("视场角已给出，但未确认全视场/半视场/对角视场；系统不会默认按全或半处理")
    na = DC.cell_number(contract, "na")
    imm = str(DC.cell_value(contract, "immersion") or "")
    if na is not None and na >= 1.0 and imm in ("", "dry"):
        errors.append("NA ≥ 1 时必须声明浸液（油/水），干式物理不可行")
    efl = DC.cell_number(contract, "efl_mm")
    fno = DC.cell_number(contract, "f_number")
    epd = DC.cell_number(contract, "epd_mm")
    if efl and epd and not fno:
        warnings.append(f"未指定 F/#；按 EPD/EFL ≈ {efl / epd:.2f}")
    if efl and fno and epd:
        ref = efl / fno
        if abs(epd - ref) > 0.02 * ref:
            errors.append(f"EPD({epd:g}mm) 与 EFL/F/#(={ref:.2f}mm) 不一致（>2%）")
    pitch = DC.cell_number(contract, "pixel_pitch_um")
    freq = DC.cell_number(contract, "mtf_freq_lp_mm")
    if pitch and freq and freq > 1000.0 / (2.0 * pitch):
        errors.append(f"MTF 频率 {freq:g} lp/mm 超过像元 {pitch:g}µm 的奈奎斯特频率 {1000 / (2 * pitch):.0f} lp/mm")
    w = DC.cell_number(contract, "sensor_width_mm")
    h = DC.cell_number(contract, "sensor_height_mm")
    diag = DC.cell_number(contract, "sensor_diagonal_mm")
    if diag is None and w and h:
        warnings.append(f"未给对角线；按宽高推得 { (w**2 + h**2) ** 0.5:.3f} mm")
    mode = contract.get("mode")
    return {"errors": errors, "warnings": warnings,
            "n_params": len([k for k, c in params.items()
                             if c.get("value") not in (None, "", [])]),
            "mode": mode}


def set_cells(contract: dict, cells: list[dict],
              assistant_context: dict | None = None) -> tuple[dict, list[str]]:
    """Batch edit. Validation of the complete incoming draft happens in dispatch."""
    contract = DC.normalize(contract)
    unified = _unified_context(assistant_context)
    msgs = []
    for item in cells or []:
        key = str(item.get("key") or "")
        if not key:
            continue
        existing = contract["parameters"].get(key) or {}
        # Confirming/changing an existing cell does not silently relabel a
        # derived/assumed/measured value. Explicit incoming metadata wins.
        src = str(item.get("source") or (existing.get("source") if unified else "")
                  or "user_specified")
        evidence = str(item.get("evidence") or (existing.get("evidence") if unified else "")
                       or ("用户手动填写" if unified else "专家模式编辑"))
        confirmed = bool(item.get("confirmed", existing.get("confirmed", True) if unified else True))
        if not _set_param(contract, key, item.get("value"),
                          str(item.get("unit") or existing.get("unit") or DC.PARAM_UNITS.get(key, "")),
                          src, evidence, confirmed=confirmed, overwrite_user=True):
            continue
        if key == "system_type":
            cls = _guess_class(str(item.get("value")))
            if cls:
                contract["system_class"] = cls
                contract["system_type"] = DC.SYSTEM_CLASS_CN.get(cls, str(item.get("value")))
        if key == "conjugate":
            contract["conjugate"] = str(item.get("value") or "")
        contract["pending"] = [p for p in contract.get("pending") or [] if p.get("key") != key]
        if unified:
            _question_event(contract, "question_answered", key,
                            f"手动更新：{PARAM_LABELS.get(key, key)}", source=src,
                            confirmed=confirmed, value=item.get("value"))
        msgs.append(f"{PARAM_LABELS.get(key, key)} 已更新")
    if unified and msgs and not contract["provenance"].get("parse_source"):
        contract["provenance"]["parse_source"] = "manual"
    return sync_pending(contract), msgs


def set_mode(contract: dict, mode: str) -> dict:
    """Mode switch touches ONLY the mode field (plus a history note upstream)."""
    contract = DC.normalize(contract)
    if mode in DC.MODES and mode != contract.get("mode"):
        contract["mode"] = mode
        contract.setdefault("conversation", []).append({
            "role": "assistant", "time": _now_str(),
            "text": f"交互模式切换为 { {'guided': '引导（小白）', 'assignment': '作业', 'learning': '学习', 'expert': '专家'}[mode] }；"
                    "契约内容与历史保持不变。"})
    return contract


# --------------------------------------------------------------------------- #
# feasibility (level A/B/C) — deterministic, via knowledge.feasibility
# --------------------------------------------------------------------------- #

def review_contract(contract: dict) -> dict:
    contract = DC.normalize(contract)
    context = {
        "system_type": contract.get("system_class") or "",
        "conjugate": contract.get("conjugate") or "",
        "usage_purpose": contract.get("usage_purpose") or "",
        "application": contract.get("application") or "",
        "raw_text": " ".join(str(r.get("text") or "") for r in contract.get("raw_inputs") or []),
    }
    params = DC.params_view(contract)
    if not _load_knowledge():
        raise RuntimeError("知识层不可用")
    from knowledge import feasibility as F
    result = F.evaluate(params, context)
    # pending self-healing: an entry whose parameter has since been answered
    # is no longer "pending" (stale entries would mislead the review).
    live_pending = []
    for p in contract.get("pending") or []:
        key = p.get("key") or ""
        if key and key in params:
            continue
        live_pending.append(p.get("question") or key)
    result["pending"] = live_pending
    result["rev"] = contract.get("version", 0)
    return result


# --------------------------------------------------------------------------- #
# stage prompts
# --------------------------------------------------------------------------- #

STAGES = ("initial_design", "design_review", "optimization", "verification")
STAGE_CN = {"initial_design": "Initial Design（初始设计）",
            "design_review": "Design Review（设计审查）",
            "optimization": "Optimization（优化）",
            "verification": "Verification（验证）"}


def _param_table(contract: dict) -> list[tuple[str, str, str, str]]:
    rows = []
    for key in _PARAM_ORDER:
        cell = contract["parameters"].get(key)
        if not (cell and cell.get("value") not in (None, "", [])):
            continue
        v = cell["value"]
        if isinstance(v, list):
            v = "/".join(str(x) for x in v)
        unit = cell.get("unit") or ""
        rows.append((PARAM_LABELS.get(key, key), f"{v}{(' ' + unit) if unit else ''}",
                     SOURCE_CN.get(cell.get("source"), cell.get("source")),
                     cell.get("evidence") or ""))
    return rows


def generate_prompt(contract: dict, stage: str, model_state: dict | None = None,
                    user_extra: str = "", assistant_context: dict | None = None) -> dict:
    """K3 Prompt Compiler 委托：契约 + 审查 + 检索 → 富化提示词 + 编译记录。

    保留 Phase 1 的 payload 键（stage/rev/parameters/risks/...）以兼容既有
    测试与前端；新增 record（oda.prompt/1，可审计可追溯）与 evidence 节。
    """
    contract = DC.normalize(contract)
    if stage not in STAGES:
        stage = "initial_design"
    if not _load_knowledge():
        raise RuntimeError("知识层不可用（resources/copilot 缺失）")
    from knowledge.prompt_compiler import compile_prompt  # knowledge 层单一实现
    review = review_contract(contract)
    plan, retrieval = query_and_retrieve_public(contract, stage)
    result = compile_prompt(contract, stage, review=review, retrieval=retrieval,
                            query_plan=plan, index=None, user_extra=user_extra,
                            model_state=model_state, assistant_context=assistant_context)
    record = result["record"]
    md = result["markdown"]

    rows = _param_table(contract)
    payload = {
        "stage": stage,
        "rev": contract.get("version", 0),
        "system_type": contract.get("system_type"),
        "conjugate": contract.get("conjugate"),
        "mode": contract.get("mode"),
        "parameters": [{"key": k, "label": PARAM_LABELS.get(k, k),
                        "value": contract["parameters"][k]["value"],
                        "unit": contract["parameters"][k].get("unit"),
                        "source": contract["parameters"][k]["source"]}
                       for k in _PARAM_ORDER if k in contract["parameters"]],
        "hard_constraints": contract.get("hard_constraints") or [],
        "confirmed_constraints": contract.get("confirmed_constraints") or [],
        "assumptions": contract.get("assumptions") or [],
        "pending": contract.get("pending") or [],
        "acceptance": contract.get("acceptance") or {},
        "risks": (review or {}).get("findings", []),
        "difficulty": (review or {}).get("difficulty", {}),
        "verdict": (review or {}).get("verdict", {}),
        "optimizable": contract.get("optimizable") or [],
        "model_state": model_state or {},
        "evidence": {
            "case_match_status": record["retrieval"]["case_match_status"],
            "retrieved_case_ids": record["retrieval"]["retrieved_case_ids"],
            "retrieved_experience_ids": record["retrieval"]["retrieved_experience_ids"],
            "reference_cases": result["sections"]["retrieval"]["reference_cases"],
            "design_experience": result["sections"]["retrieval"]["design_experience"],
            "untrusted_reference": result["sections"]["retrieval"]["untrusted_reference"],
            "warnings": record["warnings"],
        },
        "record": record,
        "provenance": {"generator": "oda.prompt-compiler/k3.1",
                       "template_version": record["template_version"],
                       "prompt_sha256": record["prompt_sha256"],
                       "stage": stage},
        "note": "design brief, not an executed optimization",
    }
    return {"markdown": md, "json": payload, "stage": stage, "record": record}


def query_and_retrieve_public(contract: dict, stage: str) -> tuple[dict, dict]:
    """桥接专用：走 knowledge.retrieval 的公共入口（单一实现）。"""
    if not _load_knowledge():
        raise RuntimeError("知识层不可用（resources/copilot 缺失）")
    from knowledge import retrieval as _RT
    return _RT.query_and_retrieve(contract, stage)


# --------------------------------------------------------------------------- #
# dispatch (bridge entry)
# --------------------------------------------------------------------------- #

def dispatch(method: str, payload: dict) -> dict:
    """One entry point for the QWebChannel bridge. Returns {ok, ...} or {ok, error}."""
    try:
        method = str(method or "")
        contract = DC.normalize(payload.get("contract") or {})
        assistant_context = payload.get("assistant_context")

        if method == "save":
            contract = sync_pending(contract)
            validation = validate_contract(contract)
            if validation["errors"]:
                return {"ok": False, "error": "；".join(validation["errors"]),
                        "validation": validation, **validation}
            return {"ok": True, "contract": contract, "validation": validation}
        if method == "parse":
            c, notes = apply_parse(contract, str(payload.get("text") or ""),
                                   str(payload.get("source") or "rules"),
                                   str(payload.get("model") or ""))
            return {"ok": True, "contract": c, "notes": notes}
        if method == "applyAi":
            c, notes = apply_ai(contract, payload.get("ai") or {})
            return {"ok": True, "contract": c, "notes": notes}
        if method == "nextQuestion":
            q = next_question(contract, assistant_context)
            missing = missing_requirements(contract)
            deferred_keys = _deferred_keys(contract)
            deferred = [dict(item) for item in missing if item["key"] in deferred_keys]
            pending = _queue_pending(contract)
            return {"ok": True, "question": q, "deferred": deferred,
                    "pending": pending, "pending_count": len(pending),
                    "missing": missing, "missing_count": len(missing)}
        if method == "resumeQuestions":
            keys = payload.get("keys")
            if keys is None and payload.get("key"):
                keys = [str(payload["key"])]
            if keys is not None and not isinstance(keys, list):
                return {"ok": False, "error": "keys 必须为问题键列表"}
            c = resume_questions(contract, keys)
            return {"ok": True, "contract": c}
        if method == "answer":
            c = answer_question(contract, str(payload.get("key") or ""),
                                payload.get("value"), str(payload.get("as") or "user"))
            return {"ok": True, "contract": c}
        if method == "setMode":
            c = set_mode(contract, str(payload.get("mode") or ""))
            return {"ok": True, "contract": c}
        if method == "assignmentDigest":
            return {"ok": True, "digest": assignment_digest(contract)}
        if method == "learning":
            return {"ok": True, **learning_lessons(contract, payload.get("lesson_id"))}
        if method == "review":
            return {"ok": True, "review": review_contract(contract)}
        if method == "validate":
            return {"ok": True, **validate_contract(contract)}
        if method == "setCells":
            c, msgs = set_cells(contract, payload.get("cells") or [], assistant_context)
            if _unified_context(assistant_context):
                validation = validate_contract(c)
                if validation["errors"]:
                    return {"ok": False, "error": "；".join(validation["errors"]),
                            "validation": validation, **validation}
                return {"ok": True, "contract": c, "messages": msgs,
                        "validation": validation}
            return {"ok": True, "contract": c, "messages": msgs}
        if method == "prompt":
            p = generate_prompt(contract, str(payload.get("stage") or "initial_design"),
                                payload.get("model_state") or None,
                                user_extra=str(payload.get("user_extra") or ""),
                                assistant_context=assistant_context)
            return {"ok": True, "prompt": p}
        return {"ok": False, "error": f"未知方法 {method}"}
    except Exception as exc:  # noqa: BLE001 — errors must reach the UI honestly
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
