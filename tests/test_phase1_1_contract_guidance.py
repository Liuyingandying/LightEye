# -*- coding: utf-8 -*-
"""Phase 1.1 Task B: no-contract guidance and seed revalidation."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import contract_service as CS  # noqa: E402
from app import design_contract as DC  # noqa: E402
from app import initial_design as ID  # noqa: E402
from app.candidate_manager import CandidateManager  # noqa: E402


def _micro_contract_without_quality() -> dict:
    c, _ = CS.apply_parse(
        DC.empty_contract(),
        "设计一个 100× 干式显微物镜，NA 0.9，工作距离 1 mm，盖玻片 0.17 mm")
    c = CS.answer_question(c, "magnification", 100)
    c = CS.answer_question(c, "tube_lens_focal_mm", 200)
    return c


def test_contract_health_without_contract_is_explicit():
    h = CS.contract_health(None)
    assert h["present"] is False
    assert h["missing_count"] >= 2
    keys = {m["key"] for m in h["missing"]}
    assert "system_type" in keys
    assert "Design Contract" in h["message"]


def test_contract_health_lists_microscope_gaps_without_guessing():
    c = _micro_contract_without_quality()
    h = CS.contract_health(c)
    assert h["present"] is True
    keys = {m["key"] for m in h["missing"]}
    # The existing question engine asks for a quality target; no value is invented.
    assert "mtf_min" in keys
    assert h["message"] == "合同已建立，但仍有待确认项"


def test_saved_contract_revalidates_seed_without_changing_acceptance_binding(tmp_path):
    case_id = "case_le50_optimized"
    good = {"version": 1, "parameters": {
        "efl_mm": {"value": 50.0, "unit": "mm", "source": "user_specified"},
        "f_number": {"value": 5.0, "unit": "", "source": "user_specified"},
        "field_deg": {"value": 40.0, "unit": "°",
                      "source": "user_specified"},
        "field_mode": {"value": "full", "unit": "", "source": "user_specified"},
        "wavelengths_nm": {"value": [480.0, 550.0, 650.0], "unit": "nm",
                           "source": "user_specified"},
    }}
    good["system_class"] = "imaging_objective"
    rec = ID.create_initial_candidate(tmp_path, case_id, contract=good)
    old_contract = rec.get("contract_sha256")
    assert old_contract == DC.contract_sha256(good)
    assert rec.get("seed_case_id") == case_id
    assert rec.get("seed_contract_check", {}).get("status") == "PASS"

    bad = {**good, "version": 2, "parameters": dict(good["parameters"])}
    bad["parameters"]["efl_mm"] = {"value": 100.0, "unit": "mm",
                                   "source": "user_specified"}
    out = ID.revalidate_seed_contract(tmp_path, bad)
    assert out["checked"] == 1
    saved = CandidateManager(tmp_path).get(rec["candidate_id"])
    assert saved["seed_contract_check"]["status"] == "FAIL"
    assert saved["seed_contract_rev"] == 2
    # Revalidation must not silently rebind an old evaluation to the new contract.
    assert saved["contract_sha256"] == old_contract
    assert saved["status"] == "CANDIDATE"


def test_workbench_wires_contract_gate_and_legacy_audit():
    js = (ROOT / "resources" / "ui" / "assets" / "app.js").read_text(
        encoding="utf-8")
    assert "CONTRACT GATE" in js
    assert 'id="contract-open"' in js
    assert "LEGACY_UNVERIFIED" in js
    assert 'id="cand-audit"' in js
