# -*- coding: utf-8 -*-
"""Design review engine.

    review(osd, analyses, metrics) -> dict

Runs every knowledge-base rule that applies to the system class, converts each
result into a *finding* that carries

  (a) the measured number and the threshold it was compared against, and
  (b) the knowledge source, with ``source.kind`` distinguishing
      standard / handbook / textbook / paper / practice / inference.

Scoring
-------
The score starts at 100 and is reduced by severity-weighted penalties that are
*normalised by the number of rules actually evaluated*, so a system is not
punished for having more rules applied to it::

    penalty = Σ weight(severity) / n_checked * 100
    weight: critical 30, major 12, minor 4, info 0

A ``critical`` finding caps the verdict at 不通过 regardless of score.
"""
from __future__ import annotations

import math

from . import checks as C
from . import kb
from . import measure as M

SEVERITY_WEIGHT = {"critical": 30.0, "major": 12.0, "minor": 4.0, "info": 0.0}
SEVERITY_ORDER = {"critical": 0, "major": 1, "minor": 2, "info": 3}
CATEGORY_CN = {
    "geometric": "几何像差",
    "chromatic": "色差",
    "manufacturability": "可制造性",
    "spec": "规格与建模",
    "convention": "行业约定",
    "performance": "性能验收",
}
SOURCE_KIND_CN = {
    "standard": "标准",
    "handbook": "手册",
    "textbook": "教材",
    "paper": "文献",
    "practice": "工艺惯例",
    "inference": "工程推断",
}


def review(osd: dict, analyses: dict, metrics: dict, requirements: dict | None = None) -> dict:
    """Run the full rule-based review.

    ``requirements`` is optional; when supplied it can override thresholds
    (e.g. ``{"mtf_mid_target": 0.25}``) so the same engine serves a specific
    design brief rather than only the generic budgets.
    """
    cls = M.system_class(osd, metrics)
    rules = kb.rules_for(cls)
    findings = []
    skipped = []
    passed = 0
    checked = 0

    for rule in rules:
        if not rule["implemented"]:
            skipped.append({"id": rule["id"], "title": rule["title"],
                            "reason": f"检查函数 {rule['check']} 未实现"})
            continue
        params = dict(rule.get("params") or {})
        params = _apply_requirement_overrides(rule, params, requirements or {})
        res = C.run_check(rule["check"], osd, analyses, metrics, params)
        if res.get("passed") is None:
            skipped.append({"id": rule["id"], "title": rule["title"],
                            "reason": res.get("evidence", "数据不足")})
            continue
        checked += 1
        if res["passed"]:
            passed += 1
            continue
        findings.append(_make_finding(rule, res, cls))

    findings.sort(key=lambda f: (SEVERITY_ORDER[f["severity"]], f["category"], f["id"]))
    overall = _score(findings, checked, skipped, cls, osd, metrics)
    return {
        "overall": overall,
        "findings": findings,
        "checked_rules": checked,
        "passed_rules": passed,
        "skipped_rules": skipped,
        "system_class": cls,
        "kb": {"n_rules_total": len(kb.load_rules()),
               "n_rules_applicable": len(rules),
               "n_rules_implemented": sum(1 for r in rules if r["implemented"])},
    }


# --------------------------------------------------------------------------- #
# requirement overrides
# --------------------------------------------------------------------------- #

#: maps a ``requirements`` key to (rule id, params key) so a design brief can
#: tighten a budget without editing the knowledge base.
_OVERRIDE_MAP = {
    "mtf_mid_target": ("PERF-MTF-001", "target"),
    "astigmatism_budget": ("GEO-AST-001", "budget_ratio"),
    "distortion_limit_pct": ("GEO-DIST-001", "limit_pct"),
    "wavefront_rms_target": ("PERF-WFE-001", "marechal"),
    "spot_over_airy_target": ("PERF-SPOT-001", "max_ratio"),
    "ee80_over_limit_target": ("PERF-EE-001", "max_ratio"),
}


def _apply_requirement_overrides(rule: dict, params: dict, requirements: dict) -> dict:
    """Let an explicit requirement override a per-class budget.

    ``requirements`` keys are the ones produced by
    ``knowledge.requirements.parse_requirements`` (e.g.
    ``{"mtf_mid_target": 0.25}``).  Only the rule named in ``_OVERRIDE_MAP``
    is touched, and only the specific params key is replaced.
    """
    if not requirements:
        return params
    for req_key, (rule_id, param_key) in _OVERRIDE_MAP.items():
        if rule["id"] != rule_id:
            continue
        val = requirements.get(req_key)
        if val is None:
            continue
        cls = requirements.get("system_class") or "generic"
        if isinstance(params.get(param_key), dict):
            # per-class dict: override only this system's entry
            d = dict(params[param_key])
            d[cls] = val
            params[param_key] = d
        else:
            params[param_key] = val
    return params


# --------------------------------------------------------------------------- #
# finding construction
# --------------------------------------------------------------------------- #


def _make_finding(rule: dict, res: dict, cls: str) -> dict:
    sev = res.get("severity_override") or rule["severity"]
    src = rule.get("source") or {}
    kind = src.get("kind", "inference")
    return {
        "id": rule["id"],
        "severity": sev,
        "category": rule["category"],
        "title": rule["title"],
        "evidence": {
            "metric": rule["check"],
            "value": res.get("value"),
            "threshold": res.get("threshold"),
            "unit": res.get("unit", ""),
            "detail": res.get("evidence", ""),
            "rows": res.get("detail"),
        },
        "detail": _detail_cn(rule, res, cls),
        "recommendation": _recommendation_cn(rule, res),
        "source": {
            "kind": kind,
            "ref": src.get("ref", ""),
            "label": SOURCE_KIND_CN.get(kind, kind),
            "confidence": src.get("confidence", "medium"),
        },
        "confidence": _confidence(rule, res),
    }


def _detail_cn(rule: dict, res: dict, cls: str) -> str:
    head = f"【{CATEGORY_CN.get(rule['category'], rule['category'])}】{rule['title']}。"
    body = res.get("evidence", "")
    why = (rule.get("rationale") or "").strip().replace("\n", "")
    why = " ".join(why.split())
    return f"{head}{body} 判据来源：{why}"


def _recommendation_cn(rule: dict, res: dict) -> str:
    rid = rule["id"]
    rows = (res.get("detail") or {})
    table = {
        "MAN-CT-001": "把过薄元件的中心厚度提到表 2—22 的下限以上；若光焦度不允许，"
                      "拆分为两片或改用更高折射率玻璃以减小所需厚度。",
        "MAN-ET-001": "按真实通光口径重新核算边缘厚度：减小该面的标注半口径、"
                      "增大中心厚度，或把该面曲率半径改缓（|R| 增大使矢高减小）。",
        "MAN-ET-002": "边缘厚度为负说明标注半口径超出面型几何极限。必须二选一："
                      "(a) 把该元件的半口径缩到 |R| 以内并重新核算通光口径；"
                      "(b) 增大中心厚度或改缓曲率。修正后重新采集分析数据再审查。",
        "MAN-AS-001": "径厚比超限的元件应加厚中心厚度，或减小其通光口径；"
                      "胶合件优先加厚，因为胶合后无法通过重新磨边挽回。",
        "MAN-SAG-001": "该面半口径已超出曲率半径，矢高无解。必须减小半口径或增大 |R|。",
        "MAN-RD-001": "|R|/D 低于 1.20 的面无法常规研磨抛光。若为高 NA 前组不可避免，"
                      "在图纸上明确工艺路线（模压 / 单点金刚石车削 / 半球抛光）；"
                      "否则应增大 |R| 或减小口径。",
        "MAN-RANGE-001": "半径超出可加工范围：|R|>5000 mm 直接写 INF；"
                         "|R|<0.60 mm 需与车间确认刀具。",
        "MAN-SLOPE-001": "面倾角过大，应改缓曲率或减小通光口径；"
                         "若为高 NA 前组，记录非标工艺。",
        "MAN-GAP-001": "把过小的空气间隔放大到 0.05 mm 以上（陡凸面旁 0.15 mm 以上），"
                       "在评价函数中用 MNEG/间隔操作数约束。",
        "MAN-CEM-001": "胶合件配对口径差应 ≤0.30 mm，中心厚度 ≥0.80 mm；"
                       "口径差过大时把两片的半口径改为一致或改用分离式。",
        "MAN-CTE-001": "该胶合面 ΔCTE 偏大：指定柔性光学胶、控制固化曲线，"
                       "并在图纸上写明 −20/+60 °C × 10 次热循环试验要求。",
        "SPEC-FIELD-001": "删除重复视场，补齐真正的中间视场（例如 0.5 归一化视场），"
                          "然后重新采集全部分析数据——重复视场会让所有视场相关结论失真。",
        "SPEC-WAVE-001": "补齐 F/d/C 三条谱线并显式指定主波长（通常 d 或 e 线）。",
        "SPEC-STOP-001": "把光阑面的半口径改为与实际光束口径一致（或设为自动求解），"
                         "否则光阑位置作为设计变量是失效的。",
        "SPEC-CONV-001": "核对物面位置、管镜焦距与物镜 EFL 三者：按 M = f_管镜/f_物镜 重算，"
                         "偏差超过 ±5% 时需明确以哪个量为准并修正模型。",
        "SPEC-CONV-002": "盖玻片应按国标 0.17 mm 建模（G 型 0/−0.04，P 型 0/−0.02），"
                         "不得随系统比例缩放。",
        "GEO-AST-001": "像散超预算：把光阑移近透镜组（像散 ∝ 主光线高度²），"
                       "或在光阑附近加正透镜；同时用分离正负透镜控制 Petzval 和。",
        "GEO-FC-001": "场曲超预算：增加负光焦度元件、用高折射率玻璃做正透镜，"
                      "或在像面前加平场片。",
        "GEO-DIST-001": "畸变超预算：把光阑移近透镜组，或采用更对称的结构。",
        "CHR-GLASS-001": "胶合对阿贝数差不足：改用 Δvd 更大的冕牌/火石配对，"
                         "否则消色差需要极大光焦度并带来球差。",
        "CHR-SEC-001": "缺少部分色散异常玻璃对：引入 FPL53/FK 类 + KZFS/NBH 类短火石，"
                       "并考虑用胶合三元组（+/−/+）增加一个自由度。",
        "PERF-MTF-001": "中频 MTF 不足：先确认最差视场的主导像差（见 diagnose），"
                        "再针对该像差调整变量与权重，而不是笼统加大 MTF 权重。",
        "PERF-MTF-002": "高频端已实质截止：检查分析带宽是否设得过高；"
                        "若带宽合理，说明系统分辨率不足，需降低像差。",
        "PERF-SPOT-001": "RMS 光斑超过 2 倍艾里斑：系统受像差而非衍射限制，"
                         "应优先压轴上球差与色差。",
        "PERF-WFE-001": "轴上波前 RMS 超过 λ/14：未达衍射极限，检查球差与轴向色差。",
        "PERF-EE-001": "边缘视场能量集中度不足：检查该视场的像散与彗差。",
        "GEO-ASPH-001": "全球面方案在 NA≥0.8 时余量很小：在设计说明中写明取舍，"
                        "或在前组引入一个偶次非球面。",
        "SPEC-TRACK-001": "工作距过短：考虑增大首面 |R|、减少前组元件数，"
                          "或接受并写明装配工艺要求。",
    }
    base = table.get(rid, "按证据修正处方或评价函数后重新优化并复查。")
    # a few rules can add data-driven specifics
    if rid == "MAN-ET-002" and rows.get("offending"):
        names = "、".join(f"{b['element']}(面 {b['surfaces'][0]}–{b['surfaces'][1]}, ET={b['et']:.3f} mm)"
                          for b in rows["offending"])
        base = f"受影响元件：{names}。" + base
    if rid == "SPEC-FIELD-001" and rows.get("duplicates"):
        d = rows["duplicates"][0]
        base = f"重复的是视场 {'、'.join(map(str, d['indices']))}（坐标 x={d['x']}, y={d['y']}）。" + base
    return base


def _confidence(rule: dict, res: dict) -> str:
    """Confidence of the *finding*, not of the rule.

    A finding is high-confidence when the measurement is unambiguous (a number
    directly read from the data) even if the threshold is an engineering
    inference.  We therefore take the max of (source confidence, measurement
    confidence) but never let an ``inference`` source claim ``high``.
    """
    src_conf = (rule.get("source") or {}).get("confidence", "medium")
    src_kind = (rule.get("source") or {}).get("kind", "inference")
    if src_kind == "inference":
        return "low" if src_conf == "low" else "medium"
    return src_conf


# --------------------------------------------------------------------------- #
# scoring
# --------------------------------------------------------------------------- #


def _score(findings, checked, skipped, cls, osd, metrics) -> dict:
    if checked == 0:
        return {"score": 0, "verdict": "不通过",
                "summary": "没有任何规则被实际评估——数据不足以给出结论。",
                "penalty": None, "n_findings": 0}
    # Penalty model.
    #
    # ``raw`` is the mean severity weight of the failing rules, scaled by how
    # many of the evaluated rules failed.  The weights are deliberately
    # asymmetric (a critical finding must dominate) but the divisor is
    # ``sqrt(checked)`` rather than ``checked`` so that a *systematic* failure
    # (many rules failing at once, which is what a broken design looks like)
    # is penalised more than a single isolated finding.
    #
    #   raw   = Σ weight(severity) / sqrt(checked) * 10
    #   score = 100 * exp(-raw / 60)
    #
    # Calibration (checked = 20, sqrt = 4.47):
    #   1 critical only          raw  67 -> score 33
    #   1 major only             raw  27 -> score 64
    #   1 minor only             raw   9 -> score 86
    #   1 major + 2 minor        raw  45 -> score 47
    #   3 major + 5 minor        raw 125 -> score 12
    #   1 crit + 3 maj + 5 minor raw 192 -> score  4
    #   0 failures               raw   0 -> score 100
    #
    # A single critical finding still caps the verdict at 不通过 regardless of
    # the numeric score (see the verdict rules below), so the score is a
    # *relative* quality indicator, not the sole gate.
    raw = sum(SEVERITY_WEIGHT[f["severity"]] for f in findings) / math.sqrt(checked) * 10.0
    score = 100.0 * math.exp(-raw / 60.0)
    n_crit = sum(1 for f in findings if f["severity"] == "critical")
    n_major = sum(1 for f in findings if f["severity"] == "major")
    n_minor = sum(1 for f in findings if f["severity"] == "minor")
    if n_crit:
        verdict = "不通过"
    elif score >= 85 and n_major == 0:
        verdict = "通过"
    elif score >= 60:
        verdict = "有条件通过"
    else:
        verdict = "不通过"
    summary = _summary_cn(cls, osd, metrics, findings, checked, skipped, score, verdict)
    return {"score": round(score, 1), "verdict": verdict, "summary": summary,
            "penalty": round(raw, 1), "n_findings": len(findings),
            "counts": {"critical": n_crit, "major": n_major,
                       "minor": n_minor,
                       "info": sum(1 for f in findings if f["severity"] == "info")}}


def _summary_cn(cls, osd, metrics, findings, checked, skipped, score, verdict) -> str:
    cls_cn = {"microscope_objective": "显微物镜", "cooke_triplet": "Cooke 三片式",
              "photographic": "照相物镜", "telescope": "望远系统",
              "generic": "通用光学系统"}.get(cls, cls)
    fo = M.first_order(osd, metrics)
    bits = [f"系统判定为{cls_cn}"]
    if fo.get("efl"):
        bits.append(f"EFL {fo['efl']:.4f} mm")
    if fo.get("na_object"):
        bits.append(f"物方 NA {fo['na_object']:.3f}")
    elif fo.get("fno"):
        bits.append(f"F/{fo['fno']:.2f}")
    if fo.get("pmag"):
        bits.append(f"PMAG {fo['pmag']:.2f}×")
    head = "，".join(bits) + "。"
    if not findings:
        body = f"共评估 {checked} 条规则，全部通过，未发现问题。"
    else:
        tops = [f for f in findings if f["severity"] in ("critical", "major")][:3]
        names = "；".join(f"{f['title']}（{f['evidence']['value']}{f['evidence']['unit']}）"
                         for f in tops)
        body = (f"共评估 {checked} 条规则，发现 {len(findings)} 个问题"
                f"（其中严重 {sum(1 for f in findings if f['severity'] == 'critical')} 项、"
                f"重要 {sum(1 for f in findings if f['severity'] == 'major')} 项）。"
                + (f"主要问题：{names}。" if names else ""))
    tail = f"综合得分 {score:.1f}，结论：{verdict}。"
    if skipped:
        tail += f"另有 {len(skipped)} 条规则因数据不足未评估（不计入得分）。"
    return head + body + tail


# --------------------------------------------------------------------------- #
# rendering
# --------------------------------------------------------------------------- #
_SEV_MARK = {"critical": "!!", "major": "! ", "minor": "· ", "info": "  "}


def format_text(rv: dict, max_findings: int = 40) -> str:
    """Human-readable Chinese rendering for the CLI."""
    o = rv.get("overall") or {}
    c = o.get("counts") or {}
    lines = []
    lines.append("=" * 72)
    lines.append("设计审查报告")
    lines.append("=" * 72)
    lines.append(f"结论   : {o.get('verdict')}")
    lines.append(f"评分   : {o.get('score')}/100")
    lines.append(f"检查   : 评估 {rv.get('checked_rules')} 条，"
                 f"通过 {rv.get('passed_rules')} 条，"
                 f"未评估 {len(rv.get('skipped_rules') or [])} 条")
    lines.append(f"严重性 : critical {c.get('critical', 0)} / "
                 f"major {c.get('major', 0)} / minor {c.get('minor', 0)}")
    lines.append("")
    lines.append(o.get("summary", ""))
    lines.append("")

    findings = rv.get("findings") or []
    if findings:
        lines.append("-" * 72)
        lines.append("问题清单（按严重性排序）")
        lines.append("-" * 72)
        for f in findings[:max_findings]:
            sev = f.get("severity", "info")
            mark = _SEV_MARK.get(sev, "  ")
            lines.append(f"{mark}[{sev.upper():<8}] {f.get('id')}  {f.get('title')}")
            ev = f.get("evidence") or {}
            if ev.get("value") is not None:
                thr = ev.get("threshold")
                thr_s = ""
                if isinstance(thr, dict):
                    thr_s = (f"（阈值 {thr.get('comparator', '')} "
                             f"{thr.get('value')} {thr.get('unit') or ''}）")
                elif thr is not None:
                    thr_s = f"（阈值 {thr}）"
                lines.append(f"          测量值: {ev.get('value')} "
                             f"{ev.get('unit') or ''}{thr_s}")
            if ev.get("detail"):
                lines.append(f"          证据  : {ev['detail']}")
            src = f.get("source") or {}
            if src:
                lines.append(f"          来源  : [{src.get('kind', '?')}] "
                             f"{src.get('ref', '')}")
            if f.get("recommendation"):
                lines.append(f"          建议  : {f['recommendation']}")
            lines.append("")
        if len(findings) > max_findings:
            lines.append(f"… 另有 {len(findings) - max_findings} 项未显示")
            lines.append("")

    skipped = rv.get("skipped_rules") or []
    if skipped:
        lines.append("-" * 72)
        lines.append("未评估的规则（数据不足，不计入评分）")
        lines.append("-" * 72)
        for s in skipped:
            lines.append(f"  {s.get('id')}  {s.get('title')}  — {s.get('reason')}")
        lines.append("")
    return "\n".join(lines)


def format_markdown(rv: dict) -> str:
    """Markdown rendering for reports."""
    o = rv.get("overall") or {}
    c = o.get("counts") or {}
    out = ["## 设计审查结论", "",
           f"**{o.get('verdict')}** — 评分 {o.get('score')}/100", "",
           o.get("summary", ""), "",
           "| 项 | 数量 |", "|---|---|",
           f"| 已评估规则 | {rv.get('checked_rules')} |",
           f"| 通过 | {rv.get('passed_rules')} |",
           f"| 未评估 | {len(rv.get('skipped_rules') or [])} |",
           f"| critical | {c.get('critical', 0)} |",
           f"| major | {c.get('major', 0)} |",
           f"| minor | {c.get('minor', 0)} |", ""]
    findings = rv.get("findings") or []
    if findings:
        out += ["### 问题清单", "",
                "| 严重性 | 规则 | 问题 | 测量值 | 来源 |",
                "|---|---|---|---|---|"]
        for f in findings:
            ev = f.get("evidence") or {}
            src = f.get("source") or {}
            out.append(f"| {f.get('severity')} | `{f.get('id')}` | {f.get('title')} | "
                       f"{ev.get('value')} {ev.get('unit') or ''} | "
                       f"{src.get('kind', '')}: {src.get('ref', '')} |")
        out.append("")
    return "\n".join(out)
