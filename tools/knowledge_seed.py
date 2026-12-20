# -*- coding: utf-8 -*-
"""K1 corpus seeding — build the *first* real-record KB slice from the asset
inventory.  Re-runnable; every record passes ``records`` validators (including
model-hash-vs-file checks) before it is written.

Corpus produced (real assets only, no fabrication):
  kb/cases/*.json        — traced versions (model+metrics+osd) + patent-prescription
                           source records; zebase bulk stays in the inventory (K2 curates)
  kb/experiences/*.json  — two *measured* optimization records with on-disk evidence

Usage (from desktop_app/):
  python tools/knowledge_seed.py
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

INVENTORY = REPO / "docs" / "evidence" / "phase2_asset_inventory.json"
NOW = datetime.now().astimezone().isoformat(timespec="seconds")


def seed() -> tuple[list[Path], list[Path]]:
    cases, exps = [], []

    # ---- cases: traced versions from the inventory (content-hash deduped) ----
    inv_cases, _ = R.records_from_inventory(INVENTORY, NOW)
    traced = [c for c in inv_cases if c["verification"] == "traced"]
    for c in traced:
        c["scope_note"] = "K1 种子：资产清单自动生成；traced = 同目录存在真实 metrics.json+osd.json"
        cases.append(c)

    # patent prescriptions: 仅来源记录（专利文献，未逐条追迹）
    patent = COURSE / "microscope_100x" / "research" / "02_patent_prescriptions.json"
    if patent.exists():
        cases.append(R.new_case(
            case_id="case_patent_100x_pool",
            system_class="microscope_objective",
            optical_conditions={"origin": "专利处方池（100×/NA0.9 级）",
                                "note": "EP3557302A1 实施例等；逐条追迹在 K2 完成"},
            prescription_ref=patent,
            source_uri=str(patent),
            rights="专利文献引用 · 仅用于课程研究，不散布处方原文",
            validation="课程项目 research/02_patent_prescriptions.md 解析记录",
            verification="parsed",
            created_at=NOW,
            title="专利处方池（显微物镜 100× 级）",
            source_ref="REPORT-100X",
            scope_note="parsed = 处方数据已从专利文本结构化提取；未全部独立追迹",
            notes="K1 只登记池入口；K2 按条建立 case 并逐条 traced",
        ))
    else:
        print(f"WARN: patent pool missing: {patent}")

    # ---- experience 1: 100× 显微物镜 分阶段优化（实测，证据在盘） ----
    stage2 = COURSE / "microscope_100x" / "lenses" / "stage2_start.zmx"
    stage5 = COURSE / "microscope_100x" / "lenses" / "stage5_final.zmx"
    before = COURSE / "microscope_100x" / "analyses" / "final" / "before.json"
    after = COURSE / "microscope_100x" / "analyses" / "final" / "after.json"
    if all(p.exists() for p in (stage2, stage5, before, after)):
        b = json.loads(before.read_text(encoding="utf-8"))
        a = json.loads(after.read_text(encoding="utf-8"))
        exps.append(R.new_experience(
            experience_id="exp_micro100x_staged_optimization",
            baseline_model_hash=R.sha256_file(stage2),
            problem="20×/NA0.9 专利种子缩放至 f=2 mm（100×/管镜 200 mm）后像差巨大："
                    f"轴上 RMS {b['spot_rms_um'][0]:.0f} µm、波前 RMS {b['wavefront']['rms_waves']:.2f}λ，MTF@10lp≈0.02",
            evidence={
                "before_file": str(before), "after_file": str(after),
                "before_label": b.get("label", ""), "after_label": a.get("label", ""),
                "baseline_model": str(stage2), "final_model": str(stage5),
                "measurement": "Zemax 真实追迹（4 波长 486.1/546.1/587.6/656.3 nm；物高 0/0.055/0.11 mm）",
            },
            change="分阶段优化（曲率/厚度/间隔逐步放开；盖玻片改为真实 0.17 mm 后重优化），详见课程报告",
            outcome_metrics={
                "spot_rms_um_before": b["spot_rms_um"], "spot_rms_um_after": a["spot_rms_um"],
                "wavefront_rms_waves_before": b["wavefront"]["rms_waves"],
                "wavefront_rms_waves_after": a["wavefront"]["rms_waves"],
                "mtf10_tangential_onaxis_before": b["mtf"]["fields"][0]["tangential"][1],
                "mtf10_tangential_onaxis_after": a["mtf"]["fields"][0]["tangential"][1],
            },
            tradeoffs="总长与片数（12 片）未变；工作距离 0.261 mm 极短是该路线的固有代价；"
                      "像差量级下降约 30×，但公差敏感度未评估（K2 补公差经验）",
            conditions={"system_class": "microscope_objective", "na": 0.9,
                        "magnification": -100.0, "wd_mm": 0.261, "efl_mm": 2.0,
                        "conjugate": "finite", "element_count": 12,
                        "wavelengths_nm": [486.1, 546.1, 587.6, 656.3]},
            failed_reason="无（最终成功）；中途盖玻片按 0 mm 假设的中间结果无效，改为真实 0.17 mm 后重跑",
            evidence_level="measured",
            created_at=NOW,
            case_ref="case_patent_100x_pool",
            scope_note="单次课程优化记录；适用范围限于该结构族与相近 NA/WD，不得外推为普遍规律",
            related_files=[str(stage5)],
        ))
    else:
        print("WARN: microscope experience evidence files missing")

    # ---- experience 2: Cooke 50 mm 基线→优化（实测权衡：畸变换 RMS） ----
    cooke_base = COURSE / "optical_design_copilot" / "data" / "projects" / "cooke_triplet" / \
        "versions" / "20261104_214627_baseline"
    cooke_opt = COURSE / "optical_design_copilot" / "data" / "projects" / "cooke_triplet" / \
        "versions" / "20261104_214644_optimized"
    if (cooke_base / "metrics.json").exists() and (cooke_opt / "metrics.json").exists():
        mb = json.loads((cooke_base / "metrics.json").read_text(encoding="utf-8"))
        mo = json.loads((cooke_opt / "metrics.json").read_text(encoding="utf-8"))
        exps.append(R.new_experience(
            experience_id="exp_cooke50_baseline_optimized",
            baseline_model_hash=R.sha256_file(cooke_base / "model.zmx"),
            problem="Cooke 50 mm / F/5 种子（3 片）初始像差未校正："
                    f"最差视场 RMS {mb.get('spot_worst_rms_um'):.2f} µm",
            evidence={
                "before_file": str(cooke_base / "metrics.json"),
                "after_file": str(cooke_opt / "metrics.json"),
                "measurement": "Copilot 采集管线 metrics.json（真实 Zemax）",
            },
            change="分阶段优化曲率/厚度/间隔（ Copilot 管线 optimized 版本）",
            outcome_metrics={
                "spot_worst_rms_um_before": mb.get("spot_worst_rms_um"),
                "spot_worst_rms_um_after": mo.get("spot_worst_rms_um"),
                "max_distortion_pct_before": mb.get("max_distortion_pct"),
                "max_distortion_pct_after": mo.get("max_distortion_pct"),
            },
            tradeoffs="最差视场 RMS 16.18→15.53 µm 改善有限，最大畸变 0.064%→0.136% 恶化——"
                      "以畸变换视场像差的权衡实例；MTF 数据见各版本 analyses.json",
            conditions={"system_class": "imaging_objective", "efl_mm": 50.0,
                        "working_fno": 4.98, "conjugate": "infinite",
                        "element_count": 3, "n_surfaces": mb.get("n_surfaces")},
            failed_reason="部分：最大畸变 0.064%→0.136% 恶化，RMS 改善有限——权衡被如实记录而非隐藏",
            evidence_level="measured",
            created_at=NOW,
            case_ref="case_" + R.sha256_file(cooke_opt / "model.zmx")[:12],
            scope_note="单一 3 片 Cooke 实例；优化幅度有限，不得作为'该流程有效'的一般性证据",
        ))
    else:
        print("WARN: cooke metrics missing")

    written_cases = [R.save_record(c) for c in cases]
    written_exps = [R.save_record(e) for e in exps]
    return written_cases, written_exps


def main() -> int:
    wc, we = seed()
    print(f"cases written: {len(wc)}")
    for p in wc:
        print("  ", p.name)
    print(f"experiences written: {len(we)}")
    for p in we:
        print("  ", p.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
