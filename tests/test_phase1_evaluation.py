# -*- coding: utf-8 -*-
"""Phase 1 Task 3 regressions: contract-driven evaluation, no Cooke truth."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "resources" / "copilot"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from app.evaluation_contract import build_unified  # noqa: E402


def _z(**over):
    base = {"efl_mm": 100.0, "working_fno": 2.0, "enpd": 50.0,
            "rms_worst_um": 3.0, "mtf_at_req_T_worst": 0.4,
            "mtf_at_req_freq_lpmm": 50.0, "distortion_pct": 0.2,
            "n_elements": 7, "total_track_mm": 120.0, "max_diameter_mm": 55.0,
            "wavelengths_nm": [486.0, 587.0, 656.0], "field_type": "Angle",
            "field_max_abs": 5.0, "glasses": ["X"]}
    base.update(over)
    return base


def _o(**over):
    base = {"paraxial_metrics": {"efl_mm": 100.0, "working_fno": 2.0},
            "spot_metrics": {"per_field": [{"rms_um_poly": 3.1}]},
            "mtf_metrics": {"fft_mtf": {"worst_T": 0.41}},
            "wavefront_metrics": {"opd_rms_waves": 0.2},
            "psf_metrics": {"strehl_ratio": 0.5},
            "distortion_metrics": {"max_pct": 0.2}}
    base.update(over)
    return base


def _contract(**over):
    c = {"version": 3, "parameters": {
        "efl_mm": {"value": 100.0, "unit": "mm", "source": "user_specified"},
        "f_number": {"value": 2.0, "unit": "", "source": "user_specified"},
        "spot_rms_max_um": {"value": 5.0, "unit": "µm", "source": "user_specified"},
        "field_deg": {"value": 10.0, "unit": "°", "source": "user_specified"},
        "field_mode": {"value": "full", "unit": "", "source": "user_specified"},
        "wavelengths_nm": {"value": [486.0, 587.0, 656.0], "unit": "nm",
                           "source": "user_specified"},
    }, "acceptance": {"criteria": []}, "hard_constraints": []}
    c.update(over)
    return c


def test_contract_driven_non_cooke_pass():
    d = build_unified("a" * 64, _z(), _o(), contract=_contract())
    assert d["overall_status"] == "PASS", d["hard_constraints"]
    assert d["hard_constraints"]["passed"] is True
    assert d["hard_constraints"]["contract_rev"] == 3


def test_no_contract_is_unverified_not_pass():
    d = build_unified("a" * 64, _z(), _o())
    assert d["overall_status"] == "UNVERIFIED"
    assert d["hard_constraints"]["passed"] is None
    assert d["verdict"] == "UNVERIFIED"


def test_contract_missing_required_data_is_unverified():
    c = _contract()
    c["parameters"]["mtf_min"] = {"value": 0.3, "unit": "", "source": "user_specified"}
    c["parameters"]["mtf_freq_lp_mm"] = {"value": 50.0, "unit": "lp/mm",
                                         "source": "user_specified"}
    d = build_unified("a" * 64, _z(mtf_at_req_T_worst=None), _o(), contract=c)
    assert d["overall_status"] == "UNVERIFIED"
    check = next(x for x in d["hard_constraints"]["checks"] if x["key"] == "mtf_min")
    assert check["status"] == "UNVERIFIED"


def test_contract_failure_is_fail():
    c = _contract()
    c["parameters"]["spot_rms_max_um"] = {"value": 1.0, "unit": "µm",
                                          "source": "user_specified"}
    d = build_unified("a" * 64, _z(rms_worst_um=3.0), _o(), contract=c)
    assert d["overall_status"] == "FAIL"
    assert d["hard_constraints"]["passed"] is False


def test_contract_field_full_vs_half_is_checked():
    c = _contract()
    c["parameters"]["field_deg"] = {"value": 20.0, "unit": "°",
                                    "source": "user_specified"}
    c["parameters"]["field_mode"] = {"value": "full", "unit": "",
                                     "source": "user_specified"}
    # Zemax field is half 20° -> expected half 10° -> fail
    d = build_unified("a" * 64, _z(field_max_abs=20.0), _o(), contract=c)
    check = next(x for x in d["hard_constraints"]["checks"] if x["key"] == "field_deg")
    assert check["status"] == "FAIL"
