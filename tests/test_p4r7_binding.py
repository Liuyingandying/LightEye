# -*- coding: utf-8 -*-
"""P4-R7 测试：策略绑定、未知/不一致拒绝、局部相关性证据。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.merit_binding import MeritBindingError, validate_binding  # noqa: E402
from app.optimization_strategy import (  # noqa: E402
    SCHEMA, StrategyError, resolve_merit_profile, validate_strategy,
)

EVID = ROOT / "docs/evidence/P4_R7"


def _strategy(objective, profile):
    return {"schema": SCHEMA, "strategy_type": "local_optimization",
            "objective": objective, "merit_profile": profile,
            "variable_set": ["S1_R"], "reason": "x",
            "expected_tradeoff": "y", "stop_condition": "z"}


def test_mapping_table():
    assert resolve_merit_profile("rms_worst_field") == "rms_priority"
    assert resolve_merit_profile("mtf_worst_field") == "mtf_worst"
    assert resolve_merit_profile("balance_rms_mtf") == "balance"


def test_unknown_objective_rejected():
    with pytest.raises(StrategyError, match="未知优化目标"):
        resolve_merit_profile("maximize_everything")


def test_mismatch_rejected_no_silent_fallback():
    with pytest.raises(StrategyError, match="不一致"):
        validate_strategy(_strategy("mtf_worst_field", "balance"))


@pytest.mark.skipif(not (EVID / "merit_profiles/iter3_balance.json").exists(),
                    reason="P4-R7 证据缺失")
def test_binding_accepts_valid_profiles():
    cases = {"rms_priority": _strategy("rms_worst_field", "rms_priority"),
             "balance": _strategy("balance_rms_mtf", "balance"),
             "mtf_worst": _strategy("mtf_worst_field", "mtf_worst")}
    for profile, st in cases.items():
        spec = json.loads((EVID / "merit_profiles" / f"iter3_{profile}.json")
                          .read_text(encoding="utf-8"))
        m = validate_binding(st, spec)
        assert m["execution_verified"] is True
        assert m["resolved_merit_profile"] == profile
        assert len(m["merit_function_sha256"]) == 64


@pytest.mark.skipif(not (EVID / "merit_profiles/iter3_balance.json").exists(),
                    reason="P4-R7 证据缺失")
def test_binding_rejects_r6_mismatch():
    spec = json.loads((EVID / "merit_profiles/iter3_balance.json")
                      .read_text(encoding="utf-8"))
    with pytest.raises(MeritBindingError, match="不一致"):
        validate_binding(_strategy("mtf_worst_field", "balance"), spec)


@pytest.mark.skipif(not (EVID / "merit_profiles/iter3_rms_priority.json").exists(),
                    reason="P4-R7 证据缺失")
def test_binding_rejects_tampered_operands():
    spec = json.loads((EVID / "merit_profiles/iter3_rms_priority.json")
                      .read_text(encoding="utf-8"))
    spec["operands"][-1]["weight"] = 12345.0
    with pytest.raises(MeritBindingError, match="哈希"):
        validate_binding(_strategy("rms_worst_field", "rms_priority"), spec)


@pytest.mark.skipif(not (EVID / "local_analysis.json").exists(),
                    reason="P4-R7 分析证据缺失")
def test_local_calibration_evidence():
    d = json.loads((EVID / "local_analysis.json").read_text(encoding="utf-8"))
    assert d["candidates_total"] == 9
    assert d["valid_candidates"] == 7
    assert set(d["invalid_candidates"]) == {"S1_R_minus", "S5_R_minus"}
    assert d["correlations"]["rms"]["spearman"] >= 0.8
    assert d["correlations"]["mtf"]["spearman"] < 0.8
    assert d["correlations"]["distortion"]["spearman"] < 0.8
    assert all(x["mtf_same_sign"] and x["rms_same_sign"]
               for x in d["engine_direction"])
