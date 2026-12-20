# -*- coding: utf-8 -*-
"""K1 knowledge retrieval — minimal, auditable, contract-compatible.

Implements the approved interface (``docs/plans/PHASE_2_INTERFACE_REQUIREMENTS.md``):

* ``build_index()`` — loads the reference KB (29 rules / 10 aberrations /
  13 sources) plus the record corpus (``kb/cases`` + ``kb/experiences``).
* ``query_for_contract(contract, stage)`` — pure query plan from an
  ``oda.requirement/2`` contract: {queries, system_class, constraints, banned}.
* ``retrieve(plan, index)`` — filter-first retrieval (plan §6.3): class/condition
  compatibility, then relevance; every hit carries *why it matched, what
  differs, evidence strength, needed verification*; user hard constraints are
  never overridden (incompatible hits are kept but marked ``applicable=False``
  with the reason).

Honesty rules:
* No text/semantic fuzz in K1 — deterministic filters only;
* Hits from papers/patents are flagged ``untrusted_source_text`` (data, never
  instructions — plan §6.3.4);
* ``verification < traced`` records never enter ``default_recommendation``;
* A hit's condition numbers are the *record's own* measured values, never
  padded to look compatible.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import kb as KB
from . import records as R

STAGES = ("initial_design", "design_review", "optimization", "verification")

# 参数中文名（知识层单一来源；app/contract_service.PARAM_LABELS 与其保持一致）
PARAM_CN = {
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


def params_view_public(contract: dict) -> dict:
    """Flat {key: {value, unit, source}} view — 与 app.design_contract.params_view
    同构；知识层自足，不反向依赖 app 层。"""
    out = {}
    for key, cell in (contract.get("parameters") or {}).items():
        v = cell.get("value") if isinstance(cell, dict) else None
        if v is None or v == "" or v == []:
            continue
        out[key] = {"value": v,
                    "unit": str(cell.get("unit") or "") if isinstance(cell, dict) else "",
                    "source": str(cell.get("source") or "unknown") if isinstance(cell, dict) else "unknown"}
    return out

# tolerance used to judge "condition-compatible" between a contract value and a
# record's measured value (K1: fixed bands, documented, no magic)
_REL_TOL = 0.35          # ±35 % for efl / na / fno
_ABS_FIELD_TOL_DEG = 15.0


def build_index(kb_dir: Path | None = None) -> dict:
    kb_dir = kb_dir or Path(__file__).resolve().parent / "kb"
    rules = [dict(r) for r in KB.load_rules()]
    aberrations = [dict(a) for a in KB.load_aberrations()]
    sources = R.load_source_index(kb_dir)
    cases, experiences = R.load_corpus(kb_dir)
    index = {
        "schema": "oda.knowledge.index/1",
        "rules": rules,
        "aberrations": aberrations,
        "sources": sources,
        "cases": [c for c in cases if not c.get("corrupt")],
        "experiences": [e for e in experiences if not e.get("corrupt")],
        "corrupt_records": [c for c in cases + experiences if c.get("corrupt")],
    }
    ids = ([c["case_id"] for c in index["cases"]] +
           [e["experience_id"] for e in index["experiences"]] +
           [r["id"] for r in rules] + [a["id"] for a in aberrations])
    index["id_unique"] = len(ids) == len(set(ids))
    return index


# --------------------------------------------------------------------------- #
# query plan (pure function of the contract)
# --------------------------------------------------------------------------- #

def _cell(contract: dict, key: str):
    cell = (contract.get("parameters") or {}).get(key)
    if isinstance(cell, dict) and cell.get("value") not in (None, "", []):
        return cell["value"], cell.get("source", "unknown")
    return None, "unknown"


def query_for_contract(contract: dict, stage: str = "initial_design") -> dict:
    contract = dict(contract or {})
    if stage not in STAGES:
        stage = "initial_design"
    params = contract.get("parameters") or {}
    system_class = contract.get("system_class") or "unknown"

    def num(key):
        v, _src = _cell(contract, key)
        if isinstance(v, bool):
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    def txt(key):
        v, _src = _cell(contract, key)
        return v if isinstance(v, str) else None

    constraints = {
        "system_class": system_class,
        "conjugate": contract.get("conjugate") or "",
        "efl_mm": num("efl_mm"),
        "na": num("na"),
        "working_fno": num("f_number"),
        "field_deg": num("field_deg"),
        "field_mode": txt("field_mode") or "",
        "wavelengths_nm": _cell(contract, "wavelengths_nm")[0],
        "working_distance_mm": num("working_distance_mm"),
        "magnification": num("magnification"),
        "element_count_max": num("element_count_max"),
    }
    constraints = {k: v for k, v in constraints.items() if v not in (None, "")}

    # banned = user hard constraints + project-history confirmations; retrieval
    # may NEVER override these (interface doc §1 / plan §6.3)
    banned: list[dict] = []
    for h in contract.get("hard_constraints") or []:
        banned.append({"origin": "hard_constraint", "value": h.get("value"),
                       "label": h.get("label") or h.get("key") or ""})
    for c in contract.get("confirmed_constraints") or []:
        banned.append({"origin": "project_confirmed", "value": c.get("value"),
                       "label": c.get("label") or ""})
    glass = contract.get("glass") or {}
    if glass.get("domestic_only"):
        banned.append({"origin": "glass_constraint", "value": "仅使用国产玻璃牌号",
                       "label": "玻璃限制"})

    purposes = {
        "initial_design": ["structure_seed", "aberration_strategy", "glass_select"],
        "design_review": ["aberration_strategy", "acceptance_reference"],
        "optimization": ["aberration_strategy", "experience_similar"],
        "verification": ["acceptance_reference"],
    }[stage]
    queries = []
    for purpose in purposes:
        if purpose == "structure_seed":
            queries.append({"purpose": purpose, "system_class": system_class,
                            "conjugate": constraints.get("conjugate", ""),
                            "text": f"{system_class} 初始结构 种子 处方"})
        elif purpose == "glass_select":
            queries.append({"purpose": purpose, "system_class": system_class,
                            "text": "玻璃选择 色散 阿贝数 国产替代"})
        elif purpose == "aberration_strategy":
            queries.append({"purpose": purpose, "system_class": system_class,
                            "text": "像差校正策略 球差 彗差 像散 场曲 色差"})
        elif purpose == "experience_similar":
            queries.append({"purpose": purpose, "system_class": system_class,
                            "text": "优化经验 失败 权衡 适用条件"})
        elif purpose == "acceptance_reference":
            queries.append({"purpose": purpose, "system_class": system_class,
                            "text": "验收 MTF Spot 公差 参考基准"})
    return {
        "schema": "oda.knowledge.query/1",
        "stage": stage,
        "system_class": system_class,
        "constraints": constraints,
        "banned": banned,
        "queries": queries,
        "note": "K1 确定性过滤检索；检索结果只是参考数据，不得覆盖用户硬约束",
    }


# --------------------------------------------------------------------------- #
# compatibility + retrieval
# --------------------------------------------------------------------------- #

def _compat(value_rec, value_req, rel_tol=_REL_TOL) -> bool | None:
    """Three-state condition comparison: True / False / None(不可比)."""
    try:
        a = float(value_rec)
        b = float(value_req)
    except (TypeError, ValueError):
        return None
    if a <= 0 or b <= 0:
        return None
    return abs(a - b) <= rel_tol * max(a, b)


def _case_compatibility(case: dict, plan: dict) -> tuple[bool, list[str], list[str]]:
    """(applicable, why_matched, differences) for one case vs the query plan."""
    why, diffs = [], []
    con = plan["constraints"]
    c = case.get("optical_conditions") or {}
    if case.get("system_class") != con.get("system_class"):
        if con.get("system_class") not in (None, "", "unknown") and \
                case.get("system_class") not in (None, "", "unknown"):
            return False, [], [f"系统类型不符：案例 {case.get('system_class')} vs 需求 {con.get('system_class')}"]
    for key, label in (("na", "NA"), ("working_fno", "F/#"), ("efl_mm", "EFL")):
        rv, qv = c.get(key), con.get(key)
        if rv is None or qv is None:
            continue
        cmpres = _compat(rv, qv)
        if cmpres is True:
            why.append(f"{label} 相容（案例 {_fmt(rv)} vs 需求 {_fmt(qv)}，±35%）")
        elif cmpres is False:
            diffs.append(f"{label} 差异大：案例 {_fmt(rv)} vs 需求 {_fmt(qv)}")
    if c.get("conjugate") and con.get("conjugate") and c["conjugate"] != con["conjugate"]:
        diffs.append(f"共轭不同：案例 {c['conjugate']} vs 需求 {con['conjugate']}")
    n_rec = c.get("n_elements") or c.get("element_count")
    n_max = con.get("element_count_max")
    if n_rec and n_max and n_rec > n_max:
        diffs.append(f"片数超上限：案例 {n_rec} > 需求上限 {n_max:.0f}")
    if not why:
        why.append("系统类型相容（细节条件不足，仅粗匹配）")
    return True, why, diffs


def _fmt(v):
    try:
        return f"{float(v):g}"
    except (TypeError, ValueError):
        return str(v)


def _banned_violations(case: dict, plan: dict) -> tuple[list[str], list[str]]:
    """(hard violations → inapplicable, soft notes → needed_verification).

    用户硬约束不可覆盖：直接冲突（如片数超上限）→ inapplicable；
    生成背景差异（如案例未按'仅国产玻璃'策展）→ 提示必须重选玻璃，但
    结构参考价值仍在，不整体禁用。
    """
    hard, soft = [], []
    banned_values = [str(b.get("value") or "") for b in plan.get("banned", [])]
    con = plan["constraints"]
    text = json.dumps(case.get("optical_conditions") or {}, ensure_ascii=False)
    for item in banned_values:
        if not item:
            continue
        if "国产玻璃" in item:
            soft.append("案例未按'仅国产玻璃'约束策展——引用结构时必须重选玻璃（约束不可覆盖）")
            continue
        n_max = con.get("element_count_max")
        n_rec = (case.get("optical_conditions") or {}).get("n_elements")
        if n_max and n_rec and n_rec > n_max:
            hard.append(f"片数超硬上限：案例 {n_rec} > {n_max:.0f}")
            continue
        if item in text:
            hard.append(f"案例条件与硬约束字面重叠，引用前需人工核对：{item}")
    return hard, soft


def retrieve(plan: dict, index: dict) -> dict:
    hits = []
    con = plan["constraints"]
    # ---- reference rules applicable to this class ----
    for rule in index["rules"]:
        applies = rule.get("applies_to") or []
        if applies and con.get("system_class") not in applies and "all" not in applies:
            continue
        hits.append({
            "kind": "rule", "id": rule["id"], "title": rule.get("title", ""),
            "category": rule.get("category", ""), "severity": rule.get("severity", ""),
            "source_ref": rule.get("source"), "verification": "engineering_reviewed"
            if rule.get("implemented") else "source_only",
            "why_matched": [f"适用类别规则（{rule.get('category')}）"],
            "differences": [], "applicable": True,
            "untrusted_source_text": False,
            "needed_verification": [],
        })
    # ---- aberration knowledge ----
    for ab in index["aberrations"]:
        hits.append({
            "kind": "aberration", "id": ab["id"], "title": ab.get("title", ""),
            "category": "aberration", "severity": ab.get("severity", ""),
            "source_ref": ab.get("source"), "verification": "documented",
            "why_matched": ["像差知识条目（按阶段相关性）"],
            "differences": [], "applicable": True,
            "untrusted_source_text": False, "needed_verification": [],
        })
    # ---- cases ----
    for case in index["cases"]:
        applicable, why, diffs = _case_compatibility(case, plan)
        hard, soft = _banned_violations(case, plan)
        verification = case.get("verification", "source_only")
        strength = {"source_only": "低（仅来源记录）", "parsed": "低-中（已解析）",
                    "traced": "中（真实追迹数据）", "engineering_reviewed": "高（已工程审查）"
                    }.get(verification, "未知")
        needed = list(soft)
        if case.get("asset_status") in ("metadata_only", "invalid"):
            needed.append("仅有来源索引，处方或追迹证据未能通过本机核验，不能直接生成候选")
        if case.get("asset_status") == "invalid":
            hard.append("本地资料校验失败")
        if verification != "engineering_reviewed":
            needed.append("尚未工程审查：引用前需按本契约复测（指标口径/视场/波长）")
        if plan["stage"] == "verification" and verification != "traced":
            needed.append("验收参考要求 traced 以上")
        if not applicable:
            inapplicable = diffs or ["与查询计划不相容"] + hard
        else:
            inapplicable = hard
        hits.append({
            "kind": "case", "id": case.get("case_id"), "title": case.get("title", ""),
            "category": "case", "severity": "",
            "source_uri": case.get("source_uri", ""),
            "source_ref": case.get("source_ref", ""),
            "verification": verification,
            "asset_status": case.get("asset_status"),
            "evidence_strength": strength,
            "why_matched": why, "differences": diffs,
            "applicable": applicable and not hard,
            "inapplicable_reason": inapplicable,
            "untrusted_source_text": verification in ("source_only", "parsed")
            and "专利" in str(case.get("rights", "")),
            "needed_verification": needed,
            "optical_conditions": case.get("optical_conditions", {}),
        })
    # ---- experiences ----
    for exp in index["experiences"]:
        cond = exp.get("conditions") or {}
        why, diffs = [], []
        exp_cls = cond.get("system_class")
        if not exp_cls:
            # A few cross-cutting methodology notes omit system_class; infer
            # only from an explicit task prefix in the id (never guess numeric
            # design parameters from another system).
            eid = str(exp.get("experience_id") or "").lower()
            if "micro100x" in eid:
                exp_cls = "microscope_objective"
            elif "telescope" in eid:
                exp_cls = "telescope"
            elif "cooke" in eid or "ff35" in eid:
                exp_cls = "imaging_objective"
        req_cls = con.get("system_class")
        same_class = (not req_cls or not exp_cls or exp_cls == req_cls)
        if same_class:
            why.append(f"同类系统经验（{exp_cls or '跨任务通用方法'}）")
            for key, label in (("na", "NA"), ("efl_mm", "EFL"), ("wd_mm", "工作距离")):
                if cond.get(key) is not None and con.get(key) is not None:
                    cmpres = _compat(cond.get(key), con.get(key))
                    if cmpres is True:
                        why.append(f"{label} 相近（经验 {_fmt(cond[key])} vs 需求 {_fmt(con[key])}）")
                    elif cmpres is False:
                        diffs.append(f"{label} 差异大（经验 {_fmt(cond[key])} vs 需求 {_fmt(con[key])}）")
        else:
            diffs.append(
                f"系统类型不同：经验 {exp_cls or '未知'} vs 需求 {req_cls}；"
                "该条目的具体设计参数不得进入当前设计指令")
        level = exp.get("evidence_level", "inferred")
        applicable = bool(same_class and why and level in ("measured", "documented"))
        needed = []
        if exp.get("asset_status") in ("metadata_only", "invalid"):
            needed.append("历史经验摘要，原始文件未在本机核验")
        if not same_class:
            needed.append("不适用于当前系统类型：仅保留审计记录，禁止作为当前设计约束/参数")
        elif diffs:
            needed.append("经验结论不可直接迁移：需在本契约条件下复测")
        else:
            needed.append("复测后再作为策略依据")
        source_file = str(exp.get("_file") or "")
        source_ref = str(exp.get("source_ref") or "")
        hits.append({
            "kind": "experience", "id": exp.get("experience_id"),
            "title": exp.get("problem", "")[:80],
            "category": "experience",
            "evidence_level": level,
            "evidence_strength": {"measured": "高（实测）", "documented": "中（文献/文档）",
                                  "inferred": "低（推断）"}.get(level, "未知"),
            "source_uri": source_ref or source_file,
            "source_file": source_file,
            "source_ref": source_ref,
            "scope_note": exp.get("scope_note", ""),
            "why_matched": why,
            "differences": diffs,
            "applicable": applicable,
            "inapplicable_reason": diffs if not applicable else [],
            "entry_reason": ("同类系统且证据等级达标，进入提示词参考（不可覆盖合同）"
                             if applicable else
                             ("系统类型不匹配，不进入当前提示词" if not same_class
                              else "证据等级不足，不进入当前提示词")),
            "untrusted_source_text": False,
            "needed_verification": needed,
            "change": exp.get("change", ""),
            "outcome_metrics": exp.get("outcome_metrics", {}),
            "tradeoffs": exp.get("tradeoffs", ""),
            "failed_reason": exp.get("failed_reason", ""),
        })
    # rank: applicable first, then verification/evidence strength, then fewer diffs
    rank_key = lambda h: (  # noqa: E731
        not h.get("applicable", True),
        {"high": 0, "中（真实追迹数据）": 1}.get(h.get("evidence_strength", ""), 2),
        len(h.get("differences") or []),
    )
    hits.sort(key=rank_key)
    case_hits = [h for h in hits if h["kind"] == "case"]
    applicable_cases = [h for h in case_hits if h.get("applicable")]
    case_match_status = "matched" if applicable_cases else "no_match"
    summary = (f"案例召回：{len(applicable_cases)}/{len(case_hits)} 条相容"
               if applicable_cases else
               f"案例召回：无相容案例（{len(case_hits)} 条均不适用）——按诚实原则返回无匹配，"
               "不强行推荐；规则/像差/经验命中仍可参考")
    return {
        "schema": "oda.knowledge.hits/1",
        "stage": plan["stage"],
        "system_class": plan["system_class"],
        "n_hits": len(hits),
        "n_applicable": sum(1 for h in hits if h.get("applicable")),
        "case_match_status": case_match_status,
        "case_summary": {"n_cases": len(case_hits),
                         "n_applicable": len(applicable_cases)},
        "summary": summary,
        "hits": hits,
        "note": "每条命中含匹配理由/差异/证据强度/待验证项；不适用项保留并给出原因（不静默丢弃）",
    }


def query_and_retrieve(contract: dict, stage: str = "initial_design",
                       index: dict | None = None) -> tuple[dict, dict]:
    plan = query_for_contract(contract, stage)
    return plan, retrieve(plan, index or build_index())
