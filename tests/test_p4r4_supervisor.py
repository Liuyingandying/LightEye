# -*- coding: utf-8 -*-
"""P4-R4 测试：策略 schema、Supervisor 决策、真实运行证据。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.optimization_strategy import (  # noqa: E402
    ALLOWED_VARS, SCHEMA, StrategyError, offline_strategy, validate_strategy,
)
from app.optimization_supervisor import OptimizationSupervisor  # noqa: E402

def _external(*parts: str) -> Path:
    """Locate ODA_Workspace whether the checkout is repo root or a worktree."""
    for base in (ROOT, *ROOT.parents):
        candidate = base.joinpath(*parts)
        if candidate.exists():
            return candidate
    return ROOT.parent.parent.joinpath(*parts)


RUN = _external("ODA_Workspace", "Experiments", "Phase4_R4", "run_01")


def test_strategy_valid_and_offline():
    s = offline_strategy()
    assert s["schema"] == SCHEMA
    assert s["variable_set"] == list(ALLOWED_VARS)
    assert validate_strategy(s) == s


def test_strategy_rejects_bad_variable():
    s = offline_strategy()
    s["variable_set"] = ["S1_R", "EVIL"]
    with pytest.raises(StrategyError, match="白名单"):
        validate_strategy(s)


def test_strategy_rejects_forbidden_key():
    s = offline_strategy()
    s["command"] = "rm -rf"
    with pytest.raises(StrategyError, match="禁止字段"):
        validate_strategy(s)


def test_strategy_rejects_bad_objective():
    s = offline_strategy()
    s["objective"] = "maximize_everything"
    with pytest.raises(StrategyError, match="objective"):
        validate_strategy(s)


def _unified(rms, mtf, dist=0.136, hard=True, mtf_status="VERIFIED"):
    return {"unified": {
        "metrics": {
            "rms_worst_um": {"value": rms, "status": "VERIFIED"},
            "mtf50_T_worst": {"value": mtf, "status": mtf_status},
            "distortion_pct": {"value": dist, "status": "VERIFIED"},
        },
        "hard_constraints": {"passed": hard},
        "comparison_to_baseline": {},
        "overall_status": "PASS" if hard else "INVALID",
    }}


def test_decide_recovery_accept():
    d = OptimizationSupervisor.decide(
        _unified(15.5, 0.0725), {"rms_worst_um": 62.0},
        {"rms_worst_um": 15.5}, recovery_only=True)
    assert d["decision"] == "ACCEPT"
    assert "74" in d["reason"] or "%" in d["reason"]


def test_decide_reject_beyond_seed():
    d = OptimizationSupervisor.decide(
        _unified(15.6, 0.0725), {"rms_worst_um": 15.5},
        {"rms_worst_um": 15.5}, recovery_only=False)
    assert d["decision"] == "REJECT"


def test_decide_rollback_hard_fail():
    d = OptimizationSupervisor.decide(
        _unified(15.5, 0.0725, hard=False), {"rms_worst_um": 20.0},
        {"rms_worst_um": 15.5}, recovery_only=True)
    assert d["decision"] == "ROLLBACK"


@pytest.mark.skipif(not (RUN / "run_summary.json").exists(),
                    reason="P4-R4 run_01 证据缺失")
def test_real_run_evidence():
    s = json.loads((RUN / "run_summary.json").read_text(encoding="utf-8"))
    assert s["optimizations_used"] == 3
    assert s["steps"]["recovery"]["decision"]["decision"] == "ACCEPT"
    assert s["steps"]["beyond_seed"]["decision"]["decision"] == "REJECT"
    assert s["steps"]["llm"]["decision"]["decision"] == "REJECT"
    strategy = s["steps"]["llm"]["strategy"]
    assert strategy["variable_set"]   # R4 历史策略为 v1；R5 已升级 schema v2
    req = json.loads((RUN / "reports/llm_strategy_request.json").read_text(encoding="utf-8"))
    assert len(req["attempts"]) <= 2
    assert req["attempts"][0]["model_check"]["status"] == "MODEL_MATCH"
    for tag in ("perturbed", "recovered", "seed_to_b", "candidate_ai"):
        assert (RUN / "candidates" / f"{tag}.zmx").exists()
