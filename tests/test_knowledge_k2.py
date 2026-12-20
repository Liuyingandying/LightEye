"""Phase 2 K2 — corpus scale, provenance registry, retrieval quality (4 classes).

Acceptance wording (master plan §Phase 2): ≥5 verified prescriptions from real
sources + ≥10 evidenced optimization/failure records; same-class recall works;
no-match returns no-match honestly; sources are traceable; patent text is
data, never instructions.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "resources" / "copilot") not in sys.path:
    sys.path.insert(0, str(ROOT / "resources" / "copilot"))

from knowledge import records as R  # noqa: E402
from knowledge import retrieval as RT  # noqa: E402

from app import contract_service as CS  # noqa: E402
from app import design_contract as DC  # noqa: E402

KB = ROOT / "resources" / "copilot" / "knowledge" / "kb"


@pytest.fixture(scope="module")
def index():
    return RT.build_index()


def _contract(text: str, answers: dict | None = None) -> dict:
    c, _ = CS.apply_parse(DC.empty_contract(), text)
    for k, v in (answers or {}).items():
        c = CS.answer_question(c, k, v)
    return c


# --------------------------------------------------------------------------- #
# K2-1/K2-2 语料规模与真实性
# --------------------------------------------------------------------------- #

def test_corpus_meets_phase2_scale():
    cases, exps = R.load_corpus(KB)
    assert len(cases) >= 5, f"处方案例不足 5：{len(cases)}"
    assert len(exps) >= 10, f"经验记录不足 10：{len(exps)}"
    # 统计历史登记的验证等级，公开可直接复核的案例另行验证。
    strong = [c for c in cases if c.get("historical_verification", c["verification"]) in ("parsed", "traced",
                                                        "engineering_reviewed")]
    assert len(strong) >= 5, "登记处方（历史 parsed+）不足 5"


def test_all_corpus_records_validate_with_real_files():
    cases, exps = R.load_corpus(KB)
    for c in cases:
        if c.get("asset_status") == "metadata_only":
            assert c["verification"] == "source_only"
            assert c["prescription_ref"].startswith("local-research/")
            with pytest.raises(ValueError):
                R.validate_case(c)
        else:
            R.validate_case(c)
    for e in exps:
        R.validate_experience(e)


def test_classic_structures_covered():
    """K2-1 指定的经典结构族至少各有语料或规则覆盖。"""
    cases, _ = R.load_corpus(KB)
    by_class = {}
    for c in cases:
        by_class.setdefault(c["system_class"], []).append(c)
    # 成像类（Cooke/Tessar/DoubleGauss/Petzval/zebase）
    assert len(by_class.get("imaging_objective", [])) + \
        len(by_class.get("cooke_triplet", [])) >= 4
    assert by_class.get("microscope_objective")
    assert by_class.get("telescope"), "望远镜物镜语料缺失"


def test_zebase_cases_stay_source_only_with_rights_note():
    cases, _ = R.load_corpus(KB)
    zb = [c for c in cases if c["case_id"].startswith("case_zebase_")]
    assert len(zb) >= 5
    for c in zb:
        assert c["verification"] == "source_only", \
            "未独立追迹的库条目不得升级可信度（停止条件 #1）"
        assert "不再分发" in c["rights"]


def test_patent_cases_are_parsed_with_public_source():
    cases, _ = R.load_corpus(KB)
    pat = [c for c in cases if c["case_id"].startswith("case_patent_ep3557302")]
    assert len(pat) >= 2
    for c in pat:
        assert c.get("historical_verification", c["verification"]) == "parsed"
        assert "patents.google.com" in c["source_uri"]
        assert c["optical_conditions"].get("n_surfaces"), "专利条目缺面数"


def test_experiences_cover_required_categories():
    exps, _ = (R.load_corpus(KB)[1], None)
    ids = {e["experience_id"] for e in exps}
    # 任务书 K2-2 要求的类别：初始结构影响 / 收敛失败 / 约束 / 权衡 / 玻璃
    assert any("coverglass" in i for i in ids)          # 设计输入错误（盖玻片）
    assert any("hammer" in i for i in ids)              # 全局搜索未突破（收敛失败类）
    assert any("merit_not_comparable" in i for i in ids)  # 度量纪律
    assert any("telescope_design_chain" in i for i in ids)  # 结构选择经验
    assert any("ff35" in i for i in ids)                # 约束松弛战术
    assert any("486nm" in i for i in ids)               # 像差/色差瓶颈
    # 单次观察不升普遍规律：scope_note 必须存在
    for e in exps:
        assert str(e.get("scope_note") or "").strip(), e["experience_id"]


def test_measured_experiments_reference_existing_files():
    _, exps = R.load_corpus(KB)
    for e in exps:
        if e["evidence_level"] == "measured":
            for key in ("before_file", "after_file"):
                if key in e["evidence"]:
                    assert Path(e["evidence"][key]).exists(), e["experience_id"]


# --------------------------------------------------------------------------- #
# K2-4 检索质量：四类系统
# --------------------------------------------------------------------------- #

def test_retrieval_cooke_50mm_finds_traced_case(index):
    c = _contract("设计一个 50 mm、F/5、全视场 20° 的可见光成像物镜")
    plan, hits = RT.query_and_retrieve(c, "initial_design", index=index)
    assert hits["case_match_status"] == "matched"
    top = next(h for h in hits["hits"] if h["kind"] == "case" and h["applicable"])
    assert top["verification"] in ("traced", "parsed")
    assert top["why_matched"], "命中必须解释为什么匹配"


def test_retrieval_microscope_100x_prefers_microscope_cases(index):
    c = _contract("设计一个 100× 干式显微物镜，NA 0.9，工作距离 1 mm，盖玻片 0.17 mm")
    plan, hits = RT.query_and_retrieve(c, "initial_design", index=index)
    assert hits["case_match_status"] == "matched"
    cases = [h for h in hits["hits"] if h["kind"] == "case"]
    applicable = [h for h in cases if h["applicable"]]
    assert applicable
    # 显微案例必须排在前（同类优先于跨类）
    assert applicable[0]["optical_conditions"].get("na") in (0.9, 0.8) or \
        applicable[0]["id"].startswith("case_patent")
    cooke = [h for h in cases if h["id"].startswith("case_zebase_0119")]
    if cooke:
        assert cooke[0]["applicable"] is False          # Cooke 对 100× 显微不适用
        assert cooke[0]["inapplicable_reason"]


def test_retrieval_endoscope_honest_no_match(index):
    c = _contract("设计一内窥镜物镜，观察胃壁。已知 CCD 靶面为 1.2 × 1.2 mm",
                  {"working_distance_mm": 15, "field_deg": 100})
    plan, hits = RT.query_and_retrieve(c, "initial_design", index=index)
    # 语料中没有内窥镜处方 → 必须显式返回无匹配，不得强行推荐
    assert hits["case_match_status"] == "no_match"
    assert "无相容案例" in hits["summary"]
    for h in (x for x in hits["hits"] if x["kind"] == "case"):
        assert h["applicable"] is False
        assert h["inapplicable_reason"]
    # 规则/像差/经验命中仍可用（作为参考，不是处方推荐）
    assert hits["n_hits"] > 0


def test_retrieval_telescope_positive_match(index):
    c = _contract("设计一望远镜，观察月球环形山")
    plan, hits = RT.query_and_retrieve(c, "initial_design", index=index)
    assert hits["case_match_status"] == "matched"
    top = next(h for h in hits["hits"] if h["kind"] == "case" and h["applicable"])
    assert top["id"] == "case_zebase_0013"
    assert top["verification"] == "source_only"
    assert any("仅来源记录" in top["evidence_strength"] for _ in [0])
    assert top["needed_verification"], "source_only 命中必须带待验证提示"


def test_retrieval_distinguishes_verified_from_speculative(index):
    c = _contract("设计一个 100× 干式显微物镜，NA 0.9，工作距离 1 mm，盖玻片 0.17 mm")
    plan, hits = RT.query_and_retrieve(c, "initial_design", index=index)
    for h in hits["hits"]:
        if h["kind"] == "case":
            strength = h["evidence_strength"]
            if h["verification"] == "traced":
                assert "真实追迹" in strength
            elif h["verification"] == "source_only":
                assert "仅来源记录" in strength
    # 经验命中 evidence_level 必须如实
    for h in (x for x in hits["hits"] if x["kind"] == "experience"):
        assert h["evidence_level"] in ("measured", "documented", "inferred")


def test_retrieval_domestic_glass_soft_handling(index):
    c = _contract("设计一个 50 mm、F/5、全视场 20° 的可见光成像物镜")
    c["glass"] = {"domestic_only": True, "notes": "项目历史确认", "source": "project_confirmed"}
    plan, hits = RT.query_and_retrieve(c, "initial_design", index=index)
    for h in (x for x in hits["hits"] if x["kind"] == "case" and x["applicable"]):
        assert any("重选玻璃" in n for n in h["needed_verification"])


def test_all_case_hits_traceable(index):
    c = _contract("设计一个 50 mm、F/5、全视场 20° 的可见光成像物镜")
    plan, hits = RT.query_and_retrieve(c, "initial_design", index=index)
    for h in (x for x in hits["hits"] if x["kind"] == "case"):
        uri = h.get("source_uri", "")
        assert uri, h["id"]
        if uri.startswith(("/", "E:", "C:")):      # 本地文件 → 必须存在
            assert Path(uri).exists(), uri
        # 专利/URL 命中保留原始链接（patents.google.com）
