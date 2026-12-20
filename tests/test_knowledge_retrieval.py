"""Phase 2 K1 — knowledge records, corpus integrity, retrieval vs Case A/B.

Fixtures build contracts through the *real* service layer (same code the UI
uses); the corpus/index are the real files shipped under knowledge/kb.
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
TELESCOPE_TEXT = "设计一望远镜，观察月球环形山"
ENDOSCOPE_TEXT = "设计一内窥镜物镜，观察胃壁。已知 CCD 靶面为 1.2 × 1.2 mm"


@pytest.fixture(scope="module")
def index():
    return RT.build_index()


@pytest.fixture(scope="module")
def contract_telescope():
    c, _ = CS.apply_parse(DC.empty_contract(), TELESCOPE_TEXT)
    return c


@pytest.fixture(scope="module")
def contract_endoscope():
    c, _ = CS.apply_parse(DC.empty_contract(), ENDOSCOPE_TEXT)
    c = CS.answer_question(c, "working_distance_mm", 15)
    c = CS.answer_question(c, "field_deg", 100)
    return c


# --------------------------------------------------------------------------- #
# corpus integrity（去重/唯一性/无伪造）
# --------------------------------------------------------------------------- #

def test_index_ids_unique_and_counts(index):
    assert index["id_unique"] is True
    assert len(index["rules"]) == 29  # 28 baseline + SPEC-GLASS-001 (B4)
    assert len(index["aberrations"]) == 10
    assert len(index["sources"]) == 13
    assert not index["corrupt_records"]


def test_corpus_records_pass_validators_and_hashes():
    cases, exps = R.load_corpus(KB)
    assert cases and exps
    for c in cases:
        if c.get("asset_status") == "metadata_only":
            assert c["verification"] == "source_only"
            assert c["model_hash"] and c["source_uri"]
        else:
            R.validate_case(c)          # re-checks model_hash against the real file
        assert c["verification"] in R.VERIFICATION_LADDER
    for e in exps:
        R.validate_experience(e)
        assert e["evidence_level"] in R.EVIDENCE_LEVELS
        assert e["conditions"], "无条件记录不得入库"


def test_corpus_has_no_duplicate_content_hashes():
    """同哈希仅允许一种情形：多条 parsed 专利条目共享同一结构化容器文件
    （各条 optical_conditions 必须不同，否则视为重复入库）。"""
    cases, _ = R.load_corpus(KB)
    seen = {}
    for c in cases:
        key = (c["model_hash"], json.dumps(c["optical_conditions"], sort_keys=True,
                                           ensure_ascii=False))
        assert key not in seen, f"重复入库：{c['case_id']} vs {seen.get(key)}"
        seen[key] = c["case_id"]
    by_hash = {}
    for c in cases:
        by_hash.setdefault(c["model_hash"], []).append(c)
    for h, group in by_hash.items():
        if len(group) > 1:
            assert all(c.get("historical_verification", c["verification"]) == "parsed" for c in group), h


def test_traced_cases_have_real_evidence_files():
    cases, _ = R.load_corpus(KB)
    traced = [c for c in cases if c["verification"] == "traced"]
    assert traced, "至少应有一个真实追迹案例"
    for c in traced:
        refs = c.get("evidence_refs") or []
        assert refs, f"traced 案例缺证据链：{c['case_id']}"
        for r in refs:
            assert Path(r).exists(), (c["case_id"], r)


def test_measured_experience_files_exist():
    _, exps = R.load_corpus(KB)
    measured = [e for e in exps if e["evidence_level"] == "measured"]
    assert sum(e.get("historical_evidence_level", e["evidence_level"]) == "measured"
               for e in exps) >= 2
    public = next(e for e in exps if e["experience_id"] == "exp_le50_comparison")
    assert public["asset_status"] == "verified"
    for key, phase in (("before_file", "before"), ("after_file", "after")):
        m = json.loads(Path(public["evidence"][key]).read_text("utf8"))
        for metric in ("spot_worst_rms_um", "max_distortion_pct"):
            assert m[metric] == public["outcome_metrics"][metric + "_" + phase]
    for e in measured:
        for key in ("before_file", "after_file"):
            assert Path(e["evidence"][key]).exists(), e["experience_id"]


def test_validator_rejects_forged_hash(tmp_path):
    cases, _ = R.load_corpus(KB)
    real = next(c for c in cases if c["case_id"] == "case_le50_optimized")
    forged = dict(real, case_id="case_forged_test", model_hash="0" * 64)
    with pytest.raises(ValueError, match="model_hash 与文件不符"):
        R.validate_case(forged)


def test_validator_rejects_missing_prescription(tmp_path):
    cases, _ = R.load_corpus(KB)
    real = next(c for c in cases if c["case_id"] == "case_le50_optimized")
    bad = dict(real, case_id="case_missing_file", prescription_ref=str(tmp_path / "nope.zmx"))
    with pytest.raises(ValueError, match="不存在"):
        R.validate_case(bad)


# --------------------------------------------------------------------------- #
# query plan（与契约兼容；禁区不可覆盖）
# --------------------------------------------------------------------------- #

def test_query_plan_case_a_telescope(contract_telescope):
    plan = RT.query_for_contract(contract_telescope, "initial_design")
    assert plan["system_class"] == "telescope"
    assert plan["constraints"]["conjugate"] == "afocal"
    purposes = {q["purpose"] for q in plan["queries"]}
    assert "structure_seed" in purposes
    # 望远镜契约没有 NA/F# —— 计划不得编造
    assert "na" not in plan["constraints"] and "working_fno" not in plan["constraints"]


def test_query_plan_case_b_endoscope(contract_endoscope):
    plan = RT.query_for_contract(contract_endoscope, "optimization")
    assert plan["system_class"] == "endoscope"
    assert plan["constraints"]["conjugate"] == "finite"
    assert plan["constraints"]["working_distance_mm"] == 15.0
    purposes = {q["purpose"] for q in plan["queries"]}
    assert {"aberration_strategy", "experience_similar"} <= purposes


def test_banned_carries_user_hard_constraints_only():
    c, _ = CS.apply_parse(DC.empty_contract(), ENDOSCOPE_TEXT)
    c["hard_constraints"] = [{"key": "text", "label": "硬约束", "value": "不得使用非球面"}]
    c["glass"] = {"domestic_only": True, "notes": "", "source": "project_confirmed"}
    plan = RT.query_for_contract(c, "initial_design")
    values = [str(b["value"]) for b in plan["banned"]]
    assert any("非球面" in v for v in values)
    assert any("国产玻璃" in v for v in values)


def test_invalid_stage_falls_back_safely(contract_telescope):
    plan = RT.query_for_contract(contract_telescope, "nonsense")
    assert plan["stage"] == "initial_design"


# --------------------------------------------------------------------------- #
# retrieval（兼容性/禁区/诚实标注）
# --------------------------------------------------------------------------- #

def test_retrieval_ranking_cooke_contract_finds_cooke_case():
    c, _ = CS.apply_parse(DC.empty_contract(), "设计一个 50 mm、F/5、全视场 20° 的可见光成像物镜")
    plan, hits = RT.query_and_retrieve(c, "initial_design", index=RT.build_index())
    case_hits = [h for h in hits["hits"] if h["kind"] == "case"]
    assert case_hits, "应能召回条件相容案例"
    first = case_hits[0]
    assert first["applicable"] is True
    assert first["verification"] == "traced"
    assert any("F/# 相容" in w or "EFL 相容" in w for w in first["why_matched"])
    # applicable 的命中里，traced 且差异少的排最前
    applicable_cases = [h for h in case_hits if h["applicable"]]
    assert applicable_cases and applicable_cases[0] is first


def test_retrieval_class_mismatch_is_not_applicable(contract_endoscope, index):
    plan, hits = RT.query_and_retrieve(contract_endoscope, "initial_design", index=index)
    cases = {h["id"]: h for h in hits["hits"] if h["kind"] == "case"}
    cooke = cases.get("case_le50_optimized")
    assert cooke is not None
    assert cooke["applicable"] is False            # Cooke 案例对内窥镜需求不适用
    assert cooke["inapplicable_reason"]            # 且给出原因（不静默）


def test_domestic_glass_constraint_never_silently_filters():
    c, _ = CS.apply_parse(DC.empty_contract(), "设计一个 50 mm、F/5、全视场 20° 的可见光成像物镜")
    c["glass"] = {"domestic_only": True, "notes": "项目历史确认", "source": "project_confirmed"}
    plan, hits = RT.query_and_retrieve(c, "initial_design", index=RT.build_index())
    case_hits = [h for h in hits["hits"] if h["kind"] == "case" and h["applicable"]]
    # 同类结构参考不被"仅国产玻璃"整体禁用，但每条都带"必须重选玻璃"提示
    assert case_hits
    for h in case_hits:
        assert any("重选玻璃" in n for n in h["needed_verification"]), h["id"]
        assert all("国产玻璃" not in r for r in (h["inapplicable_reason"] or []))


def test_every_hit_carries_provenance_and_needed_verification(contract_endoscope, index):
    plan, hits = RT.query_and_retrieve(contract_endoscope, "initial_design", index=index)
    assert hits["n_hits"] > 0
    for h in hits["hits"]:
        assert {"why_matched", "differences", "applicable", "untrusted_source_text",
                "needed_verification"} <= set(h), h.get("id")
        if h["kind"] in ("rule", "aberration"):
            assert h.get("source_ref"), f"规则/像差命中缺来源: {h['id']}"
        if h["kind"] == "case":
            assert h.get("source_uri"), "案例命中缺 source_uri"


def test_patent_hits_flagged_as_untrusted_text(contract_endoscope, index):
    plan, hits = RT.query_and_retrieve(contract_endoscope, "initial_design", index=index)
    patent = [h for h in hits["hits"] if h["id"] == "case_patent_100x_pool"]
    assert patent and patent[0]["untrusted_source_text"] is True


def test_experience_hits_require_retest_when_conditions_differ(contract_endoscope, index):
    plan, hits = RT.query_and_retrieve(contract_endoscope, "optimization", index=index)
    exps = [h for h in hits["hits"] if h["kind"] == "experience"]
    for h in exps:
        # 100× 显微经验 vs 内窥镜需求：条件不同 → 必须提示复测，不得直接迁移
        assert h["needed_verification"], h["id"]


def test_retrieval_note_honesty(index):
    assert "不得覆盖用户硬约束" in RT.query_for_contract({}, "initial_design")["note"]
    c, _ = CS.apply_parse(DC.empty_contract(), ENDOSCOPE_TEXT)
    plan, hits = RT.query_and_retrieve(c, "design_review", index=index)
    assert "不适用" in hits["note"] or "不得覆盖" in hits["note"]

def test_public_cooke_available_without_research_directory(tmp_path, monkeypatch):
    from app import initial_design as ID
    monkeypatch.delenv("LIGHTEYE_RESEARCH_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)
    cases = ID.available_cases()
    public = {c["case_id"] for c in cases if c["available"]}
    assert public == {"case_le50_baseline", "case_le50_optimized"}
    assert all(c["prescription_ref"] == "" for c in cases if not c["available"])
    assert not ID.match_cases({"system_class": "endoscope", "parameters": {"efl_mm": 50}})
    index = RT.build_index()
    assert not index["corrupt_records"]
    private = [c for c in index["cases"] if c["case_id"] not in public]
    assert all(c["asset_status"] == "metadata_only" and
               c["verification"] == "source_only" for c in private)


def test_research_tree_must_be_explicit_and_have_all_digests(tmp_path, monkeypatch):
    from app import initial_design as ID
    file = KB / "cases/case_le50_optimized.json"
    case = json.loads(file.read_text(encoding="utf8").replace("sample-data/", "local-research/"))
    folder = tmp_path / "kb" / "cases"
    folder.mkdir(parents=True)
    (folder / file.name).write_text(json.dumps(case), encoding="utf8")
    monkeypatch.setattr(ID, "KB_CASES", folder)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LIGHTEYE_RESEARCH_ROOT", raising=False)
    for ref in [case["prescription_ref"], *case["evidence_refs"]]:
        src = ROOT / "resources" / "sample_data" / ref.split("/", 1)[1]
        dest = tmp_path / ref
        dest.parent.mkdir(exist_ok=True, parents=True)
        data = src.read_bytes()
        dest.write_bytes(data.replace(b"\r\n", b"\n") if src.suffix == ".json" else data)
    assert not ID.available_cases()[0]["available"]
    monkeypatch.setenv("LIGHTEYE_RESEARCH_ROOT", str(tmp_path / "local-research"))
    assert ID.available_cases()[0]["available"]
    for ref in [case["prescription_ref"], *case["evidence_refs"]]:
        dest = tmp_path / ref
        data = dest.read_bytes()
        dest.write_bytes(data + b" ")
        assert not ID.available_cases()[0]["available"]
        assert R.load_corpus(folder.parent)[0][0]["asset_status"] == "invalid"
        dest.write_bytes(data)
    assert ID.available_cases()[0]["available"]


@pytest.mark.parametrize("ref", ["local-research/../bad.zmx", "local-research/C:/model.zmx",
                                 "local-research//model.zmx", "local-research/docs\\test.zmx"])
def test_research_reference_stays_under_root(tmp_path, monkeypatch, ref):
    monkeypatch.setenv("LIGHTEYE_RESEARCH_ROOT", str(tmp_path))
    with pytest.raises(ValueError):
        R.resolve_asset(ref, "a" * 64)
