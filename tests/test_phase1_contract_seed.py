# -*- coding: utf-8 -*-
"""Phase 1 Task 7 regressions: Design Contract ↔ seeded case binding."""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "resources" / "copilot"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from app import design_contract as DC  # noqa: E402
from app import contract_seed_check as CSC  # noqa: E402
from app import initial_design as ID  # noqa: E402
from app.candidate_manager import CandidateError, CandidateManager  # noqa: E402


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


def test_contract_seed_check_pass_and_fail():
    case = next(c for c in ID.available_cases() if c["case_id"] == "case_le50_optimized")
    c = _contract()
    c["system_class"] = "imaging_objective"
    c["parameters"]["efl_mm"] = {"value": 50.0, "unit": "mm",
                                 "source": "user_specified"}
    c["parameters"]["f_number"] = {"value": 5.0, "unit": "",
                                   "source": "user_specified"}
    # LE50 uses a 20-degree half field (40 degrees full).
    c["parameters"]["field_deg"] = {"value": 40.0, "unit": "°",
                                    "source": "user_specified"}
    c["parameters"]["field_mode"] = {"value": "full", "unit": "",
                                     "source": "user_specified"}
    c["parameters"]["wavelengths_nm"] = {
        "value": [480.0, 550.0, 650.0], "unit": "nm", "source": "user_specified"}
    ok = CSC.check_contract_seed(c, case["conditions"], case["system_class"])
    assert ok["status"] == "PASS", ok
    bad = dict(c)
    bad["parameters"] = dict(c["parameters"])
    bad["parameters"]["efl_mm"] = {"value": 100.0, "unit": "mm",
                                   "source": "user_specified"}
    r = CSC.check_contract_seed(bad, case["conditions"], case["system_class"])
    assert r["status"] == "FAIL"


def test_initial_design_refuses_mismatched_contract(tmp_path):
    case_id = "case_le50_optimized"
    c = _contract()
    c["parameters"]["efl_mm"] = {"value": 100.0, "unit": "mm",
                                 "source": "user_specified"}
    with pytest.raises(CandidateError, match="不一致"):
        ID.create_initial_candidate(tmp_path, case_id, contract=c)


def test_candidate_records_contract_and_blocks_after_revision(tmp_path):
    case_id = "case_le50_optimized"
    c = _contract()
    c["system_class"] = "imaging_objective"
    c["parameters"]["efl_mm"] = {"value": 50.0, "unit": "mm",
                                 "source": "user_specified"}
    c["parameters"]["f_number"] = {"value": 5.0, "unit": "",
                                   "source": "user_specified"}
    # LE50 uses a 20-degree half field (40 degrees full).
    c["parameters"]["field_deg"] = {"value": 40.0, "unit": "°",
                                    "source": "user_specified"}
    c["parameters"]["field_mode"] = {"value": "full", "unit": "",
                                     "source": "user_specified"}
    c["parameters"]["wavelengths_nm"] = {
        "value": [480.0, 550.0, 650.0], "unit": "nm", "source": "user_specified"}
    rec = ID.create_initial_candidate(tmp_path, case_id, contract=c)
    assert rec["contract_rev"] == c["version"]
    assert rec["contract_sha256"] == DC.contract_sha256(c)
    mgr = CandidateManager(tmp_path)
    ev = tmp_path / "ev.json"
    ev.write_text(json.dumps({"source_zmx_sha256": rec["candidate_zmx_sha256"]}),
                  encoding="utf-8")
    mgr.link_evaluation(rec["candidate_id"], evaluation_id="e",
                        evaluation_path=str(ev), constraints_pass=True,
                        contract_rev=c["version"],
                        contract_sha256=DC.contract_sha256(c))
    with pytest.raises(CandidateError, match="合同已变化"):
        mgr.accept(rec["candidate_id"], current_contract_sha256="f" * 64)
    # Accept under the matching contract, then prove a later ACCEPT with a new
    # contract hash is refused instead of silently returning the old record.
    acc = mgr.accept(rec["candidate_id"],
                     current_contract_sha256=DC.contract_sha256(c))
    assert acc["status"] == "ACCEPTED"
    with pytest.raises(CandidateError, match="合同已变化"):
        mgr.accept(rec["candidate_id"], current_contract_sha256="f" * 64)


def test_seed_field_angle_is_converted_to_mm_not_compared_as_degrees():
    case = next(c for c in ID.available_cases() if c["case_id"] == "case_01859efc2f75")
    c = _contract()
    c["system_class"] = "imaging_objective"
    c["parameters"]["efl_mm"] = {"value": 50.0, "unit": "mm",
                                 "source": "user_specified"}
    c["parameters"]["f_number"] = {"value": 4.98, "unit": "",
                                   "source": "user_specified"}
    c["parameters"]["field_deg"] = {"value": 20.0, "unit": "°",
                                    "source": "user_specified"}
    c["parameters"]["field_mode"] = {"value": "half", "unit": "",
                                     "source": "user_specified"}
    c["parameters"]["wavelengths_nm"] = {
        "value": [480.0, 550.0, 650.0], "unit": "nm", "source": "user_specified"}
    r = CSC.check_contract_seed(c, case["conditions"], case["system_class"])
    check = next(x for x in r["checks"] if x["key"] == "field_deg")
    assert check["unit"] == "mm"
    assert abs(check["target"] - 50.0 * math.tan(math.radians(20.0))) < 1e-6
    # 20° half-field predicts 18.20 mm, not 20 mm -> must not be a fake PASS.
    assert check["status"] == "FAIL"
