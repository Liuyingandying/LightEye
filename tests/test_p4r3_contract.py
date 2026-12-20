# -*- coding: utf-8 -*-
"""P4-R3 测试：统一评价契约状态机 + 现有证据回归。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.evaluation_contract import SCHEMA, build_unified  # noqa: E402

EVID = ROOT / "docs/evidence/P4_R3"


def _zemax(**over):
    base = {"efl_mm": 50.0, "working_fno": 4.98, "rms_worst_um": 15.5,
            "mtf50_T_worst": 0.069, "mtf50_T_worst_mono": 0.0725,
            "distortion_pct": 0.136, "n_surfaces": 8, "n_elements": 3,
            "glasses": ["F2", "SK16"]}
    base.update(over)
    return base


def _optiland(**over):
    base = {"paraxial_metrics": {"efl_mm": 50.0, "working_fno": 5.0},
            "spot_metrics": {"per_field": [{"rms_um_poly": 15.9}]},
            "mtf_metrics": {"fft_mtf": {"worst_T": 0.070}},
            "wavefront_metrics": {"opd_rms_waves": 0.92},
            "psf_metrics": {"strehl_ratio": 0.075},
            "distortion_metrics": {"max_pct": 0.136}}
    base.update(over)
    return base


def _corr(passed=True):
    return {"summary": {"passed": passed, "mae_mean": 0.002,
                        "max_abs": 0.02, "mtf50_rel_pct_max": 1.4}}


def _contract(**over):
    c = {"version": 1, "parameters": {
        "efl_mm": {"value": 50.0, "unit": "mm", "source": "user_specified"},
        "f_number": {"value": 5.0, "unit": "", "source": "user_specified"},
    }, "acceptance": {"criteria": []}, "hard_constraints": []}
    c.update(over)
    return c


def test_verified_metrics_and_pass():
    d = build_unified("a" * 64, _zemax(), _optiland(), contract=_contract(),
                      mtf_correlation=_corr(),
                      hard_constraints={"edge_min_mm": 0.5})
    assert d["schema"] == SCHEMA
    assert d["metrics"]["rms_worst_um"]["status"] == "VERIFIED"
    assert d["metrics"]["mtf50_T_worst"]["status"] == "VERIFIED"
    assert d["metrics"]["distortion_pct"]["status"] == "VERIFIED"
    assert d["hard_constraints"]["passed"] is True
    assert d["overall_status"] == "PASS"
    assert len(d["result_sha256"]) == 64


def test_mtf_without_correlation_is_incomparable():
    d = build_unified("a" * 64, _zemax(), _optiland(), contract=_contract(),
                      mtf_correlation=None,
                      hard_constraints={"edge_min_mm": 0.5})
    assert d["metrics"]["mtf50_T_worst"]["status"] == "INCOMPARABLE"
    assert d["mtf_status"] == "INCOMPARABLE"
    assert d["overall_status"] == "PASS"
    assert d["legacy_overall_status"] == "PASS_WITH_INCOMPARABLE_MTF"


def test_missing_side_is_missing_not_zero():
    o = _optiland()
    o["spot_metrics"] = {"per_field": []}
    d = build_unified("a" * 64, _zemax(), o, contract=_contract(),
                      mtf_correlation=_corr(),
                      hard_constraints={"edge_min_mm": 0.5})
    assert d["metrics"]["rms_worst_um"]["status"] == "MISSING"
    assert d["metrics"]["rms_worst_um"]["value"] is None


def test_hard_constraint_violation_invalid():
    d = build_unified("a" * 64, _zemax(), _optiland(), contract=_contract(),
                      mtf_correlation=_corr(),
                      hard_constraints={"edge_min_mm": 0.40})
    assert d["hard_constraints"]["passed"] is False
    assert d["verdict"] == "INVALID"
    assert d["overall_status"] == "FAIL"


def test_baseline_equivalent_and_worse():
    base = {"rms_worst_um": 15.5, "mtf50_T_worst": 0.0725,
            "distortion_pct": 0.136}
    eq = build_unified("a" * 64, _zemax(), _optiland(), contract=_contract(),
                       baseline=base, mtf_correlation=_corr(),
                       hard_constraints={"edge_min_mm": 0.5})
    assert eq["verdict"] == "EQUIVALENT_TO_BASELINE"
    worse = build_unified("a" * 64, _zemax(rms_worst_um=30.0),
                          _optiland(spot_metrics={"per_field": [{"rms_um_poly": 31.0}]}),
                          contract=_contract(), baseline=base, mtf_correlation=_corr(),
                          hard_constraints={"edge_min_mm": 0.5})
    assert worse["comparison_to_baseline"]["rms_worst_um"]["verdict"] == "WORSE"


def test_hash_changes_with_inputs():
    a = build_unified("a" * 64, _zemax(), _optiland(), mtf_correlation=_corr())
    b = build_unified("b" * 64, _zemax(), _optiland(), mtf_correlation=_corr())
    assert a["result_sha256"] != b["result_sha256"]


def test_evidence_correlations():
    seed = json.loads((EVID / "mtf_correlation_seed_mono.json").read_text(encoding="utf-8"))
    a = json.loads((EVID / "mtf_correlation_A_mono.json").read_text(encoding="utf-8"))
    b = json.loads((EVID / "mtf_correlation_B_mono.json").read_text(encoding="utf-8"))
    assert seed["summary"]["passed"] is True
    assert a["summary"]["passed"] is True
    assert b["summary"]["passed"] is False


def test_evidence_unified_results():
    base = EVID / "unified"
    seed = json.loads((base / "seed.json").read_text(encoding="utf-8"))
    a = json.loads((base / "candidate_A.json").read_text(encoding="utf-8"))
    b = json.loads((base / "candidate_B.json").read_text(encoding="utf-8"))
    assert seed["overall_status"] == "PASS"
    assert a["verdict"] == "EQUIVALENT_TO_BASELINE"
    assert a["metrics"]["mtf50_T_worst"]["status"] == "VERIFIED"
    assert b["verdict"] == "INVALID"
    assert b["metrics"]["mtf50_T_worst"]["status"] == "INCOMPARABLE"
