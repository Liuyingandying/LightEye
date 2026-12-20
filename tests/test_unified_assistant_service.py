"""Unified assistant service: isolated drafts, append-only events and prompt context.

No provider or Zemax is invoked. Persistence lives exclusively in pytest tmp_path;
knowledge retrieval and the model entry point are replaced by deterministic stubs.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for path in (ROOT, ROOT / "resources" / "copilot"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from app import ai_client, contract_service as CS, design_contract as DC  # noqa: E402
from knowledge import prompt_compiler as PC, retrieval as RT  # noqa: E402

PLAIN = {"unified": True, "text": "设计一内窥镜物镜，观察胃壁"}
TECHNICAL = {"unified": True,
             "text": "有限共轭 EFL 4 mm，F/# 4，EPD 1 mm，全视场 100°，MTF 0.3 @ 50 lp/mm，像差 RMS"}
ENDOSCOPE_TEXT = "设计一内窥镜物镜，观察胃壁。已知 CCD 靶面为 1.2 × 1.2 mm"


@pytest.fixture(autouse=True)
def isolated_dependencies(monkeypatch):
    def no_model(*_args, **_kwargs):
        pytest.fail("A test attempted to use a real model")

    monkeypatch.setattr(ai_client, "parse_requirement_ai", no_model)
    monkeypatch.setattr(RT, "build_index", lambda *a, **k: {"cases": [], "experiences": []})
    monkeypatch.setattr(CS, "query_and_retrieve_public", lambda c, s: (
        {"system_class": c.get("system_class"), "constraints": {}, "queries": [], "banned": []},
        {"hits": [], "case_match_status": "no_match", "summary": "isolated retrieval"}))


def call(method, contract, context=PLAIN, **payload):
    return CS.dispatch(method, {"contract": contract, "assistant_context": context, **payload})


def endoscope():
    out = call("parse", {}, text=ENDOSCOPE_TEXT)
    assert out["ok"], out
    return out["contract"]


def persist(tmp_path, method, contract, **payload):
    """Mirror window's ok gate without importing a GUI or writing real projects."""
    out = call(method, contract, **payload)
    if out["ok"] and out.get("contract") is not None:
        out["contract"] = DC.save_contract(tmp_path, out["contract"], method,
                                           payload.get("summary", method))
    return out


def test_skip_resume_reload_and_existing_pending_key(tmp_path):
    c = endoscope()
    # A parser-created pending item must be updated, not mistaken for a
    # previously effective skip or cause the same question to be asked again.
    c["pending"].append({"key": "working_distance_mm", "question": "原问题",
                         "why": "解析缺失", "priority": 50})
    before = copy.deepcopy(c)
    skipped = persist(tmp_path, "answer", c, key="working_distance_mm", value="", **{"as": "skip"})
    assert skipped["ok"]
    assert c == before
    loaded = DC.load_contract(tmp_path)
    pending = [p for p in loaded["pending"] if p["key"] == "working_distance_mm"]
    assert len(pending) == 1 and "稍后" in pending[0]["why"]
    assert loaded["conversation"][-1]["event"] == "question_deferred"
    result = call("nextQuestion", loaded)
    assert result["question"]["key"] == "field_deg"
    assert {q["key"] for q in result["deferred"]} == {"working_distance_mm"}
    assert "working_distance_mm" not in loaded["parameters"]

    restored = persist(tmp_path, "resumeQuestions", loaded)
    assert restored["ok"]
    again = DC.load_contract(tmp_path)
    result = call("nextQuestion", again)
    assert result["question"]["key"] == "working_distance_mm"
    assert result["deferred"] == []
    events = [m.get("event") for m in again["conversation"]]
    assert "question_deferred" in events and events[-1] == "questions_resumed"
    assert again["history"][:1] == loaded["history"]


def test_all_deferred_are_missing_not_complete_and_can_resume_one(tmp_path):
    c = endoscope()
    skipped = []
    for _ in range(20):
        out = call("nextQuestion", c)
        if out["question"] is None:
            break
        key = out["question"]["key"]
        assert key not in skipped
        skipped.append(key)
        c = persist(tmp_path, "answer", c, key=key, value="", **{"as": "skip"})["contract"]
        c = DC.load_contract(tmp_path)
    else:
        pytest.fail("Deferred questions were asked repeatedly")
    out = call("nextQuestion", c)
    assert out["question"] is None
    assert out["missing_count"] == len(out["missing"]) == len(skipped) > 0
    assert {q["key"] for q in out["deferred"]} == set(skipped)
    assert CS.contract_health(c)["missing_count"] > 0
    assert not any(k in c["parameters"] for k in skipped)

    restored = persist(tmp_path, "resumeQuestions", c, keys=["field_deg"])["contract"]
    out = call("nextQuestion", DC.load_contract(tmp_path))
    assert out["question"]["key"] == "field_deg"
    assert "field_deg" not in {q["key"] for q in out["deferred"]}
    assert len(out["deferred"]) == len(skipped) - 1
    assert restored["conversation"][-1]["key"] == "field_deg"


def test_multi_turn_answers_repeated_key_clear_deferral_and_pending(tmp_path):
    c = endoscope()
    for method, payload in [
        ("answer", {"key": "working_distance_mm", "value": "", "as": "skip"}),
        ("answer", {"key": "working_distance_mm", "value": 15}),
        ("answer", {"key": "working_distance_mm", "value": 20}),
        ("answer", {"key": "field_deg", "value": 100}),
        ("answer", {"key": "field_mode", "value": "全视场"}),
        ("answer", {"key": "max_diameter_mm", "value": 5}),
    ]:
        out = persist(tmp_path, method, c, **payload)
        assert out["ok"], out
        c = DC.load_contract(tmp_path)
    assert c["parameters"]["working_distance_mm"]["value"] == 20
    assert c["parameters"]["working_distance_mm"]["confirmed"] is True
    assert not any(p["key"] == "working_distance_mm" for p in c["pending"])
    assert call("nextQuestion", c)["deferred"] == []
    assert call("nextQuestion", c)["question"]["key"] == "f_number"
    assert len([m for m in c["conversation"] if m.get("event") == "question_answered"]) == 5
    assert len(c["history"]) == 6


def test_suggestion_is_read_only_until_explicit_adoption(tmp_path):
    c = endoscope()
    before = copy.deepcopy(c)
    out = call("nextQuestion", c)
    assert c == before
    q = out["question"]
    assert q["key"] == "working_distance_mm"
    assert q["suggestion"] == {"value": 15, "unit": "mm", "reason": CS._SUGGESTED_DEFAULTS[
        ("endoscope", "working_distance_mm")][2]}
    assert q["explanation_depth"] == "plain" and q["explanation"]
    assert "working_distance_mm" not in c["parameters"]

    out = persist(tmp_path, "answer", c, key=q["key"], value=q["suggestion"]["value"],
                  **{"as": "assumed"})
    adopted = DC.load_contract(tmp_path)
    cell = adopted["parameters"][q["key"]]
    assert cell["source"] == "assumed" and cell["confirmed"] is False
    assert "假设" in cell["evidence"] and "待验证" in cell["evidence"]
    assert adopted["conversation"][-1]["source"] == "assumed"
    assert out["ok"]


@pytest.mark.parametrize("value,expected,axis", [
    ("半视场", "half", None), ("对角视场", "full", "diagonal")])
def test_assumed_field_mode_never_becomes_confirmed(value, expected, axis):
    c = call("answer", endoscope(), key="field_deg", value=100)["contract"]
    c = call("answer", c, key="field_mode", value=value, **{"as": "assumed"})["contract"]
    cell = c["parameters"]["field_mode"]
    assert cell["value"] == expected
    assert cell["source"] == "assumed" and cell["confirmed"] is False
    if axis:
        assert c["parameters"]["field_axis"]["value"] == axis
        assert c["parameters"]["field_axis"]["source"] == "assumed"
        assert c["parameters"]["field_axis"]["confirmed"] is False


def test_no_suggestion_for_ambiguous_field_or_arbitrary_quality_target():
    c = call("answer", endoscope(), key="field_deg", value=100)["contract"]
    q = call("nextQuestion", c)["question"]
    assert q["key"] == "field_mode" and "suggestion" not in q
    c = call("answer", c, key="field_mode", value="full")["contract"]
    for key, value in {"working_distance_mm": 15, "max_diameter_mm": 5,
                       "f_number": 4, "pixel_pitch_um": 4}.items():
        c = call("answer", c, key=key, value=value)["contract"]
    q = call("nextQuestion", c)["question"]
    assert q["key"] == "mtf_min" and "suggestion" not in q


def test_keyed_assignment_assumption_supplies_suggestion_without_parameter():
    c = endoscope()
    c["assumptions"].append({"key": "working_distance_mm", "value": 12, "unit": "mm",
                              "reason": "题目允许先按 12 mm 观察距离估计"})
    q = call("nextQuestion", c)["question"]
    assert q["suggestion"]["value"] == 12
    assert q["suggestion"]["reason"].startswith("题目")
    assert "working_distance_mm" not in c["parameters"]


def test_question_depth_changes_only_explanation_and_never_history_mode():
    c = endoscope()
    before = copy.deepcopy(c)
    profiles = {}
    for context in (PLAIN, TECHNICAL):
        questions = []
        for mode in DC.MODES:
            draft = copy.deepcopy(c)
            draft["mode"] = mode
            questions.append(call("nextQuestion", draft, context)["question"])
        assert all(q == questions[0] for q in questions)
        profiles[questions[0]["explanation_depth"]] = questions[0]
    assert set(profiles) == {"plain", "technical"}
    assert profiles["plain"]["explanation"] != profiles["technical"]["explanation"]
    for key in ("key", "question", "unit", "choices", "suggestion"):
        assert profiles["plain"][key] == profiles["technical"][key]
    assert c == before


@pytest.mark.parametrize("context", [None, {"unified": False, "text": TECHNICAL["text"]}])
def test_legacy_question_and_four_mode_prompt_behavior_remain(context):
    c = endoscope()
    q = call("nextQuestion", c, context)["question"]
    assert "explanation_depth" not in q and "suggestion" not in q
    outputs = {}
    for mode in DC.MODES:
        draft = copy.deepcopy(c)
        draft["mode"] = mode
        outputs[mode] = call("prompt", draft, context)["prompt"]["markdown"]
    assert "一次一步的确认事项" in outputs["guided"]
    assert "课程题目" in outputs["assignment"]
    assert "Zemax 操作" in outputs["learning"]
    assert "操作数" in outputs["expert"]
    assert len(set(outputs.values())) == 4


@pytest.mark.parametrize("context", [PLAIN, TECHNICAL, {"unified": True, "text": ""}])
def test_unified_prompt_ignores_mode_and_uses_current_text_only(context):
    c = endoscope()
    # Neither technical parse history nor mode is a hidden input to depth.
    c["raw_inputs"].append({"text": TECHNICAL["text"], "origin": "user", "time": "old"})
    before = copy.deepcopy(c)
    outputs = []
    for mode in DC.MODES:
        draft = copy.deepcopy(c)
        draft["mode"] = mode
        res = call("prompt", draft, context, stage="optimization")
        assert res["ok"], res
        prompt = res["prompt"]
        assert prompt["record"]["mode"] == mode  # audit data remains faithful
        assert prompt["record"]["assistant_context"] == PC.assistant_profile(context)
        outputs.append(prompt["markdown"])
        assert prompt["json"]["parameters"]
    assert len(set(outputs)) == 1
    assert "统一助手" in outputs[0] and "课程题目" not in outputs[0]
    assert c == before


def test_prompt_and_question_share_deterministic_depth():
    c = endoscope()
    outputs = []
    for context in (PLAIN, TECHNICAL):
        q = call("nextQuestion", c, context)["question"]
        prompt = call("prompt", c, context)["prompt"]
        again = call("prompt", c, context)["prompt"]
        assert prompt["markdown"] == again["markdown"]
        assert q["explanation_depth"] == prompt["record"]["assistant_context"]["explanation_depth"]
        outputs.append(prompt)
    assert outputs[0]["markdown"] != outputs[1]["markdown"]
    assert outputs[0]["json"]["parameters"] == outputs[1]["json"]["parameters"]


def test_manual_draft_validation_blocks_disk_write_and_does_not_mutate_input(tmp_path):
    c = persist(tmp_path, "save", endoscope())["contract"]
    disk_before = (tmp_path / "requirement.json").read_bytes()
    original = copy.deepcopy(c)
    invalid = persist(tmp_path, "setCells", c, cells=[
        {"key": "na", "value": 1.2},
        {"key": "efl_mm", "value": "not a number"},
    ])
    assert invalid["ok"] is False
    assert "浸液" in invalid["error"] and "有限数值" in invalid["error"]
    assert invalid["validation"]["errors"]
    assert "contract" not in invalid
    assert c == original
    assert (tmp_path / "requirement.json").read_bytes() == disk_before

    # Validate after applying the whole batch, not after the first intermediate
    # cell: NA 1.2 is valid when water immersion arrives in the same draft.
    valid = persist(tmp_path, "setCells", c, cells=[
        {"key": "na", "value": 1.2}, {"key": "immersion", "value": "water"}])
    assert valid["ok"], valid
    loaded = DC.load_contract(tmp_path)
    assert loaded["parameters"]["na"]["value"] == 1.2
    assert loaded["version"] == c["version"] + 1


@pytest.mark.parametrize("value", [float("nan"), float("inf"), True, "bad"])
def test_unified_manual_numeric_types_are_validated(value):
    out = call("setCells", {}, cells=[{"key": "efl_mm", "value": value}])
    assert out["ok"] is False and "有限数值" in out["error"]


def test_manual_edit_preserves_existing_sources_and_other_cells_and_modes():
    c = endoscope()
    c["parameters"]["epd_mm"] = DC.new_cell(1, "mm", "measured", "实测口径", True)
    before = copy.deepcopy(c)
    for mode in DC.MODES:
        draft = copy.deepcopy(c)
        draft["mode"] = mode
        out = call("setCells", draft, cells=[{"key": "epd_mm", "value": 1.2}])
        assert out["ok"], out
        cell = out["contract"]["parameters"]["epd_mm"]
        assert (cell["source"], cell["evidence"], cell["confirmed"]) == ("measured", "实测口径", True)
        for key, value in before["parameters"].items():
            if key != "epd_mm":
                assert out["contract"]["parameters"][key] == value
        assert out["contract"]["mode"] == mode
    assert c == before
    # Existing callers intentionally create incomplete/invalid drafts and then
    # call validate separately. That old contract must remain supported.
    legacy = CS.dispatch("setCells", {"contract": c, "cells": [{"key": "na", "value": 1.2}]})
    assert legacy["ok"] is True
    assert CS.validate_contract(legacy["contract"])["errors"]


def test_manual_only_provenance_and_canonical_parameter_save(tmp_path):
    out = persist(tmp_path, "setCells", {}, cells=[
        {"key": "efl_mm", "value": 50, "source": "user_specified", "confirmed": True},
        {"key": "f_number", "value": 5},
    ])
    assert out["ok"], out
    c = out["contract"]
    assert c["provenance"]["parse_source"] == "manual"
    assert DC.v2_to_structured(c)["efl_mm"]["value"] == 50
    # A foreign/stale compatibility view cannot override canonical parameters.
    c["structured"] = {"efl_mm": {"value": 999, "unit": "mm"}}
    normalized = DC.normalize(c)
    assert normalized["parameters"]["efl_mm"]["value"] == 50
    assert "structured" not in normalized
    edited = persist(tmp_path, "setCells", c, cells=[{"key": "efl_mm", "value": 60}])
    assert edited["ok"], edited
    on_disk = json.loads((tmp_path / "requirement.json").read_text(encoding="utf-8"))
    assert "structured" not in edited["contract"] and "structured" not in on_disk
    for view in (edited["contract"], DC.load_contract(tmp_path), on_disk):
        assert view["parameters"]["efl_mm"]["value"] == 60
        assert DC.v2_to_structured(view)["efl_mm"]["value"] == 60


def test_save_normalizes_without_clearing_history_and_invalid_save_is_rejected(tmp_path):
    c = endoscope()
    c["history"] = [{"action": "older", "summary": "keep history", "time": "old"}]
    c["conversation"].append({"event": "custom", "key": "x", "text": "keep", "extra": {"x": 1}})
    original = copy.deepcopy(c)
    result = call("save", c)
    assert result["ok"] and result["contract"] == DC.normalize(c)
    assert c == original
    saved = persist(tmp_path, "save", c)["contract"]
    assert saved["history"][:1] == original["history"]
    assert saved["conversation"] == original["conversation"]
    disk_before = (tmp_path / "requirement.json").read_bytes()
    saved["parameters"]["f_number"] = DC.new_cell(-3)
    rejected = persist(tmp_path, "save", saved)
    assert rejected["ok"] is False and "F 数" in rejected["error"]
    assert (tmp_path / "requirement.json").read_bytes() == disk_before


def test_rules_reparse_keeps_raw_history_conversation_and_confirmed_values(tmp_path):
    c = persist(tmp_path, "save", endoscope())["contract"]
    c = persist(tmp_path, "answer", c, key="working_distance_mm", value=15)["contract"]
    c = persist(tmp_path, "answer", c, key="field_deg", value="", **{"as": "skip"})["contract"]
    c["raw_inputs"] = [{"text": f"较早原文 {i}", "time": "old", "origin": "rules"}
                       for i in range(35)] + c["raw_inputs"]
    original = copy.deepcopy(c)
    text = ENDOSCOPE_TEXT + " 工作距离 100 mm"
    out = call("parse", c, text=text)
    assert out["ok"], out
    parsed = out["contract"]
    assert parsed["parameters"]["working_distance_mm"]["value"] == 15
    assert parsed["raw_inputs"][:-1] == original["raw_inputs"]
    assert parsed["raw_inputs"][-1]["text"] == text
    assert parsed["history"] == original["history"]
    assert parsed["conversation"][:len(original["conversation"])] == original["conversation"]
    assert call("nextQuestion", parsed)["question"]["key"] == "max_diameter_mm"
    assert c == original


def test_fake_model_apply_ai_maps_missing_fields_and_preserves_audit(monkeypatch, tmp_path):
    model_output = {
        "system_type": "内窥镜物镜", "conjugate": "finite", "working_distance_mm": 99,
        "epd_mm": 1, "efl_mm": 4, "f_number": 4, "image_height_mm": 0.6,
        "cover_glass_mm": 0.17, "tube_lens_focal_mm": 200,
        "exit_pupil_mm": 3, "primary_wavelength_um": 0.55,
        "relative_illumination_min_pct": 50, "immersion": "water", "band": "visible",
        "field_axis": "diagonal", "wavelengths_nm": [486.1, 587.6, 656.3],
    }
    calls = []

    def fake_model(provider, model, endpoint, key, text):
        calls.append((provider, model, text))
        return {**model_output, "_model": model, "_raw_text": text}

    monkeypatch.setattr(ai_client, "parse_requirement_ai", fake_model)
    c = persist(tmp_path, "save", endoscope())["contract"]
    c = persist(tmp_path, "answer", c, key="working_distance_mm", value=15)["contract"]
    original = copy.deepcopy(c)
    ai = ai_client.parse_requirement_ai("stub", "fake-model", "unused", "unused", "补充需求")
    out = persist(tmp_path, "applyAi", c, ai=ai)
    assert out["ok"], out
    loaded = DC.load_contract(tmp_path)
    for key in ("epd_mm", "image_height_mm", "cover_glass_mm", "tube_lens_focal_mm",
                "exit_pupil_mm", "primary_wavelength_um", "relative_illumination_min_pct",
                "immersion", "band", "field_axis"):
        assert loaded["parameters"][key]["value"] == model_output[key]
    assert loaded["parameters"]["working_distance_mm"]["value"] == 15
    assert loaded["raw_inputs"][:-1] == original["raw_inputs"]
    assert loaded["raw_inputs"][-1]["text"] == "补充需求"
    assert loaded["conversation"] == original["conversation"]
    assert loaded["history"][:-1] == original["history"]
    assert loaded["provenance"]["parse_model"] == "fake-model"
    assert calls == [("stub", "fake-model", "补充需求")]
