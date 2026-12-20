# -*- coding: utf-8 -*-
"""Next-round optimization prompt generation.

Turns a review + diagnosis into a **self-contained, executable engineering
prompt**: specific surface indices, current values, suggested ranges, real
Zemax operands, staged merit function, measurable acceptance criteria, and a
rollback point.

The prompt is the deliverable.  A designer (or another agent) must be able to
paste it into a design session and run it without asking follow-up questions,
so every number in it is traced back to the measured data.
"""
from __future__ import annotations

import datetime

from . import measure as M


def _f(x, d=0.0):
    try:
        v = float(x)
        return d if (v != v or v in (float("inf"), float("-inf"))) else v
    except Exception:
        return d


# --------------------------------------------------------------------------- #
# variable selection
# --------------------------------------------------------------------------- #
def _candidate_variables(osd: dict, metrics: dict, diagnosis: dict, review: dict) -> list:
    """Pick surfaces worth varying, with a reason each.

    Heuristics (all engineering inference, labelled as such in the output):

    * **Astigmatism / field curvature dominant** -> the last group before the
      image (field flattener) and the air gaps around it.
    * **Spherical dominant** -> the surfaces with the largest |power| (front
      group), because spherical aberration scales with aperture height^4.
    * **Coma** -> the stop position and the surfaces adjacent to it.
    * **Chromatic** -> cemented interfaces and the glass choice.
    * Any surface flagged by a manufacturability finding is offered as a
      *constraint* rather than a variable.
    """
    surfs = osd.get("surfaces") or []
    real = M.real_surfaces(osd)
    if not real:
        return []

    primary = (diagnosis.get("primary") or {}).get("aberration")
    out = []
    seen = set()

    def add(s, param, why, priority, rng=None):
        key = (s["index"], param)
        if key in seen:
            return
        seen.add(key)
        cur = None
        if param == "radius":
            r = s.get("radius")
            cur = None if not isinstance(r, (int, float)) or abs(r) > 1e9 else round(r, 6)
        elif param == "thickness":
            cur = round(_f(s.get("thickness")), 6)
        elif param == "semi_diameter":
            cur = round(_f(s.get("semi_diameter")), 6)
        elif param == "conic":
            cur = round(_f(s.get("conic")), 6)
        out.append({
            "surface": s["index"],
            "parameter": param,
            "current": cur,
            "suggested_range": rng,
            "why": why,
            "priority": priority,
            "type": s.get("type"),
            "comment": s.get("comment", ""),
        })

    # --- field flattener group: the last few real surfaces ---
    if primary in ("astigmatism", "field_curvature", None):
        tail = real[-3:] if len(real) >= 3 else real
        for s in tail:
            if not s.get("is_plane"):
                add(s, "radius", "后组场平镜，直接控制场曲与像散", 1)
            add(s, "thickness", "后组间隔，影响像面位置与场曲", 1)
        # the air gap right before the last group
        if len(real) >= 2:
            prev = real[-2]
            add(prev, "thickness", "末组前的空气间隔，场曲校正的主要自由度", 1)

    # --- front group: highest power surfaces ---
    if primary in ("spherical", "chromatic", None):
        powered = []
        for s in real:
            p = (s.get("paraxial") or {}).get("power")
            if p is not None:
                powered.append((abs(_f(p)), s))
        powered.sort(key=lambda t: -t[0])
        for _, s in powered[:3]:
            if not s.get("is_plane"):
                add(s, "radius", "光焦度最大的面，球差 ∝ 孔径高度⁴，优先控制", 2)

    # --- stop neighbourhood for coma ---
    if primary == "coma":
        stop = osd.get("system", {}).get("stop_surface")
        for s in real:
            if stop is not None and abs(s["index"] - stop) <= 1:
                add(s, "thickness", "光阑邻域，彗差对光阑位置极敏感", 1)

    # --- fallback: if nothing was selected, offer the mid-band radii ---
    if not out:
        mid = real[len(real) // 2] if real else None
        if mid and not mid.get("is_plane"):
            add(mid, "radius", "系统中部面，通用像质自由度", 2)

    # suggested ranges: +-15% around the current value for radii, +-30% for gaps
    for v in out:
        cur = v.get("current")
        if cur is None:
            continue
        if v["parameter"] == "radius":
            lo = cur * 0.85 if cur > 0 else cur * 1.15
            hi = cur * 1.15 if cur > 0 else cur * 0.85
            v["suggested_range"] = [round(min(lo, hi), 4), round(max(lo, hi), 4)]
        elif v["parameter"] == "thickness":
            v["suggested_range"] = [round(max(0.05, cur * 0.7), 4), round(cur * 1.3, 4)]

    out.sort(key=lambda v: (v["priority"], v["surface"]))
    return out


# --------------------------------------------------------------------------- #
# constraints
# --------------------------------------------------------------------------- #
def _constraints(osd: dict, metrics: dict, review: dict) -> list:
    """Build the constraint list from measured geometry + review findings."""
    cons = []
    fo = metrics.get("first_order") or {}
    sysd = osd.get("system") or {}

    if fo.get("pmag") is not None and abs(_f(fo["pmag"])) > 1e-6:
        cons.append({"operand": "PMAG", "surface": None,
                     "target": round(_f(fo["pmag"]), 4),
                     "tolerance": 0.5,
                     "why": "保持放大率不变（当前实测值）"})
    if fo.get("efl") is not None:
        cons.append({"operand": "EFFL", "surface": None,
                     "target": round(_f(fo["efl"]), 6),
                     "tolerance": None,
                     "why": "保持有效焦距（当前实测值）"})

    track = metrics.get("total_track_mm")
    if track:
        cons.append({"operand": "TOTR", "surface": None,
                     "target": round(_f(track) * 1.03, 3),
                     "tolerance": None,
                     "why": "系统总长不超过当前值的 103%"})

    # manufacturability constraints derived from the review findings
    for f in review.get("findings") or []:
        rid = f.get("id", "")
        if rid.startswith("MAN-ET"):
            cons.append({"operand": "MNCG", "surface": "全部",
                         "target": 0.3, "tolerance": None,
                         "why": "边缘厚度下限（审查发现边缘过薄）"})
        elif rid.startswith("MAN-CT"):
            cons.append({"operand": "MNCT", "surface": "全部",
                         "target": 0.5, "tolerance": None,
                         "why": "中心厚度下限（审查发现中心过薄）"})
        elif rid.startswith("MAN-RD") or rid.startswith("MAN-SAG"):
            cons.append({"operand": "MNCA", "surface": "全部",
                         "target": 1.5, "tolerance": None,
                         "why": "|R|/半口径 ≥ 1.5（审查发现曲率过陡）"})
        elif rid.startswith("GEO-DIST"):
            cons.append({"operand": "DIMX", "surface": None,
                         "target": 1.0, "tolerance": None,
                         "why": "最大畸变上限"})

    # de-duplicate by operand
    seen = set()
    uniq = []
    for c in cons:
        if c["operand"] in seen:
            continue
        seen.add(c["operand"])
        uniq.append(c)
    return uniq


# --------------------------------------------------------------------------- #
# acceptance criteria
# --------------------------------------------------------------------------- #
def _acceptance(metrics: dict, diagnosis: dict, requirements: dict | None) -> list:
    """Measurable targets, derived from the current values and the diagnosis."""
    out = []
    req = requirements or {}

    spot = metrics.get("spot_worst_rms_um")
    if spot:
        cur = _f(spot)
        target = round(cur * 0.7, 3)
        out.append({"metric": "spot_worst_rms_um", "current": round(cur, 4),
                    "target": target, "unit": "µm",
                    "condition": "全视场，全波长",
                    "why": "最差视场 RMS 光斑降低 30%"})

    mtf = metrics.get("mtf_mid_worst_T")
    if mtf is not None:
        cur = _f(mtf)
        target = round(min(0.6, cur * 1.5 + 0.05), 4)
        out.append({"metric": "mtf_mid_worst_T", "current": round(cur, 4),
                    "target": target, "unit": "MTF",
                    "condition": "中频，全视场，T 方向",
                    "why": "中频 MTF 提升 50% 以上"})

    astig = metrics.get("max_astigmatism_mm")
    if astig:
        cur = _f(astig)
        target = round(cur * 0.3, 6)
        out.append({"metric": "max_astigmatism_mm", "current": round(cur, 6),
                    "target": target, "unit": "mm",
                    "condition": "全视场，全波长",
                    "why": "像散降至当前值的 30%"})

    dist = metrics.get("max_distortion_pct")
    if dist is not None:
        out.append({"metric": "max_distortion_pct", "current": round(_f(dist), 6),
                    "target": max(1.0, round(_f(dist) * 1.2, 4)), "unit": "%",
                    "condition": "全视场",
                    "why": "畸变不超过 1% 且不劣于当前值"})

    if req.get("mtf_target"):
        out.append({"metric": "mtf_at_target_freq", "current": None,
                    "target": req["mtf_target"], "unit": "MTF",
                    "condition": req.get("mtf_condition", ""),
                    "why": "用户指定要求"})
    return out


# --------------------------------------------------------------------------- #
# merit function plan
# --------------------------------------------------------------------------- #
def _mf_plan(diagnosis: dict, review: dict) -> list:
    primary = (diagnosis.get("primary") or {}).get("aberration")
    primary_cn = (diagnosis.get("primary") or {}).get("name_cn") or "未判定"
    stages = [
        {"stage": "阶段 1 — 可行性",
         "goal": "保证几何合法，不看像质",
         "operands": ["MNCG（边缘厚度）", "MNCT（中心厚度）", "MNEG/MNEA（空气间隔）",
                      "MNCA（曲率可加工性）", "MXSD（口径包络）"],
         "variables": "仅审查发现的结构性问题（如光阑口径、过薄元件）",
         "stop_when": "全部几何约束满足，光线无溢出"},
        {"stage": "阶段 2 — 主导像差",
         "goal": f"压制主导像差：{primary_cn}",
         "operands": (["MTFT/MTFS（指定频率）", "DMFS（RMS 光斑）"]
                      if primary in ("astigmatism", "coma", "field_curvature")
                      else ["RWCE/RSCE（波前/光斑）", "LONA（轴向色差）"]
                      if primary == "chromatic"
                      else ["DMFS（RMS 光斑）", "SPHA（球差）"]),
         "variables": "优先级 1 的候选变量",
         "stop_when": "主导像差指标改善 50% 或达到验收标准"},
        {"stage": "阶段 3 — 全视场平衡",
         "goal": "各视场像质均衡，不牺牲轴上换轴外",
         "operands": ["DMFS（全视场）", "MTFT/MTFS", "DIMX（畸变）"],
         "variables": "优先级 1 + 2 的候选变量",
         "stop_when": "最差视场与平均视场的差距缩小"},
        {"stage": "阶段 4 — 精修",
         "goal": "局部收敛",
         "operands": "沿用阶段 3，可加入玻璃替换或非球面",
         "variables": "全部候选变量",
         "stop_when": "DLS 收敛后跑 Hammer，MF 不再下降"},
        {"stage": "阶段 5 — 验证",
         "goal": "不优化，只评估",
         "operands": "—",
         "variables": "—",
         "stop_when": "全部验收标准满足，或明确记录未达标项"},
    ]
    return stages


# --------------------------------------------------------------------------- #
# prompt rendering
# --------------------------------------------------------------------------- #
def _render_markdown(ctx: dict) -> str:
    osd = ctx["osd"]
    met = ctx["metrics"]
    rv = ctx["review"]
    dg = ctx["diagnosis"]
    fo = met.get("first_order") or {}
    sysd = osd.get("system") or {}
    L = []
    A = L.append

    A(f"# 优化任务：{ctx['title']} — 第 {ctx['round']} 轮")
    A("")
    A(f"> 数据来源：`{ctx['source_file']}`")
    A(f"> 模型 SHA-256：`{ctx['sha256']}`")
    A(f"> 生成时间：{ctx['generated_at']}")
    A("")

    # ---- 1. current state ----
    A("## 1. 当前状态（实测数据）")
    A("")
    A("| 指标 | 数值 | 测量条件 |")
    A("|---|---|---|")
    A(f"| EFL | {fo.get('efl')} mm | 近轴 |")
    A(f"| PMAG | {fo.get('pmag')} | — |")
    ap = sysd.get("aperture") or {}
    A(f"| 光阑 | {ap.get('type')} = {ap.get('value')} | — |")
    A(f"| 系统总长 | {met.get('total_track_mm')} mm | 首面至像面 |")
    A(f"| 元件数 / 面数 | {met.get('n_elements')} / {met.get('n_surfaces')} | — |")
    A(f"| 最差 RMS 光斑 | {met.get('spot_worst_rms_um')} µm | 视场 {met.get('spot_worst_field')} |")
    A(f"| MTF 中频最差 (T) | {met.get('mtf_mid_worst_T')} | 全视场 |")
    A(f"| 最大像散 | {met.get('max_astigmatism_mm')} mm | 全视场 |")
    A(f"| 最大畸变 | {met.get('max_distortion_pct')} % | 全视场 |")
    A("")

    # ---- 2. problems ----
    A("## 2. 主要问题（按严重性排序）")
    A("")
    findings = rv.get("findings") or []
    if not findings:
        A("未发现不合格项。")
    for i, f in enumerate(findings[:8], 1):
        ev = f.get("evidence") or {}
        src = f.get("source") or {}
        A(f"{i}. **{f.get('title')}**（{f.get('severity')}）")
        A(f"   - 测量值：{ev.get('value')} {ev.get('unit') or ''}")
        thr = ev.get("threshold")
        if isinstance(thr, dict):
            A(f"   - 阈值：{thr.get('comparator','')} {thr.get('value')} {thr.get('unit') or ''}")
        A(f"   - 证据：{ev.get('detail') or '—'}")
        A(f"   - 来源：[{src.get('kind')}] {src.get('ref')}")
        A("")

    # ---- 3. objective ----
    A("## 3. 本轮目标")
    A("")
    p = dg.get("primary")
    if p:
        A(f"主导像差为 **{p['name_cn']}**（置信度 {p['confidence_label']}）。"
          f"本轮在保持一阶量与机械包络的前提下，优先压制该像差，"
          f"使验收标准全部达标。")
    else:
        A("数据不足以判定主导像差。本轮先修正结构性问题，再评估像质。")
    A("")

    # ---- 4. variables ----
    A("## 4. 候选变量")
    A("")
    A("| 面 | 参数 | 当前值 | 建议范围 | 理由 | 优先级 |")
    A("|---|---|---|---|---|---|")
    for v in ctx["variables"]:
        rng = v.get("suggested_range")
        rng_s = f"{rng[0]} – {rng[1]}" if rng else "—"
        A(f"| {v['surface']} | {v['parameter']} | {v.get('current')} | {rng_s} | "
          f"{v['why']} | {v['priority']} |")
    A("")

    # ---- 5. constraints ----
    A("## 5. 约束（必须满足）")
    A("")
    A("| 操作数 | 面 | 目标值 | 理由 |")
    A("|---|---|---|---|")
    for c in ctx["constraints"]:
        tgt = c["target"]
        if c.get("tolerance"):
            tgt = f"{tgt} ± {c['tolerance']}"
        A(f"| `{c['operand']}` | {c.get('surface') or '—'} | {tgt} | {c['why']} |")
    A("")

    # ---- 6. merit function ----
    A("## 6. 评价函数方案")
    A("")
    for st in ctx["mf_plan"]:
        A(f"### {st['stage']}")
        A(f"- 目标：{st['goal']}")
        ops = st["operands"]
        A(f"- 操作数：{', '.join(ops) if isinstance(ops, list) else ops}")
        A(f"- 变量：{st['variables']}")
        A(f"- 停止条件：{st['stop_when']}")
        A("")

    # ---- 7. acceptance ----
    A("## 7. 验收标准")
    A("")
    A("| 指标 | 当前值 | 目标值 | 单位 | 测量条件 |")
    A("|---|---|---|---|---|")
    for a in ctx["acceptance"]:
        A(f"| {a['metric']} | {a.get('current')} | {a['target']} | {a['unit']} | {a['condition']} |")
    A("")

    # ---- 8. execution ----
    A("## 8. 执行顺序")
    A("")
    n = ctx["round"]
    A("1. 修正第 2 节列出的结构性问题（视场、光阑口径、过薄元件）")
    A(f"2. 保存为 `<base>_r{n}_p1.zmx`，采集数据，验证阶段 1 约束")
    A(f"3. 阶段 2 优化（主导像差），保存 `<base>_r{n}_p2.zmx`，采集，验证")
    A(f"4. 阶段 3 优化（全视场平衡），保存 `<base>_r{n}_p3.zmx`，采集，验证")
    A(f"5. 阶段 4 Hammer 精修，保存 `<base>_r{n}_final.zmx`，完整采集")
    A("6. 生成报告并与本轮基线对比")
    A("")

    # ---- 9. risks ----
    A("## 9. 风险与回退")
    A("")
    A("| 风险 | 应对 |")
    A("|---|---|")
    A("| 主导像差降不下来（物理限制） | 接受并记录，改为优化最佳焦面位置 |")
    A("| 优化后边缘厚度为负 | 提高 `MNCG` 权重，或减少变量 |")
    A("| 玻璃替换导致色差恶化 | 锁定玻璃，只优化几何 |")
    A("| Hammer 陷入局部极小 | 回退到 DLS 结果，换初始点重跑 |")
    A("")
    A(f"**回退点**：`{ctx['source_file']}`（SHA-256 `{ctx['sha256'][:16]}…`）")
    return "\n".join(L)


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #
def _system_title(osd: dict, metrics: dict) -> str:
    """A human title derived from the model itself, not from a filename.

    The .zmx ``Title`` field is often empty, and the file name is meaningless to
    a reader ("stage5_final").  We build a title from the measured first-order
    data so the prompt header says what the system actually is.
    """
    cls = M.system_class(osd, metrics)
    fo = metrics.get("first_order") or {}
    pmag = fo.get("pmag")
    efl = fo.get("efl")
    ap = (osd.get("system") or {}).get("aperture") or {}
    parts = []
    if cls == "microscope_objective":
        if pmag is not None and abs(_f(pmag)) > 1e-6:
            parts.append(f"{abs(_f(pmag)):.0f}× 显微物镜")
        else:
            parts.append("显微物镜")
        if ap.get("type") == "ObjectSpaceNA" and ap.get("value"):
            parts.append(f"NA {_f(ap['value']):g}")
    elif cls == "cooke_triplet":
        parts.append("Cooke 三片式")
        if efl:
            parts.append(f"f={_f(efl):g} mm")
    else:
        parts.append({"telescope": "望远镜", "camera_lens": "照相物镜",
                      "endoscope": "内窥镜物镜"}.get(cls, "光学系统"))
        if efl and abs(_f(efl)) < 1e6:
            parts.append(f"f={_f(efl):g} mm")
    return " ".join(parts) if parts else "光学系统"


def next_round_prompt(osd: dict, analyses: dict, metrics: dict,
                      review: dict, diagnosis: dict,
                      requirements: dict | None = None,
                      round_no: int = 1, title: str | None = None) -> dict:
    """Build the next-round optimization prompt."""
    src = osd.get("source") or {}
    variables = _candidate_variables(osd, metrics, diagnosis, review)
    constraints = _constraints(osd, metrics, review)
    acceptance = _acceptance(metrics, diagnosis, requirements)
    mf_plan = _mf_plan(diagnosis, review)

    ctx = {
        "osd": osd, "metrics": metrics, "review": review, "diagnosis": diagnosis,
        "variables": variables, "constraints": constraints,
        "acceptance": acceptance, "mf_plan": mf_plan,
        "title": title or _system_title(osd, metrics),
        "round": round_no,
        "source_file": src.get("file"),
        "sha256": src.get("sha256") or "",
        "generated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
    }

    p = diagnosis.get("primary")
    objective = (f"压制主导像差 {p['name_cn']}，使验收标准全部达标"
                 if p else "修正结构性问题并改善整体像质")

    return {
        "schema_version": "1.0",
        "generated_at": ctx["generated_at"],
        "objective": objective,
        "diagnosis_summary": (f"主导像差 {p['name_cn']}（置信度 {p['confidence_label']}）"
                              if p else "主导像差未判定"),
        "candidate_variables": variables,
        "constraints": constraints,
        "merit_function_plan": mf_plan,
        "acceptance_criteria": acceptance,
        "execution_order": [
            "修正结构性问题（视场 / 光阑 / 过薄元件）",
            "阶段 1：可行性约束",
            "阶段 2：主导像差",
            "阶段 3：全视场平衡",
            "阶段 4：Hammer 精修",
            "阶段 5：验证与报告",
        ],
        "risks": [
            "主导像差受物理限制无法达标",
            "约束过紧导致优化停滞",
            "玻璃替换引入色差恶化",
            "局部极小值",
        ],
        "rollback": {"file": src.get("file"), "sha256": src.get("sha256")},
        "prompt_markdown": _render_markdown(ctx),
        "provenance": {
            "model_sha256": src.get("sha256"),
            "source_file": src.get("file"),
            "note": ("候选变量与验收目标由实测数据推导；"
                     "阈值与优先级属工程经验（inference）。"),
        },
    }


def format_text(pr: dict) -> str:
    return pr.get("prompt_markdown", "")
