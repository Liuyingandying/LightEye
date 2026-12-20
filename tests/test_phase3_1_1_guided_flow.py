# -*- coding: utf-8 -*-
"""Phase 3.1.1: guided-question queue and parameter provenance.

The full flow is reproduced without a model or Zemax: parse a microscope
brief, answer magnification, walk the remaining queue, accept the engineering
assumption, then save and reload.  Pending confirmations must always be a
projection of the live question queue, never a stale parser list.
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for path in (ROOT, ROOT / "resources" / "copilot"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from app import ai_client, contract_service as CS, design_contract as DC  # noqa: E402

CONTEXT = {"unified": True, "text": "设计一个干式显微物镜"}
EXPLICIT_COVER = "设计一个 100× 干式显微物镜，NA 0.9，工作距离 1 mm，盖玻片 0.17 mm"
NEEDS_MAG = "设计一个干式显微物镜，NA 0.9，工作距离 1 mm，盖玻片 0.17 mm"


@pytest.fixture(autouse=True)
def no_real_model(monkeypatch):
    monkeypatch.setattr(ai_client, "parse_requirement_ai",
                        lambda *_a, **_k: pytest.fail("A test attempted to use a real model"))


def call(method, contract, **payload):
    return CS.dispatch(method, {"contract": contract, "assistant_context": CONTEXT, **payload})


def parse(text):
    out = call("parse", {}, text=text)
    assert out["ok"], out
    return out["contract"]


def persist(tmp_path, method, contract, **payload):
    out = call(method, contract, **payload)
    if out["ok"] and out.get("contract") is not None:
        out["contract"] = DC.save_contract(tmp_path, out["contract"], method,
                                           payload.get("summary", method))
    return out


def queue_keys(contract):
    return [q["key"] for q in CS._unanswered_questions(DC.normalize(contract))]


def assert_pending_matches_queue(contract):
    out = call("nextQuestion", contract)
    assert out["ok"], out
    actionable = queue_keys(contract)
    pending = [p["key"] for p in out["pending"]]
    deferred = {p["key"] for p in out["deferred"]}
    assert set(pending) == set(actionable), (
        f"pending {pending} disagrees with actionable queue {actionable}")
    assert deferred <= set(pending)
    non_deferred = set(pending) - deferred
    if non_deferred:
        assert out["question"] is not None, "Non-zero pending must expose a next action"
        assert out["question"]["key"] in non_deferred
    else:
        assert out["question"] is None
    return out


def test_cover_glass_from_user_text_is_user_specified_not_assumed():
    c = parse(EXPLICIT_COVER)
    cover = c["parameters"]["cover_glass_mm"]
    assert cover["value"] == pytest.approx(0.17)
    assert cover["source"] == "user_specified"
    assert cover["confirmed"] is True
    assert cover["evidence"] == "原文提取"
    assert not any("盖玻片" in str(a.get("value")) for a in c.get("assumptions") or [])

    # A bare "dry" objective keeps the 0.17 mm default as an explicit assumption.
    default = parse("设计一个干式显微物镜")
    cover = default["parameters"]["cover_glass_mm"]
    assert cover["source"] == "assumed"
    assert any("盖玻片" in str(a.get("value")) for a in default.get("assumptions") or [])

    # Both word orders and an explicit thickness word are user data.
    for text in ("设计一个显微物镜，盖玻片厚度 0.18 mm",
                 "设计一个显微物镜，0.17 mm 盖玻片"):
        parsed = parse(text)
        assert parsed["parameters"]["cover_glass_mm"]["source"] == "user_specified", text


def test_user_magnification_in_text_is_not_rewritten_as_an_assumption():
    c = parse(EXPLICIT_COVER)
    mag = c["parameters"]["magnification"]
    assert mag["value"] == pytest.approx(-100.0)
    assert mag["source"] == "user_specified"
    # The sign convention may be an assumption; the magnitude and provenance may not.
    assert any("负号" in str(a.get("value")) for a in c.get("assumptions") or [])


def test_pending_is_the_live_queue_and_never_a_stale_parser_list():
    c = parse(EXPLICIT_COVER)
    # The microscope catalog never asks for field_deg; the parser's old
    # "视场范围" entry must not survive as a phantom pending item.
    assert "field_deg" not in {p["key"] for p in c["pending"]}
    out = assert_pending_matches_queue(c)
    assert [p["key"] for p in out["pending"]] == ["tube_lens_focal_mm", "mtf_min"]

    c = parse(NEEDS_MAG)
    out = assert_pending_matches_queue(c)
    assert out["question"]["key"] == "magnification"
    c = call("answer", c, key="magnification", value=100)["contract"]
    out = assert_pending_matches_queue(c)
    assert out["question"]["key"] == "tube_lens_focal_mm"
    assert "magnification" not in {p["key"] for p in out["pending"]}


def test_full_flow_answer_magnification_finish_adopt_assumption_and_reload(tmp_path):
    c = parse(NEEDS_MAG)
    assert_pending_matches_queue(c)

    # 1) Answer the magnification question and persist.
    answered = persist(tmp_path, "answer", c, key="magnification", value=100)
    assert answered["ok"]
    c = DC.load_contract(tmp_path)
    out = call("nextQuestion", c)
    assert out["question"]["key"] == "tube_lens_focal_mm"
    assert out["question"]["suggestion"]["value"] == 200
    assert "magnification" not in {p["key"] for p in out["pending"]}

    # 2) Adopt the suggested tube-lens value as an assumption.
    c = persist(tmp_path, "answer", c, key="tube_lens_focal_mm", value=200,
                **{"as": "assumed"})["contract"]
    c = DC.load_contract(tmp_path)
    tube = c["parameters"]["tube_lens_focal_mm"]
    assert tube["source"] == "assumed" and tube["confirmed"] is False
    out = call("nextQuestion", c)
    assert out["question"]["key"] == "mtf_min"

    # 3) Answer the quality target: the queue is now genuinely finished.
    c = persist(tmp_path, "answer", c, key="mtf_min", value=0.3)["contract"]
    c = DC.load_contract(tmp_path)
    out = call("nextQuestion", c)
    assert out["question"] is None
    assert out["pending"] == [] and out["pending_count"] == 0
    assert out["deferred"] == []

    # 4) The completion summary's "adopt engineering assumption" action keeps
    #    the origin as assumed but records the user's acceptance.
    c = persist(tmp_path, "setCells", c,
                cells=[{"key": "tube_lens_focal_mm", "value": 200, "unit": "mm",
                        "source": "assumed", "confirmed": True,
                        "evidence": "工程假设；用户确认采用"}])["contract"]
    c = DC.load_contract(tmp_path)
    tube = c["parameters"]["tube_lens_focal_mm"]
    assert tube["source"] == "assumed" and tube["confirmed"] is True
    assert call("nextQuestion", c)["pending"] == []

    # 5) Generate the Design Contract through the same validated save path.
    saved = persist(tmp_path, "save", c)
    assert saved["ok"]
    reopened = DC.load_contract(tmp_path)
    assert reopened["version"] > c["version"]
    assert reopened["parameters"]["magnification"]["value"] == pytest.approx(100)
    assert reopened["parameters"]["magnification"]["source"] == "user_specified"
    assert reopened["parameters"]["cover_glass_mm"]["source"] == "user_specified"
    assert reopened["parameters"]["tube_lens_focal_mm"]["source"] == "assumed"
    out = call("nextQuestion", reopened)
    assert out["question"] is None and out["pending"] == []


def test_unconfirmed_assumption_is_not_asked_as_a_required_question():
    # All catalog items are answered; the cover-glass value is an assumption
    # that still needs verification but must not re-enter the question queue.
    c = parse("设计一个干式显微物镜，NA 0.9，工作距离 1 mm，放大率 100×")
    assert c["parameters"]["cover_glass_mm"]["source"] == "assumed"
    for key, value in (("magnification", 100), ("tube_lens_focal_mm", 200), ("mtf_min", 0.3)):
        c = call("answer", c, key=key, value=value, **({"as": "assumed"} if key == "tube_lens_focal_mm" else {}))["contract"]
    out = call("nextQuestion", c)
    assert out["question"] is None
    assert out["pending"] == []
    assert c["parameters"]["cover_glass_mm"]["confirmed"] is False
    assert any("盖玻片" in str(a.get("value")) for a in c["assumptions"])


def test_stale_pending_in_a_legacy_contract_is_pruned_by_read_and_saved_mutation(tmp_path):
    c = parse(EXPLICIT_COVER)
    for key, value in (("tube_lens_focal_mm", 200), ("mtf_min", 0.3)):
        c = call("answer", c, key=key, value=value)["contract"]
    # Simulate a legacy requirement.json whose pending list was append-only.
    c["pending"].append({"key": "field_deg", "question": "视场范围", "why": "解析缺失", "priority": 50})
    out = call("nextQuestion", c)
    assert out["question"] is None
    assert out["pending"] == [], "Read-only projection must not expose phantom pending items"
    assert c["pending"], "A read-only call must not mutate the legacy input"

    saved = persist(tmp_path, "save", c)
    assert saved["ok"]
    assert DC.load_contract(tmp_path)["pending"] == []


def test_mixed_user_and_engineering_sources_survive_reload(tmp_path):
    c = parse(EXPLICIT_COVER)
    c = persist(tmp_path, "answer", c, key="tube_lens_focal_mm", value=200,
                **{"as": "assumed"})["contract"]
    c = persist(tmp_path, "answer", c, key="mtf_min", value=0.3)["contract"]
    loaded = DC.load_contract(tmp_path)
    assert loaded["parameters"]["magnification"]["source"] == "user_specified"
    assert loaded["parameters"]["na"]["source"] == "user_specified"
    assert loaded["parameters"]["working_distance_mm"]["source"] == "user_specified"
    assert loaded["parameters"]["cover_glass_mm"]["source"] == "user_specified"
    assert loaded["parameters"]["tube_lens_focal_mm"]["source"] == "assumed"
    assert loaded["parameters"]["tube_lens_focal_mm"]["confirmed"] is False
    # The text assumption for the unstated wavelength remains, but no
    # cover-glass assumption is invented for explicitly stated 0.17 mm.
    assert any("波长" in str(a.get("value")) for a in loaded["assumptions"])
    assert not any("盖玻片" in str(a.get("value")) for a in loaded["assumptions"])
    assert call("nextQuestion", loaded)["question"] is None
    assert call("nextQuestion", loaded)["pending"] == []


def test_reparse_keeps_user_cover_glass_and_never_downgrades_it(tmp_path):
    c = parse(NEEDS_MAG)
    c = persist(tmp_path, "answer", c, key="magnification", value=100)["contract"]
    reparsed = call("parse", DC.load_contract(tmp_path), text=EXPLICIT_COVER)["contract"]
    cover = reparsed["parameters"]["cover_glass_mm"]
    assert cover["source"] == "user_specified" and cover["confirmed"] is True
    mag = reparsed["parameters"]["magnification"]
    assert mag["source"] == "user_specified"
    assert call("nextQuestion", reparsed)["question"]["key"] == "tube_lens_focal_mm"
