# -*- coding: utf-8 -*-
"""P4-R6 测试：STOP 策略、单次自主迭代证据、拒绝与回退。"""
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

EVID = ROOT / "docs/evidence/P4_R6"
RUN = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_R6" / "run_01"


def test_stop_strategy_valid():
    s = validate_strategy({"schema": SCHEMA, "strategy_type": "stop",
                           "reason": "已无合理改进空间",
                           "stop_condition": "预算/收益权衡"})
    assert s["strategy_type"] == "stop"


def test_stop_strategy_requires_reason():
    with pytest.raises(StrategyError, match="reason"):
        validate_strategy({"schema": SCHEMA, "strategy_type": "stop",
                           "stop_condition": "x"})


@pytest.mark.skipif(not (EVID / "AUTONOMOUS_STRATEGY.json").exists(),
                    reason="P4-R6 策略证据缺失")
def test_autonomous_strategy_is_llm_choice():
    s = json.loads((EVID / "AUTONOMOUS_STRATEGY.json").read_text(encoding="utf-8"))
    assert s["schema"] == SCHEMA
    assert s["strategy_type"] == "local_optimization"
    assert s["merit_profile"] in ALLOWED_PROFILES
    assert set(s["variable_set"]) == {"S1_R", "S2_R", "S3_R", "S4_R",
                                      "S5_R", "S6_R", "S6_T"}
    assert "iter3" in s["reason"]


@pytest.mark.skipif(not (EVID / "artifacts/run_summary.json").exists(),
                    reason="P4-R6 运行证据缺失")
def test_single_iteration_and_rejection():
    s = json.loads((EVID / "artifacts/run_summary.json").read_text(encoding="utf-8"))
    assert s["optimizations_used"] == 1
    assert s["llm_requests_used"] == 1
    assert s["baseline"] == "iter3_balanced"
    assert s["decision"]["decision"] == "REJECT"
    assert s["candidate_hard_constraints"]["passed"] is True
    assert s["candidate_metrics"]["mtf50_T_worst"] < s["baseline_metrics"]["mtf50_T_worst"]
    assert s["candidate_metrics"]["distortion_pct"] > s["baseline_metrics"]["distortion_pct"]
    assert s["baseline_zmx_sha256"] != s["candidate_zmx_sha256"]


@pytest.mark.skipif(not (EVID / "artifacts/llm_request.json").exists(),
                    reason="P4-R6 LLM 证据缺失")
def test_llm_single_request_model_match():
    r = json.loads((EVID / "artifacts/llm_request.json").read_text(encoding="utf-8"))
    assert len(r["attempts"]) == 1
    a = r["attempts"][0]
    assert a["model_check"]["status"] == "MODEL_MATCH"
    assert a["usage"]["modelRequestCount"] == 1


@pytest.mark.skipif(not (EVID / "artifacts/optimizer_candidate_r6.json").exists(),
                    reason="P4-R6 优化证据缺失")
def test_optimizer_completed_and_local_counterexample():
    d = json.loads((EVID / "artifacts/optimizer_candidate_r6.json").read_text(encoding="utf-8"))
    assert d["run_status"] == "Completed"
    assert d["succeeded"] is True
    # 内部 merit 略降，但独立 MTF 退化（局部反例）
    assert d["mtf_error_final"] < d["mtf_error_initial"]
