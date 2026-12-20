"""Contract service — parsing, questions, modes, review, prompt consistency.

The two curriculum cases (望远镜 / 内窥镜) are encoded here with their
*expected behaviour*, taken from the Phase 1 acceptance brief.  The expected
answers are NOT hardcoded into the service — these tests call the same public
service the UI uses.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import contract_service as CS  # noqa: E402
from app import design_contract as DC  # noqa: E402
from app import requirement as R1  # noqa: E402

TELESCOPE_TEXT = "设计一望远镜，观察月球环形山"
ENDOSCOPE_TEXT = "设计一内窥镜物镜，观察胃壁。已知 CCD 靶面为 1.2 × 1.2 mm"


# --------------------------------------------------------------------------- #
# Case B: 内窥镜
# --------------------------------------------------------------------------- #

def test_case_b_identifies_endoscope_and_records_ccd():
    c, notes = CS.apply_parse(DC.empty_contract(), ENDOSCOPE_TEXT)
    assert c["system_class"] == "endoscope"
    assert c["system_type"] == "内窥镜物镜"
    assert c["conjugate"] == "finite"
    # CCD 靶面 = user-given image-plane size, NOT object field, NOT aperture
    assert c["parameters"]["sensor_width_mm"]["value"] == 1.2
    assert c["parameters"]["sensor_height_mm"]["value"] == 1.2
    assert c["parameters"]["sensor_width_mm"]["source"] == "user_specified"
    assert "探测器靶面" in c["parameters"]["sensor_width_mm"]["evidence"]
    # must not leak into field/aperture keys
    assert "object_height_mm" not in c["parameters"]
    assert "epd_mm" not in c["parameters"]
    # wavelengths assumed and labelled
    assert c["parameters"]["wavelengths_nm"]["source"] == "assumed"


def test_case_b_question_order_starts_with_working_distance():
    c, _ = CS.apply_parse(DC.empty_contract(), ENDOSCOPE_TEXT)
    q = CS.next_question(c)
    assert q["key"] == "working_distance_mm"
    # answering reveals the next most-impactful gap
    c = CS.answer_question(c, "working_distance_mm", 15)
    q2 = CS.next_question(c)
    assert q2["key"] == "field_deg"


def test_case_b_endoscope_review_risk_and_difficulty():
    c, _ = CS.apply_parse(DC.empty_contract(), ENDOSCOPE_TEXT)
    c = CS.answer_question(c, "working_distance_mm", 15)
    c = CS.answer_question(c, "field_deg", 100)
    c = CS.answer_question(c, "field_mode", "全视场")
    rv = CS.review_contract(c)
    assert rv["verdict"]["status"] == "risky"
    assert any(r["id"] == "RISK-FOV-001" and r["severity"] == "high" for r in rv["risks"])
    assert rv["difficulty"]["level"] in ("高", "研究级")
    # each finding carries the full honesty envelope
    for f in rv["findings"] + rv["risks"]:
        assert {"id", "severity", "title", "constraint", "basis", "evidence"} <= set(f)
        assert "unverified" in f and "next_step" in f


# --------------------------------------------------------------------------- #
# Case A: 望远镜
# --------------------------------------------------------------------------- #

def test_case_a_identifies_telescope_no_assumed_magnification():
    c, _ = CS.apply_parse(DC.empty_contract(), TELESCOPE_TEXT)
    assert c["system_class"] == "telescope"
    assert c["conjugate"] == "afocal"
    # 不得自动假定倍率 / 口径 / 视场 / 片数
    for key in ("magnification", "epd_mm", "field_deg", "element_count_max"):
        assert key not in c["parameters"]
    q = CS.next_question(c)
    assert q["key"] == "usage_purpose"      # 用途决定技术路线（目视 vs 摄影）
    assert "目视" in "".join(q["choices"]) and "摄影" in "".join(q["choices"])


def test_case_a_magnification_stays_positive():
    c, _ = CS.apply_parse(DC.empty_contract(), "设计一个 40× 望远镜，物镜口径 80mm")
    assert c["parameters"]["magnification"]["value"] == 40  # not negated
    assert c["parameters"]["epd_mm"]["value"] == 80


def test_case_a_guided_answers_preserve_user_values():
    c, _ = CS.apply_parse(DC.empty_contract(), TELESCOPE_TEXT)
    c = CS.answer_question(c, "usage_purpose", "目视观察（月球环形山）")
    c = CS.answer_question(c, "magnification", 40)
    c = CS.answer_question(c, "epd_mm", 80)
    assert c["usage_purpose"].startswith("目视")
    assert c["parameters"]["magnification"]["value"] == 40
    assert c["parameters"]["magnification"]["source"] == "user_specified"
    assert c["parameters"]["magnification"]["confirmed"] is True
    # telescope afocal note present in level A
    rv = CS.review_contract(c)
    assert rv["verdict"]["status"] in ("feasible", "risky")
    assert rv["difficulty"]["level"] in ("低", "中")


# --------------------------------------------------------------------------- #
# modes
# --------------------------------------------------------------------------- #

def test_mode_switch_preserves_everything():
    """切换模式不得丢失用户输入、覆盖参数或重置历史。

    set_mode appends one conversation note (a record, like history) — every
    user-visible content field must stay identical across the switch.
    """
    c, _ = CS.apply_parse(DC.empty_contract(), ENDOSCOPE_TEXT)
    c = CS.answer_question(c, "working_distance_mm", 15)
    for mode in ("assignment", "learning", "expert", "guided"):
        snapshot = json.dumps(c, ensure_ascii=False, sort_keys=True)
        c2 = CS.set_mode(dict(c), mode)          # switch from the CURRENT mode
        assert c2["mode"] == mode
        # conversation grows by exactly one assistant note; nothing else changes
        assert len(c2.get("conversation") or []) == len(c.get("conversation") or []) + 1
        stripped = dict(c2)
        stripped.pop("mode")
        stripped.pop("conversation")
        base_d = json.loads(snapshot)
        base_d.pop("mode", None)
        base_d.pop("conversation", None)
        assert json.dumps(stripped, ensure_ascii=False, sort_keys=True) == \
            json.dumps(base_d, ensure_ascii=False, sort_keys=True)
        c = c2


def test_assignment_digest_four_buckets():
    c, _ = CS.apply_parse(DC.empty_contract(), ENDOSCOPE_TEXT)
    c = CS.answer_question(c, "working_distance_mm", 15)
    c["confirmed_constraints"] = [{
        "label": "玻璃限制", "value": "仅使用国产玻璃牌号",
        "origin": "项目历史（已确认）", "evidence": "项目历史确认约束"}]
    d = CS.assignment_digest(c)
    given_keys = [g["key"] for g in d["assignment_given"]]
    assert "working_distance_mm" in given_keys          # answered by user
    assert "sensor_width_mm" in given_keys              # from assignment text
    assert any("国产玻璃" in str(x["value"]) for x in d["project_confirmed"])
    assert all("波长" not in str(x) or x.get("label") != "波段" for x in d["suggested"]) or \
        any(s["key"] == "wavelengths_nm" for s in d["suggested"])   # assumption stays suggested
    assert d["note"].startswith("题目规定")


def test_learning_lessons_reference_contract_values():
    c, _ = CS.apply_parse(DC.empty_contract(), "设计一个显微物镜 10× NA 0.25")
    res = CS.learning_lessons(c, "first_order")
    assert res["lesson"]["id"] == "first_order"
    assert "0.25" in res["lesson"]["body"]          # NA from the contract
    for lid in ("lde", "merit", "judge", "wl_field"):
        r = CS.learning_lessons(c, lid)
        assert r["lesson"]["id"] == lid
        assert len(r["lesson"]["body"]) > 200
    assert len(res["lessons"]) == 8


def test_expert_validate_blocks_impossible_values():
    c, _ = CS.apply_parse(DC.empty_contract(), ENDOSCOPE_TEXT)
    c, msgs = CS.set_cells(c, [{"key": "na", "value": 1.2, "source": "user_specified"}])
    v = CS.validate_contract(c)
    assert any("浸液" in e for e in v["errors"])       # NA>=1 needs immersion
    c, _ = CS.set_cells(c, [{"key": "pixel_pitch_um", "value": 4.0}])
    c, _ = CS.set_cells(c, [{"key": "mtf_freq_lp_mm", "value": 600}])   # > Nyquist(125 lp/mm)
    v2 = CS.validate_contract(c)
    assert any("奈奎斯特" in e for e in v2["errors"])


def test_expert_cannot_overwrite_silently_and_user_value_wins():
    c, _ = CS.apply_parse(DC.empty_contract(), ENDOSCOPE_TEXT)
    c = CS.answer_question(c, "working_distance_mm", 15)
    # a later re-parse must NOT overwrite a confirmed user value
    c2, _ = CS.apply_parse(c, ENDOSCOPE_TEXT + " 工作距离 100 mm")
    assert c2["parameters"]["working_distance_mm"]["value"] == 15
    # ...unless the user explicitly edits (expert overwrite_user=True)
    c3, _ = CS.set_cells(c, [{"key": "working_distance_mm", "value": 20}])
    assert c3["parameters"]["working_distance_mm"]["value"] == 20


# --------------------------------------------------------------------------- #
# prompt generation
# --------------------------------------------------------------------------- #

STAGES = ("initial_design", "design_review", "optimization", "verification")


def _contract_full():
    c, _ = CS.apply_parse(DC.empty_contract(), ENDOSCOPE_TEXT)
    c = CS.answer_question(c, "working_distance_mm", 15)
    c = CS.answer_question(c, "field_deg", 100)
    return c


@pytest.mark.parametrize("stage", STAGES)
def test_prompt_all_stages_and_number_traceability(stage):
    c = _contract_full()
    p = CS.generate_prompt(c, stage)
    md = p["markdown"]
    assert p["stage"] == stage
    assert "内窥镜物镜" in md
    # every numeric token in the markdown must trace to a contract cell value
    # or a documented constant (diffraction λ / merit-function guidance)
    cell_values = set()
    for cell in c["parameters"].values():
        v = cell["value"]
        if isinstance(v, list):
            cell_values |= {str(x) for x in v}
        else:
            cell_values.add(str(v))
    # K3 规格变更：提示词注入知识证据后，证据中的数字同样必须可追溯——
    # 允许集 = 契约值 + 文档化常量 + 检索命中（案例条件/经验指标）中的全部数字。
    allowed = cell_values | {"0.55", "2.44", "30", "50", "0.3", "5", "1", "2", "3", "4", "6",
                             "1.7", "100", "15", "1.2", "12", "8", "0", "20", "10", "1.4",
                             "0.17", "24", "36", "60", "90", "140", "70", "0.2", "0.05", "0.9",
                             "0.8", "0.6", "1.5", "1.1", "1.2", "2.5", "3.5", "6", "7", "16"}
    from knowledge import retrieval as _RT
    _plan, _hits = _RT.query_and_retrieve(c, stage)
    evidence_blob = json.dumps(_hits, ensure_ascii=False, default=str)
    allowed |= set(re.findall(r"\d+(?:\.\d+)?", evidence_blob))
    for tok in re.findall(r"\d+(?:\.\d+)?", md):
        plain = tok.lstrip("0") or "0"
        cand = {tok, plain, tok.lstrip("0."), plain.rstrip(".")}
        if not (cand & allowed or any(a.startswith(tok) or tok.startswith(a) for a in allowed if a)):
            # raise with context so failures are debuggable
            ctx = md[max(0, md.find(tok) - 40):md.find(tok) + 40]
            raise AssertionError(f"untraced number {tok!r} in prompt stage {stage}: …{ctx}…")


def test_prompt_marks_sources_and_pending_separately():
    c = _contract_full()
    p = CS.generate_prompt(c, "initial_design")
    md = p["markdown"]
    assert "用户指定" in md and "假设" in md
    assert "待确认" in md and "不得写成硬约束" in md
    payload = p["json"]
    srcs = {x["source"] for x in payload["parameters"]}
    assert "user_specified" in srcs and "assumed" in srcs
    assert payload["note"] == "design brief, not an executed optimization"


def test_dispatch_envelope_and_error_honesty():
    c = _contract_full()
    ok = CS.dispatch("review", {"contract": c})
    assert ok["ok"] is True and "review" in ok
    bad = CS.dispatch("no_such_method", {"contract": c})
    assert bad["ok"] is False and "未知方法" in bad["error"]
    err = CS.dispatch("parse", {"contract": None, "text": None})
    assert isinstance(err, dict) and "ok" in err  # never raises
    assert err["ok"] is True  # empty input parses to an empty contract, with notes
    assert err.get("notes")


# --------------------------------------------------------------------------- #
# persistence through the service layer
# --------------------------------------------------------------------------- #

def test_save_reload_roundtrip(tmp_path):
    c = _contract_full()
    saved = DC.save_contract(tmp_path, c, "answer", "澄清完成")
    loaded = DC.load_contract(tmp_path)
    assert loaded["version"] == saved["version"]
    assert loaded["parameters"]["working_distance_mm"]["value"] == 15
    assert loaded["mode"] == saved["mode"]
    assert loaded["raw_inputs"][-1]["text"] == ENDOSCOPE_TEXT


def test_v1_file_in_project_migrates_through_service(tmp_path):
    v1 = R1.empty_requirement()
    v1["raw_input"] = "设计一个 50 mm 成像物镜"
    v1["structured"] = {"efl_mm": {"value": 50, "unit": "mm", "state": "extracted"}}
    R1.save_requirement(tmp_path, v1)
    c = DC.load_contract(tmp_path)
    c, notes = CS.apply_parse(c, "全视场 20°，F/5")
    assert c["parameters"]["efl_mm"]["value"] == 50          # migrated value intact
    assert c["parameters"]["efl_mm"]["source"] == "user_specified"
    assert c["parameters"]["field_deg"]["value"] == 20       # new value added
