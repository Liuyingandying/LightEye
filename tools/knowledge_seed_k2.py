# -*- coding: utf-8 -*-
"""K2 corpus expansion — curated real records only (no fabrication).

Adds to the K1 corpus:
  cases        stage2_start (traced, course before.json) + 2 parsed patent
               prescriptions (EP3557302A1 Objective 1 / Example 5) + 4 zebase
               classics (source_only: Cooke/Tessar/DoubleGauss/Petzval)
  experiences  7 documented experiences extracted from the real course report
               data (microscope_100x/reports/report_data.json) and the two
               course design reports (telescope / full-frame 35 mm)

Every record passes ``records`` validators (hash-vs-file checks included).
Stop-rule compliance: nothing is upgraded beyond what on-disk evidence
supports; zebase items stay ``source_only`` (no formal license text found).
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
COURSE = REPO.parent
sys.path.insert(0, str(REPO / "resources" / "copilot"))

from knowledge import records as R  # noqa: E402

NOW = datetime.now().astimezone().isoformat(timespec="seconds")
REPORT_DATA = COURSE / "microscope_100x" / "reports" / "report_data.json"
PATENTS = COURSE / "microscope_100x" / "research" / "02_patent_prescriptions.json"
ZEBASE = COURSE / "microscope_100x" / "research" / "zebase_zmx"
ZEBASE_META = COURSE / "microscope_100x" / "research" / "zebase_meta.json"
TELESCOPE_DOCX = COURSE / "望远镜光学系统设计.docx"
FF_DOCX = COURSE / "设计报告3 全画幅的微单镜头设计.docx"

ZEBASE_RIGHTS = ("zebase 社区镜头库：条目级来源标注完整（Laikin/Kingslake/USP 专利/"
                 "ZEMAX Development Corporation），但未随库提供正式许可证文本 → "
                 "仅本地参考研究引用，不再分发；不入默认推荐")


def _zebase_entry(zid: int) -> dict | None:
    meta = json.loads(ZEBASE_META.read_text(encoding="utf-8"))
    for it in meta:
        if it.get("id") == zid:
            return it
    return None


def seed_cases() -> list[dict]:
    cases = []

    # ---- C5: stage2_start —— 课程 100× 显微物镜优化起点（traced：before.json 实测）----
    stage2 = COURSE / "microscope_100x" / "lenses" / "stage2_start.zmx"
    before = COURSE / "microscope_100x" / "analyses" / "final" / "before.json"
    if stage2.exists() and before.exists():
        b = json.loads(before.read_text(encoding="utf-8"))
        s = b.get("system") or {}
        cases.append(R.new_case(
            case_id="case_micro100x_stage2_start",
            system_class="microscope_objective",
            optical_conditions={
                "na": s.get("na"), "magnification": s.get("magnification"),
                "wd_mm": s.get("wd_mm"), "efl_mm": s.get("efl_mm"),
                "element_count": s.get("element_count"),
                "total_track_mm": s.get("total_track_mm"),
                "wavelengths_nm": [486.1, 546.1, 587.6, 656.3],
                "state": "专利种子缩放后、优化前（未校正）",
            },
            prescription_ref=stage2,
            source_uri=str(stage2),
            rights="内部课程数据 · 仅用于本项目",
            validation=f"真实 Zemax 追迹记录 before.json（spot RMS "
                       f"{b['spot_rms_um'][0]:.0f} µm、WFE RMS {b['wavefront']['rms_waves']:.2f}λ）",
            verification="traced",
            created_at=NOW,
            title="microscope_100x / stage2_start（优化起点）",
            source_ref="REPORT-100X",
            scope_note="未经优化的移植起点；用于对比优化效果，不作为可交付处方",
            evidence_refs=[str(before)],
        ))

    # ---- C6/C7: EP3557302A1 专利处方（parsed：结构化提取自专利文本）----
    if PATENTS.exists():
        patents = json.loads(PATENTS.read_text(encoding="utf-8"))
        picked = {"Objective 1": "case_patent_ep3557302_obj1",
                  "Objective 5": "case_patent_ep3557302_obj5"}
        for it in patents:
            name = str(it.get("example") or "")
            if name not in picked:
                continue
            surfaces = it.get("surfaces") or []
            cases.append(R.new_case(
                case_id=picked[name],
                system_class="microscope_objective",
                optical_conditions={
                    "magnification": it.get("magnification"),
                    "na": it.get("na"),
                    "working_distance_mm": it.get("working_distance_mm"),
                    "cover_glass_mm": it.get("cover_glass_mm"),
                    "wavelengths_nm": it.get("wavelengths_nm"),
                    "n_elements": it.get("n_elements"),
                    "n_surfaces": it.get("n_surfaces"),
                    "stop_surface": it.get("stop_surface"),
                    "incomplete": it.get("incomplete"),
                    "patent_example": name,
                },
                prescription_ref=PATENTS,
                source_uri=str(it.get("source_url") or "https://patents.google.com/patent/EP3557302A1/en"),
                rights="专利公开文本（EP3557302A1, Olympus Corp）；引用与教学使用，处方权利随专利条款",
                validation=f"课程项目结构化解析（{len(surfaces)} 面）；incomplete={it.get('incomplete')}；"
                           "notes: " + str(it.get("notes") or "")[:120],
                verification="parsed",
                created_at=NOW,
                title=f"EP3557302A1 {name}（{it.get('magnification')}×/NA{it.get('na')} 干式）",
                source_ref="REPORT-100X",
                scope_note="parsed = 从专利文本结构化提取，未经本方独立追迹；"
                           "无半口径/光阑信息时需按专利原文补齐后才能追迹",
                notes=str(it.get("notes") or ""),
            ))

    # ---- C8..C11: zebase 经典结构（source_only：来源标注完整、无正式许可证）----
    zebase_picks = [
        (119, "cooke_triplet", "COOKE TRIPLET USP 3176582"),
        (195, "imaging_objective", "TESSAR LENS f/4.5"),
        (257, "imaging_objective", "DOUBLE GAUSS f/2.5"),
        (222, "imaging_objective", "PETZVAL f/1.4"),
        (13, "telescope", "TELESCOPE OBJECTIVE（双胶合，efl100/f7）"),
    ]
    for zid, cls, label in zebase_picks:
        it = _zebase_entry(zid)
        if not it:
            print(f"WARN: zebase #{zid} ({label}) not found")
            continue
        f = ZEBASE / it["file"]
        if not f.exists():
            print(f"WARN: zebase file missing: {f}")
            continue
        cases.append(R.new_case(
            case_id=f"case_zebase_{zid:04d}",
            system_class=cls,
            optical_conditions={
                "efl_mm": it.get("efl"), "working_fno": it.get("fno"),
                "n_elements": it.get("nelem"), "n_surfaces": it.get("nsurf"),
                "n_wavelengths": it.get("nlam"),
                "wavelength_min_nm": it.get("lmin"), "wavelength_max_nm": it.get("lmax"),
                "library_reported": {"rms_axis_mm": it.get("rms0"),
                                     "rms_field_mm": it.get("rmsf"),
                                     "mtf50": it.get("mtf50")},
                "structure_name": it.get("name"),
            },
            prescription_ref=f,
            source_uri=str(f),
            rights=ZEBASE_RIGHTS,
            validation=f"zebase 元数据（{it.get('notes', '')[:80]}）；本方未独立追迹",
            verification="source_only",
            created_at=NOW,
            title=f"zebase #{zid} {label}",
            scope_note="经典结构出处明确（书籍图号/专利号），按计划书 §6.1 属"
                       "'仅来源记录'；追迹与玻璃核验在后续里程碑按需进行",
            notes=f"library note: {it.get('notes', '')}",
        ))
    return cases


def seed_experiences() -> list[dict]:
    exps = []
    rd = json.loads(REPORT_DATA.read_text(encoding="utf-8")) if REPORT_DATA.exists() else {}

    def ev_report():
        return {"file": str(REPORT_DATA), "type": "结构化课程报告数据（真实设计过程记录）"}

    # ---- E3: 盖玻片不可随缩放（定量，实测教训）----
    exps.append(R.new_experience(
        experience_id="exp_micro100x_coverglass_no_scale",
        baseline_model_hash="",
        problem="将专利种子按焦距缩放时，若把盖玻片厚度一起缩放（0.17→0.0378 mm），"
                "与真实 0.17 mm 盖玻片严重失配，轴向球差与色差将无法平衡",
        evidence={**ev_report(), "field": "architecture",
                  "quote": "缩放时不能把盖玻片一起缩小……保留真实 0.17 mm N-BK7 盖玻片（物面位于盖玻片下表面）"},
        change="缩放后保留真实盖玻片厚度（0.17 mm N-BK7），物面置于盖玻片下表面，再重新优化",
        outcome_metrics={"cover_glass_scaled_wrong_mm": 0.0378, "cover_glass_real_mm": 0.17},
        tradeoffs="保留真实盖玻片压缩了可用工作距离（见 exp_micro100x_wd_geometry_limit）",
        conditions={"system_class": "microscope_objective", "na": 0.9,
                    "magnification": -100.0, "conjugate": "finite",
                    "cover_glass_mm": 0.17},
        failed_reason="初始做法（按比例缩放盖玻片）不可行，属设计输入错误而非优化失败",
        evidence_level="documented",
        created_at=NOW,
        case_ref="case_micro100x_stage2_start",
        scope_note="适用于有限共轭高 NA 显微物镜的种子迁移；其他类别未验证",
    ))

    # ---- E4: NA0.9 干式 WD 受前组几何限制 ----
    exps.append(R.new_experience(
        experience_id="exp_micro100x_wd_geometry_limit",
        baseline_model_hash="",
        problem="NA0.9 干式系统中盖玻片/首面之间光束高度压缩，工作距离受前组深弯月透镜几何限制",
        evidence={**ev_report(), "field": "architecture",
                  "quote": "工作距受前组深弯月透镜几何限制，最终 WD（盖玻片上表面→首面）为 0.0938 mm，"
                           "物面→首面 0.2638 mm，这是该架构的固有代价"},
        change="（架构认知）前组双片 K-LaFK58 深弯月透镜承担大 NA 光焦度与球差/彗差校正",
        outcome_metrics={"wd_glass_to_first_mm": 0.0938, "wd_object_to_first_mm": 0.2638},
        tradeoffs="高 NA 与长工作距离在该架构下互斥；需求若要求 WD≥1 mm 需改架构或降 NA",
        conditions={"system_class": "microscope_objective", "na": 0.9,
                    "element_count": 12, "conjugate": "finite"},
        failed_reason="无（结构固有约束的认知记录）",
        evidence_level="documented",
        created_at=NOW,
        case_ref="case_patent_ep3557302_obj5",
        scope_note="单一架构实例；对相近 NA/浸液方案的外推需重新核验",
    ))

    # ---- E5: OPDX+高斯求积 RMS 波前评价函数首轮 DLS 效果 ----
    before = COURSE / "microscope_100x" / "analyses" / "final" / "before.json"
    b = json.loads(before.read_text(encoding="utf-8")) if before.exists() else {}
    exps.append(R.new_experience(
        experience_id="exp_micro100x_opdx_first_dls",
        baseline_model_hash="",
        problem=f"移植起点像差巨大（WFE RMS {b.get('wavefront', {}).get('rms_waves')}λ，"
                f"轴上 spot RMS {b.get('spot_rms_um', [None])[0]} µm）",
        evidence={"files": [str(REPORT_DATA), str(before)], "type": "报告+实测 JSON",
                  "field": "optimization_notes"},
        change="第一轮阻尼最小二乘采用密集 OPDX 光瞳采样 + 高斯求积的 RMS 波前评价函数",
        outcome_metrics={"wfe_rms_waves_before": b.get("wavefront", {}).get("rms_waves"),
                         "wfe_rms_waves_after_stage1": 0.022,
                         "reduction_factor": "≈260×"},
        tradeoffs="首轮未加厚度/放大率约束；约束在后续阶段加入",
        conditions={"system_class": "microscope_objective", "na": 0.9,
                    "wavelengths_nm": [486.1, 546.1, 587.6, 656.3]},
        failed_reason="无（阶段一成功）",
        evidence_level="documented",
        created_at=NOW,
        case_ref="case_micro100x_stage2_start",
        scope_note="单次实验；OPDX 采样密度与求积点数未单独做敏感性分析",
    ))

    # ---- E6: 跨阶段 Merit 数值不可直接比较 ----
    exps.append(R.new_experience(
        experience_id="exp_micro100x_merit_not_comparable",
        baseline_model_hash="",
        problem="优化分 5 阶段进行，各阶段评价函数权重与包含的约束不同",
        evidence={**ev_report(), "field": "optimization_strategy",
                  "quote": "评价函数的权重在不同阶段有调整，因此不同阶段的 Merit 数值不能直接横向比较"},
        change="跨阶段评价统一改用波前 RMS、点列图、MTF 作为共同指标；Merit 仅记录原始值",
        outcome_metrics={"adopted_common_metrics": ["wavefront_rms_lambda", "spot_rms_um", "mtf"]},
        tradeoffs="以额外记录三类指标为代价，换取跨阶段可比性",
        conditions={"optimization": "分阶段 DLS + 约束逐步加入"},
        failed_reason="无（方法论修正）",
        evidence_level="documented",
        created_at=NOW,
        scope_note="对任何分阶段优化都成立的度量纪律提醒，但实例来自本项目",
    ))

    # ---- E7: Hammer 全局搜索未突破 DLS 局部解 ----
    exps.append(R.new_experience(
        experience_id="exp_micro100x_hammer_no_better",
        baseline_model_hash="",
        problem="厚度约束下担心 DLS 停在局部极小",
        evidence={**ev_report(), "field": "optimization_notes",
                  "quote": "Hammer 全局搜索在厚度约束下未找到优于当前 DLS 的解（优化器返回 ok=False），因此保留 DLS 结果"},
        change="尝试 Hammer 全局搜索；失败后保留 DLS 解并以波前 RMS 精修收尾",
        outcome_metrics={"hammer_ok": False, "final_merit": 0.00951,
                         "final_wfe_rms_waves": 0.0116},
        tradeoffs="全局搜索耗时未换得更优解；本次不构成'Hammer 无用'的一般结论",
        conditions={"system_class": "microscope_objective", "na": 0.9,
                    "constraints": "CTGT/CTLT/ETGT/PMAG/REAY + 0.06 mm 最小空气间隔"},
        failed_reason="Hammer 未找到更优解（ok=False）——单次事件，非规律",
        evidence_level="documented",
        created_at=NOW,
        scope_note="严禁把单次 Hammer 失败推广为普遍规律（任务书 §五）",
    ))

    # ---- E8: 真实玻璃重建近轴精度 ----
    exps.append(R.new_experience(
        experience_id="exp_micro100x_glass_rebuild_accuracy",
        baseline_model_hash="",
        problem="专利处方使用模型玻璃/简化数据，需要用真实玻璃库重建",
        evidence={**ev_report(), "field": "architecture",
                  "quote": "先用真实玻璃库重建该结构，近轴 EFL 为 9.009 mm，与专利值 8.9986 mm 相差 +0.12%"},
        change="按专利玻璃映射（glass_mapping）用真实库存玻璃重建 12 片结构",
        outcome_metrics={"paraxial_efl_rebuilt_mm": 9.009, "paraxial_efl_patent_mm": 8.9986,
                         "rel_deviation_pct": 0.12},
        tradeoffs="重建精度好，但原生倍率像质未验收（该次运行未落盘分析日志）——过程数据缺失如实记录",
        conditions={"system_class": "microscope_objective", "na": 0.9,
                    "glass_source": "真实玻璃库 + 专利 glass_mapping"},
        failed_reason="无",
        evidence_level="documented",
        created_at=NOW,
        case_ref="case_patent_ep3557302_obj5",
        scope_note="单实例精度记录；不同专利/玻璃库组合的偏差未知",
    ))

    # ---- E9: 486 nm 色差通道为短板 ----
    exps.append(R.new_experience(
        experience_id="exp_micro100x_486nm_bottleneck",
        baseline_model_hash="",
        problem="最终系统全视场像质受 486 nm 通道限制",
        evidence={**ev_report(), "field": "performance_summary",
                  "quote": "其中 486 nm 通道为短板，边缘视场单波长 RMS 波前约 0.065 λ，546–656 nm 接近衍射极限"},
        change="（认知记录）多色复消色差中短波端是校正瓶颈；后续玻璃选择优先改善蓝端",
        outcome_metrics={"edge_wfe_rms_486nm_lambda": 0.065,
                         "edge_wfe_rms_546_656nm": "近衍射极限"},
        tradeoffs="蓝端改善通常需更高价色散玻璃或更复杂结构（成本/片数权衡）",
        conditions={"system_class": "microscope_objective", "na": 0.9,
                    "wavelengths_nm": [486.1, 546.1, 587.6, 656.3]},
        failed_reason="无（验收内短板记录）",
        evidence_level="documented",
        created_at=NOW,
        scope_note="本架构实例；是否普遍成立待更多案例",
    ))

    # ---- E10: 望远镜设计决策链（课程报告）----
    if TELESCOPE_DOCX.exists():
        exps.append(R.new_experience(
            experience_id="exp_telescope_design_chain",
            baseline_model_hash="",
            problem="目视望远镜设计参数链（倍率/口径/视场/出瞳/焦距分配）的确定顺序",
            evidence={"file": str(TELESCOPE_DOCX), "type": "课程设计报告（Code V 实作）",
                      "key_points": ["出瞳直径按白昼瞳孔 2–3 mm 选取（D'=3 mm）",
                                     "分辨判据 140″ 定最小口径 → 入瞳 D=16 mm",
                                     "工作放大率取有效放大率的 2–3 倍（避免人眼疲劳）",
                                     "物镜三分离 + 无畸变目镜初始取型；f_物=160 mm、f_目=10.625 mm"]},
            change="按 观察目标分辨判据 → 口径 → 倍率 → 出瞳 → 焦距分配 的顺序确定参数",
            outcome_metrics={"exit_pupil_mm": 3.0, "magnification": 15.0,
                             "entrance_pupil_mm": 16.0, "objective_efl_mm": 160.0},
            tradeoffs="倍率取高牺牲出瞳亮度；口径由分辨判据而非集光力主导",
            conditions={"system_class": "telescope", "conjugate": "afocal",
                        "usage": "目视观察", "design_tool": "Code V（报告实作）"},
            failed_reason="无",
            evidence_level="documented",
            created_at=NOW,
            scope_note="小型目视望远镜课程实例；摄影路线不适用",
        ))

    # ---- E11: 全画幅 35 mm 报告——约束松弛再收紧的优化战术 ----
    if FF_DOCX.exists():
        exps.append(R.new_experience(
            experience_id="exp_ff35_total_length_relax_tactic",
            baseline_model_hash="",
            problem="全画幅 35 mm F/1.4 微单镜头：总长 ≤100 mm 约束与初始优化冲突",
            evidence={"file": str(FF_DOCX), "type": "课程设计报告（Code V 实作）",
                      "spec": {"efl_mm": 35, "fno_max": 1.4, "distortion": "-2%~+1%",
                               "bfl_min_mm": 16.5, "image_circle_mm": 43.27,
                               "total_length_max_mm": 100,
                               "mtf": "60 lp/mm 中心至 0.8 视场 ≥ 0.5"}},
            change="优化初期先放宽总长至 180 mm 让像差收敛，再逐步收紧——"
                   "报告原文：'为方便优化光学总长设大，为 180mm'",
            outcome_metrics={"tactic": "constraint relax-then-tighten",
                             "relaxed_total_length_mm": 180},
            tradeoffs="松弛-收紧策略牺牲优化轮次；避免早期硬约束把评价函数引入不可行域",
            conditions={"system_class": "imaging_objective", "conjugate": "infinite",
                        "fno": 1.4, "design_tool": "Code V（报告实作）"},
            failed_reason="无",
            evidence_level="documented",
            created_at=NOW,
            scope_note="单次课程实例；与 K1 feasibility 的约束冲突判定互补（先松弛后收紧 vs 先改需求）",
        ))
    return exps


def main() -> int:
    wc = [R.save_record(c) for c in seed_cases()]
    we = [R.save_record(e) for e in seed_experiences()]
    print(f"new cases: {len(wc)}")
    for p in wc:
        print("  ", p.name)
    print(f"new experiences: {len(we)}")
    for p in we:
        print("  ", p.name)
    cases, exps = R.load_corpus()
    print(f"corpus totals: cases={len(cases)} experiences={len(exps)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
