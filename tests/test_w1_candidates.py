# -*- coding: utf-8 -*-
"""W1：Candidate Manager / Evaluation Service / Initial Design 测试。"""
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
from app.evaluation_service import EvaluationError, EvaluationService  # noqa: E402
from app import initial_design as ID  # noqa: E402


def _zmx(p: Path, tag: str = "a") -> Path:
    p.write_text(f"VERS 231205\nMODE SEQ\nSURF 2\n  STOP\n{tag}\n", encoding="utf-8")
    return p


def test_candidate_create_derive_accept_rollback(tmp_path):
    mgr = CandidateManager(tmp_path)
    seed = _zmx(tmp_path / "seed.zmx", "seed")
    c1 = mgr.create_from_zmx(seed, method="import")
    assert c1["candidate_zmx_sha256"] == hashlib.sha256(seed.read_bytes()).hexdigest()
    child = _zmx(tmp_path / "child.zmx", "child")
    c2 = mgr.derive(c1["candidate_id"], child, reason="test")
    assert c1["candidate_id"] in c2["lineage"]
    with pytest.raises(CandidateError, match="独立评价"):
        mgr.accept(c2["candidate_id"])
    ev = tmp_path / "e1.json"
    ev.write_text(json.dumps({"source_zmx_sha256": c2["candidate_zmx_sha256"]}),
                  encoding="utf-8")
    mgr.link_evaluation(c2["candidate_id"], evaluation_id="e1",
                        evaluation_path=str(ev),
                        constraints_pass=True, mtf_status="VERIFIED",
                        metrics={"rms_worst_um": 15.0})
    acc = mgr.accept(c2["candidate_id"])
    assert acc["decision"] == "ACCEPTED"
    assert mgr.best()["candidate_id"] == c2["candidate_id"]
    # rollback 到最近 ACCEPTED 祖先（c1 未接受 → 无 best）
    rb = mgr.rollback(c2["candidate_id"], "revert")
    assert rb["decision"] == "ROLLED_BACK"


def test_accept_requires_constraints(tmp_path):
    mgr = CandidateManager(tmp_path)
    c = mgr.create_from_zmx(_zmx(tmp_path / "a.zmx"), method="import")
    ev = tmp_path / "e.json"
    ev.write_text(json.dumps({"source_zmx_sha256": c["candidate_zmx_sha256"]}),
                  encoding="utf-8")
    mgr.link_evaluation(c["candidate_id"], evaluation_id="e", evaluation_path=str(ev),
                        constraints_pass=False)
    with pytest.raises(CandidateError, match="硬约束"):
        mgr.accept(c["candidate_id"])


def test_rejected_cannot_be_revived(tmp_path):
    mgr = CandidateManager(tmp_path)
    c = mgr.create_from_zmx(_zmx(tmp_path / "a.zmx"), method="import")
    ev = tmp_path / "e.json"
    ev.write_text(json.dumps({"source_zmx_sha256": c["candidate_zmx_sha256"]}),
                  encoding="utf-8")
    mgr.link_evaluation(c["candidate_id"], evaluation_id="e", evaluation_path=str(ev),
                        constraints_pass=True)
    mgr.reject(c["candidate_id"], "test")
    with pytest.raises(CandidateError, match="不能 ACCEPT"):
        mgr.accept(c["candidate_id"])


def test_accept_rejects_evaluation_for_another_model(tmp_path):
    mgr = CandidateManager(tmp_path)
    c = mgr.create_from_zmx(_zmx(tmp_path / "a.zmx"), method="import")
    ev = tmp_path / "e.json"
    ev.write_text(json.dumps({"source_zmx_sha256": "0" * 64}), encoding="utf-8")
    mgr.link_evaluation(c["candidate_id"], evaluation_id="e", evaluation_path=str(ev),
                        constraints_pass=True)
    with pytest.raises(CandidateError, match="SHA256"):
        mgr.accept(c["candidate_id"])


def test_create_never_overwrites(tmp_path):
    mgr = CandidateManager(tmp_path)
    src = _zmx(tmp_path / "a.zmx")
    ids = {mgr.create_from_zmx(src, method="import")["candidate_id"] for _ in range(3)}
    assert len(ids) == 3
    assert len(list((tmp_path / "Candidates").glob("*.zmx"))) == 3


def test_diff(tmp_path):
    a = _zmx(tmp_path / "a.zmx", "a")
    b = _zmx(tmp_path / "b.zmx", "b")
    d = CandidateManager.diff(a, b)
    assert d["added_lines"] and d["removed_lines"]
    assert d["parent_sha256"] != d["candidate_sha256"]


# --------------------------------------------------------------------------- #
def _fake_ingest(zmx: Path, edir: Path) -> Path:
    bundle = edir / "bundle"
    bundle.mkdir(parents=True)
    zsha = hashlib.sha256(Path(zmx).read_bytes()).hexdigest()
    metrics = {"sha256": zsha, "n_surfaces": 8, "n_elements": 3,
               "first_order": {"efl": 50.0, "working_fno": 5.0, "enpd": 10.0},
               "spot_worst_rms_um": 15.5, "astigmatism": [{"max_distortion_pct": 0.1}],
               "glasses": ["F2", "SK16"]}
    analyses = {"mtf": {"fields": [{"freq_lpmm": [50.0], "T": [0.07], "S": [0.1]}]}}
    osd = {"surfaces": [], "elements": []}
    for n, d in (("metrics.json", metrics), ("analyses.json", analyses), ("osd.json", osd)):
        (bundle / n).write_text(json.dumps(d), encoding="utf-8")
    return bundle


def _fake_optiland(zmx, osd, out):
    return {"engine": "FakeOptiland", "engine_version": "0",
            "source_zmx_sha256": hashlib.sha256(Path(zmx).read_bytes()).hexdigest(),
            "import_status": "VERIFIED",
            "paraxial_metrics": {"efl_mm": 50.0, "working_fno": 5.0},
            "spot_metrics": {"per_field": [{"rms_um_poly": 15.6}]},
            "mtf_metrics": {"fft_mtf": {"worst_T": 0.071, "worst_S": 0.1}},
            "wavefront_metrics": {"opd_rms_waves": 0.9},
            "psf_metrics": {"strehl_ratio": 0.1},
            "distortion_metrics": {"max_pct": 0.1}}


def test_evaluation_service_record(tmp_path):
    zmx = _zmx(tmp_path / "cand.zmx")
    svc = EvaluationService(tmp_path, ingest_runner=_fake_ingest,
                            optiland_runner=_fake_optiland)
    contract = {"parameters": {
        "efl_mm": {"value": 50.0, "unit": "mm", "source": "user_specified"},
        "f_number": {"value": 5.0, "unit": "", "source": "user_specified"},
    }}
    rec = svc.evaluate(zmx, candidate_id="c1", contract=contract)
    assert rec["schema"] == "oda.evaluation_record/1"
    assert rec["unified"]["hard_constraints"]["passed"] is True
    assert rec["unified"]["metrics"]["rms_worst_um"]["status"] == "VERIFIED"
    assert rec["analysis_version_id"]
    assert "mtf_freq_lp_mm" in rec["analysis_settings"]
    assert rec["analysis_settings"]["source"] == "core.cli ingest"
    assert (tmp_path / "Evaluations" / rec["evaluation_id"] / "evaluation.json").exists()
    rec2 = svc.evaluate(zmx, candidate_id="c1")
    assert rec2["evaluation_id"] != rec["evaluation_id"]


def test_evaluation_rejects_missing_runner(tmp_path):
    zmx = _zmx(tmp_path / "cand.zmx")
    with pytest.raises(EvaluationError):
        EvaluationService(tmp_path).evaluate(zmx)


@pytest.mark.skipif(not ID.available_cases(), reason="知识库案例不可用")
def test_initial_design_from_available_case(tmp_path):
    case = next(c for c in ID.available_cases() if c["available"])
    cand = ID.create_initial_candidate(tmp_path, case["case_id"])
    assert Path(cand["candidate_zmx"]).exists()
    assert cand["creation_method"] == "initial_design_case"
    assert cand["candidate_zmx_sha256"] == case["model_hash"]


def test_supervisor_readonly_binding(tmp_path):
    from app.supervisor_readonly import supervisor_state
    mgr = CandidateManager(tmp_path)
    c = mgr.create_from_zmx(_zmx(tmp_path / "a.zmx"), method="optimization",
                            strategy_id="s1", optimization_run_id="run1")
    run = tmp_path / "OptimizationRuns" / "run1"
    run.mkdir(parents=True)
    strategy = {"objective": "rms_worst_field", "merit_profile": "rms_priority"}
    operands = [{"type": kind, "weight": 1,
                 "cells": {"3": "2", "4": f, "5": "5.000"}}
                for f in ("1", "2", "3") for kind in ("MTFT", "MTFS")]
    merit = {"profile": "rms_priority", "operands": operands,
             "reload_matches": True, "n_trac": 3, "n_dist": 1}
    (run / "strategy.json").write_text(json.dumps(strategy), encoding="utf-8")
    (run / "merit_spec.json").write_text(json.dumps(merit), encoding="utf-8")
    state = supervisor_state(tmp_path)
    assert state["read_only"] is True and state["new_optimization"] is False
    assert state["runs"][0]["binding"]["status"] == "VERIFIED"
    row = next(x for x in state["candidates"] if x["candidate_id"] == c["candidate_id"])
    assert row["binding_status"] == "VERIFIED"


def test_initial_design_matches_contract_v2_parameters():
    matches = ID.match_cases({"parameters": {
        "f_number": {"value": 5.0},
        "efl_mm": {"value": 50.0},
    }})
    assert matches
    assert all(m["match_score"] > 0 for m in matches)
