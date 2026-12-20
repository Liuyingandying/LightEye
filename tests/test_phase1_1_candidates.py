# -*- coding: utf-8 -*-
"""Phase 1.1 Task A: legacy ACCEPTED candidate governance."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.candidate_manager import CandidateError, CandidateManager  # noqa: E402
from app import design_contract as DC  # noqa: E402


def _zmx(p: Path) -> Path:
    p.write_text("VERS 231205\nMODE SEQ\nSURF 2\n  STOP\n", encoding="utf-8")
    return p


def _accept(mgr: CandidateManager, rec: dict, *, contract: dict | None = None,
            current_sha: str = "") -> dict:
    ev = mgr.root / f"ev_{rec['candidate_id']}.json"
    ev.write_text(json.dumps({"source_zmx_sha256": rec["candidate_zmx_sha256"]}),
                  encoding="utf-8")
    mgr.link_evaluation(
        rec["candidate_id"], evaluation_id="e", evaluation_path=str(ev),
        constraints_pass=True, contract_rev=(contract or {}).get("version") if contract else None,
        contract_sha256=DC.contract_sha256(contract) if contract else "")
    return mgr.accept(rec["candidate_id"], current_contract_sha256=current_sha)


def test_legacy_accepted_without_contract_is_legacy_unverified(tmp_path):
    mgr = CandidateManager(tmp_path)
    rec = mgr.create_from_zmx(_zmx(tmp_path / "a.zmx"), method="import")
    accepted = _accept(mgr, rec)
    assert accepted["status"] == "ACCEPTED"
    assert not accepted.get("contract_sha256")

    audit = mgr.audit()
    assert audit["n_accepted"] == 1
    assert audit["n_legacy_unverified"] == 1
    item = audit["items"][0]
    assert item["stored_status"] == "ACCEPTED"
    assert item["effective_status"] == "UNVERIFIED"
    assert item["verification_status"] == "UNVERIFIED"
    assert item["legacy_unverified"] is True
    assert item["acceptance_reason"] == "missing_contract_sha256"
    best = mgr.best_audited()
    assert best["verification_status"] == "UNVERIFIED"


def test_legacy_migration_dry_run_then_explicit_apply(tmp_path):
    mgr = CandidateManager(tmp_path)
    rec = mgr.create_from_zmx(_zmx(tmp_path / "a.zmx"), method="import")
    accepted = _accept(mgr, rec)
    path = mgr._path(accepted["candidate_id"])
    before = path.read_bytes()
    original = json.loads(before)
    original_hash = hashlib.sha256(
        json.dumps(original, ensure_ascii=False, sort_keys=True, default=str)
        .encode("utf-8")).hexdigest()

    dry = mgr.migrate_legacy_acceptances()
    assert dry["dry_run"] is True
    assert dry["n_would_migrate"] == 1
    assert path.read_bytes() == before          # dry-run never writes

    with pytest.raises(CandidateError, match="confirm"):
        mgr.migrate_legacy_acceptances(apply=True, confirm=False)
    assert path.read_bytes() == before

    applied = mgr.migrate_legacy_acceptances(apply=True, confirm=True)
    assert applied["n_migrated"] == 1
    after = json.loads(path.read_text(encoding="utf-8"))
    # Original lifecycle/time/model identity preserved.
    assert after["status"] == "ACCEPTED"
    assert after["accepted_at"] == original["accepted_at"]
    assert after["candidate_zmx_sha256"] == original["candidate_zmx_sha256"]
    assert after["legacy_original_record_sha256"] == original_hash
    assert after["verification_status"] == "UNVERIFIED"
    assert after["legacy_unverified"] is True
    assert after["legacy_reason"] == "missing_contract_sha256"


def test_verified_accepted_with_contract_and_evaluation(tmp_path):
    contract = {"version": 7, "parameters": {"na": {"value": 0.9}}}
    sha = DC.contract_sha256(contract)
    mgr = CandidateManager(tmp_path)
    rec = mgr.create_from_zmx(_zmx(tmp_path / "a.zmx"), method="import",
                              contract=contract)
    accepted = _accept(mgr, rec, contract=contract, current_sha=sha)
    assert accepted["status"] == "ACCEPTED"
    audit = mgr.audit(sha)
    item = audit["items"][0]
    assert item["verification_status"] == "VERIFIED"
    assert item["effective_status"] == "ACCEPTED"
    assert item["legacy_unverified"] is False
    assert mgr.best_audited(sha)["verification_status"] == "VERIFIED"


def test_contract_change_marks_accepted_unverified(tmp_path):
    contract = {"version": 1, "parameters": {"na": {"value": 0.9}}}
    sha = DC.contract_sha256(contract)
    mgr = CandidateManager(tmp_path)
    rec = mgr.create_from_zmx(_zmx(tmp_path / "a.zmx"), method="import",
                              contract=contract)
    _accept(mgr, rec, contract=contract, current_sha=sha)
    item = mgr.audit("f" * 64)["items"][0]
    assert item["verification_status"] == "UNVERIFIED"
    assert item["effective_status"] == "UNVERIFIED"
    assert item["acceptance_reason"] == "contract_changed"


def test_legacy_accepted_cannot_be_reaccepted_as_current(tmp_path):
    mgr = CandidateManager(tmp_path)
    rec = mgr.create_from_zmx(_zmx(tmp_path / "a.zmx"), method="import")
    _accept(mgr, rec)
    with pytest.raises(CandidateError, match="历史 ACCEPTED"):
        mgr.accept(rec["candidate_id"], current_contract_sha256="a" * 64)
