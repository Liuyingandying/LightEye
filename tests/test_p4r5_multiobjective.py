# -*- coding: utf-8 -*-
"""P4-R5 测试：多目标策略/决策/相关性/最终候选证据。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.optimization_strategy import (  # noqa: E402
    ALLOWED_PROFILES, SCHEMA, StrategyError, validate_strategy,
)
from app.optimization_supervisor import OptimizationSupervisor  # noqa: E402

EVID = ROOT / "docs/evidence/P4_R5"
RUN = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_R5" / "run_02"


def _strategy(**over):
    base = {"schema": SCHEMA, "strategy_type": "local_optimization",
            "objective": "balance_rms_mtf", "merit_profile": "balance",
            "variable_set": ["S1_R", "S6_T"],
            "reason": "依据 Phase C 相关性", "expected_tradeoff": "RMS vs MTF",
            "stop_condition": "预算耗尽或无改善"}
    base.update(over)
    return base


def test_strategy_v2_valid():
    s = validate_strategy(_strategy())
    assert s["merit_profile"] == "balance"


def test_strategy_rejects_bad_profile():
    with pytest.raises(StrategyError, match="merit_profile"):
        validate_strategy(_strategy(merit_profile="magic"))


def test_strategy_requires_profile():
    s = _strategy()
    del s["merit_profile"]
    with pytest.raises(StrategyError, match="缺少字段"):
        validate_strategy(s)


def _u(rms, mtf, dist, hard=True, mtf_status="VERIFIED"):
    return {"unified": {
        "metrics": {"rms_worst_um": {"value": rms, "status": "VERIFIED"},
                    "mtf50_T_worst": {"value": mtf, "status": mtf_status},
                    "distortion_pct": {"value": dist, "status": "VERIFIED"}},
        "hard_constraints": {"passed": hard},
        "comparison_to_baseline": {},
        "overall_status": "PASS" if hard else "INVALID"}}


def test_tradeoff_accept():
    d = OptimizationSupervisor.decide(
        _u(15.3555, 0.0977, 0.014), {"rms_worst_um": 15.5255, "mtf50_T_worst": 0.0725,
                                    "distortion_pct": 0.1364},
        {"rms_worst_um": 15.5255, "mtf50_T_worst": 0.0725, "distortion_pct": 0.1364},
        recovery_only=False)
    assert d["decision"] == "ACCEPT"


def test_tradeoff_reject_excess_rms():
    d = OptimizationSupervisor.decide(
        _u(19.77, 0.135, 0.020), {"rms_worst_um": 15.5255, "mtf50_T_worst": 0.0725,
                                  "distortion_pct": 0.1364},
        {"rms_worst_um": 15.5255, "mtf50_T_worst": 0.0725, "distortion_pct": 0.1364},
        recovery_only=False)
    assert d["decision"] == "REJECT"


@pytest.mark.skipif(not (EVID / "MERIT_CORRELATION_REPORT.md").exists(),
                    reason="P4-R5 证据缺失")
def test_merit_correlation_evidence():
    text = (EVID / "MERIT_CORRELATION_REPORT.md").read_text(encoding="utf-8")
    assert "−0.929" in text and "+0.943" in text
    assert "LEVEL 1" in text


@pytest.mark.skipif(not (EVID / "artifacts/run_summary.json").exists(),
                    reason="P4-R5 运行证据缺失")
def test_final_candidate_dominates_seed():
    s = json.loads((EVID / "artifacts/run_summary.json").read_text(encoding="utf-8"))
    assert s["optimizations_used"] == 6
    c = s["candidates"]["iter3_balanced"]
    assert c["decision"]["decision"] == "ACCEPT"
    assert c["hard_constraints"]["passed"] is True
    m = c["metrics"]
    assert m["rms_worst_um"] < 15.5255
    assert m["mtf50_T_worst"] > 0.07253
    assert m["distortion_pct"] < 0.1364
    assert c["mtf_status"] == "VERIFIED"
    assert s["candidates"]["iter2_balance"]["decision"]["decision"] == "ROLLBACK"
    assert s["candidates"]["ai_balance"]["decision"]["decision"] == "REJECT"


@pytest.mark.skipif(not (EVID / "artifacts/llm_request.json").exists(),
                    reason="P4-R5 LLM 证据缺失")
def test_llm_strategy_evidence():
    req = json.loads((EVID / "artifacts/llm_request.json").read_text(encoding="utf-8"))
    assert len(req["attempts"]) <= 2
    a = req["attempts"][0]
    assert a["model_check"]["status"] == "MODEL_MATCH"
    st = json.loads((EVID / "artifacts/llm_strategy.json").read_text(encoding="utf-8"))
    assert st["merit_profile"] in ALLOWED_PROFILES
    assert st["schema"] == SCHEMA
