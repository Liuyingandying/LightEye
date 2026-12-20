# -*- coding: utf-8 -*-
"""Phase 3 closed-loop tests (zero cost: fake CLI / fake worker / fake Zemax).

What is proven here: task freezing, seed↔contract gate, prompt binding,
dispatch, artifact collection, candidate lineage, contract evaluation wiring,
supervisor decisions and the UI entry point.

What is NOT proven here: real optics.  Real OpticStudio runs live in
``tools/p3_real_run.py`` behind an explicit opt-in.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6.QtCore")
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from app import design_contract as DC  # noqa: E402
from app import design_supervisor as DS  # noqa: E402
from app import design_task as DT  # noqa: E402
from app.agent_gateway import CliSpec  # noqa: E402
from app.auto_design import AutoDesignService, TERMINAL  # noqa: E402
from app.candidate_manager import CandidateManager  # noqa: E402

SEED = ROOT / "resources/sample_data/cooke_triplet/versions/20261104_214644_optimized/model.zmx"
FAKE_CLI = ROOT / "tests" / "fake_p3_cli.py"
FAKE_WORKER = ROOT / "tests" / "fake_p3_worker.py"


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


class _Env:
    def python_exe(self):
        return sys.executable

    def copilot_root(self):
        return ROOT / "resources" / "copilot"


def _task(tmp_path):
    return DT.create_design_task(tmp_path, contract=DT.cooke_contract(),
                                 seed_zmx=SEED, seed_bundle=SEED.parent)


def _service(tmp_path, **kw):
    task = _task(tmp_path)
    project = SimpleNamespace(path=tmp_path, project_id="p3test")
    spec = CliSpec(exe=sys.executable,
                   base_args=["-X", "utf8", str(FAKE_CLI)],
                   version="fake-1.0", entry_sha256="f" * 64)
    kw.setdefault("cli_spec", spec)
    kw.setdefault("require_model_lock", False)
    kw.setdefault("host_root", tmp_path / "host")
    task_doc = DT.load_task(tmp_path, task["task_id"])
    svc = AutoDesignService(None, project, task["task_id"], _Env(), **kw)
    return svc, task_doc


def _wait(svc, seconds=40):
    end = time.time() + seconds
    while time.time() < end:
        QApplication.instance().processEvents()
        if svc.state.get("state") in TERMINAL:
            return svc.state.get("state")
        time.sleep(0.03)
    return svc.state.get("state")


def _fake_eval(status="PASS", passed=True, metrics=None):
    contract = DT.cooke_contract()
    sha = DC.contract_sha256(contract)

    def runner(zmx, cid, cancel):
        digest = hashlib.sha256(Path(zmx).read_bytes()).hexdigest()
        return {
            "schema": "oda.evaluation_record/1", "evaluation_id": "eval_fake_p3",
            "candidate_id": cid, "source_zmx": str(zmx),
            "source_zmx_sha256": digest,
            "contract_rev": contract.get("version", 0),
            "contract_sha256": sha,
            "bundle": str(ROOT / "resources/sample_data/cooke_triplet"
                          / "versions/20261104_214644_optimized"),
            "unified": {
                "verdict": "EVALUATED", "overall_status": status,
                "mtf_status": "INCOMPARABLE",
                "hard_constraints": {
                    "passed": passed, "status": status,
                    "checks": [{"key": "efl_mm", "label": "EFL", "measured": 50.0,
                                "target": 50.0, "unit": "mm", "status": status}],
                    "contract_sha256": sha,
                    "contract_rev": contract.get("version", 0),
                },
                "metrics": metrics or {
                    "rms_worst_um": {"value": 10.0, "status": "VERIFIED"},
                    "mtf50_T_worst": {"value": 0.2, "status": "INCOMPARABLE"},
                    "distortion_pct": {"value": 0.1, "status": "VERIFIED"},
                },
            },
        }
    return runner


# --------------------------------------------------------------------------- #
# 1. task freezing + seed gate
# --------------------------------------------------------------------------- #
def test_task_freezes_seed_contract_and_variables(tmp_path):
    task = _task(tmp_path)
    root = tmp_path / "Workflows" / task["task_id"]
    assert task["seed_check"]["status"] == "PASS"
    assert task["seed"]["sha256"] == hashlib.sha256(SEED.read_bytes()).hexdigest()
    seed_copy = root / "seed" / "seed.zmx"
    assert seed_copy.exists()
    assert not (seed_copy.stat().st_mode & 0o200), "Seed 副本必须只读"
    assert (root / "seed" / "seed_report.json").exists()
    assert task["optimizable"]["n"] > 0
    assert task["compute_budget"]["optimizations"] == 1
    # contract snapshot is frozen and hashed
    assert task["contract"]["sha256"] == hashlib.sha256(
        (root / "contract.json").read_bytes()).hexdigest()


def test_task_refuses_duplicate_task_id(tmp_path):
    task = _task(tmp_path)
    with pytest.raises(DT.TaskError):
        DT.create_design_task(tmp_path, contract=DT.cooke_contract(),
                              seed_zmx=SEED, seed_bundle=SEED.parent,
                              task_id=task["task_id"])


def test_seed_contract_mismatch_is_blocking(tmp_path):
    contract = DT.cooke_contract()
    parsed = DC.normalize(contract)
    parsed["parameters"]["efl_mm"]["value"] = 100.0
    with pytest.raises(DT.TaskError, match="不一致"):
        DT.create_design_task(tmp_path, contract=parsed, seed_zmx=SEED,
                              seed_bundle=SEED.parent)


def test_seed_without_bundle_is_unverified_and_blocked(tmp_path):
    bare = tmp_path / "bare"
    bare.mkdir()
    (bare / "seed.zmx").write_bytes(SEED.read_bytes())
    with pytest.raises(DT.TaskError, match="无法与合同核验"):
        DT.create_design_task(tmp_path, contract=DT.cooke_contract(),
                              seed_zmx=bare / "seed.zmx", seed_bundle=bare)


# --------------------------------------------------------------------------- #
# 2. prompt binding
# --------------------------------------------------------------------------- #
def test_prompt_is_bound_to_task_contract_and_seed(tmp_path):
    svc, task = _service(tmp_path)
    built = svc.build_prompt()
    md, pkg = built["markdown"], built["package"]
    assert "oda.agent_design_plan/1" in md
    assert "output/candidate_plan.json" in md
    assert pkg["seed_sha256"] == task["seed"]["sha256"]
    assert pkg["prompt_sha256"] == hashlib.sha256(md.encode("utf-8")).hexdigest()
    assert pkg["contract_sha256_file"] == task["contract"]["sha256"]
    assert pkg["contract_revision"] == task["contract"]["revision"]
    allowed = [v["id"] for v in task["optimizable"]["variables"]]
    assert pkg["allowed_variables"] == allowed
    for var in allowed:
        assert var in md


# --------------------------------------------------------------------------- #
# 3. dispatch → plan collection
# --------------------------------------------------------------------------- #
def test_fake_cli_dispatch_collects_plan(tmp_path, qapp):
    svc, task = _service(tmp_path, stop_after="cli")
    svc.start()
    assert _wait(svc) == "CLI_SUCCEEDED"
    st = svc.get_state()
    assert st["cli"]["pid"] > 0
    assert st["cli"]["exit_code"] == 0
    assert st["cli"]["session_id"] == "sess_fake_p3"
    assert st["candidate"]["plan_sha256"]
    run = Path(st["cli"]["task_json"]).parent
    task_json = json.loads((run / "task.json").read_text(encoding="utf-8"))
    assert task_json["final_status"] == "SUCCEEDED"
    assert task_json["prompt_sha256"] == st["prompt"]["sha256"]
    assert task_json["protected_inputs"][0]["name"] == "seed.zmx"
    manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["n_files"] == 1
    seed_in = run / "input" / "seed.zmx"
    assert hashlib.sha256(seed_in.read_bytes()).hexdigest() == task["seed"]["sha256"]
    assert not (seed_in.stat().st_mode & 0o200)
    # task.json mirrors run state
    mirrored = json.loads((tmp_path / "Workflows" / task["task_id"]
                           / "task.json").read_text(encoding="utf-8"))
    assert mirrored["run_id"] == st["run_id"]


def test_cli_without_plan_fails(tmp_path, qapp, monkeypatch):
    monkeypatch.setenv("FAKE_P3_NO_PLAN", "1")
    svc, _ = _service(tmp_path, stop_after="cli")
    svc.start()
    assert _wait(svc) == "FAILED"
    st = svc.get_state()
    assert st["error"]["stage"] == "CLI"
    decision = json.loads((tmp_path / "Workflows" / st["task_id"] / "artifacts"
                           / "decision.json").read_text(encoding="utf-8"))
    assert decision["action"] == DS.ACTION_STOP
    assert decision["workflow_status"] == DS.WORKFLOW_FAIL


# --------------------------------------------------------------------------- #
# 4. candidate + decision
# --------------------------------------------------------------------------- #
def test_full_fake_loop_accepts_contract_pass(tmp_path, qapp):
    svc, _ = _service(tmp_path, candidate_worker=FAKE_WORKER,
                      evaluation_runner=_fake_eval("PASS", True))
    svc.start()
    assert _wait(svc) == "DECIDED"
    st = svc.get_state()
    c = st["candidate"]
    assert c["candidate_sha256"] != st["seed_sha256"]
    assert c["n_changed_variables"] == 1
    assert st["decision"]["workflow_status"] == DS.WORKFLOW_PASS
    assert st["decision"]["design_status"] == DS.DESIGN_PASS
    assert st["decision"]["action"] == DS.ACTION_ACCEPT
    mgr = CandidateManager(tmp_path)
    cand = mgr.get(c["candidate_id"])
    assert cand["creation_method"] == "agent_design"
    assert cand["lineage"] == [c["parent_candidate_id"]]
    assert cand["task_id"] == st["task_id"]
    assert cand["status"] == "ACCEPTED"
    assert cand["analysis_version_id"]
    # six required artifacts, each hashed
    art = tmp_path / "Workflows" / st["task_id"] / "artifacts"
    for name in ("original_seed.zmx", "generated_candidate.zmx",
                 "best_feasible.json", "evaluation.json", "decision.json",
                 "artifact_manifest.json"):
        assert (art / name).exists(), name
    manifest = json.loads((art / "artifact_manifest.json").read_text(encoding="utf-8"))
    names = {f["path"] for f in manifest["files"]}
    assert "generated_candidate.zmx" in names
    assert manifest["provenance"]["prompt_sha256"] == st["prompt"]["sha256"]
    best = json.loads((art / "best_feasible.json").read_text(encoding="utf-8"))
    assert best["selection"] == "candidate"


def test_full_fake_loop_rejects_contract_fail(tmp_path, qapp):
    svc, _ = _service(tmp_path, candidate_worker=FAKE_WORKER,
                      evaluation_runner=_fake_eval("FAIL", False))
    svc.start()
    assert _wait(svc) == "DECIDED"
    st = svc.get_state()
    assert st["decision"]["workflow_status"] == DS.WORKFLOW_PASS
    assert st["decision"]["design_status"] == DS.DESIGN_REJECTED
    assert st["decision"]["action"] == DS.ACTION_REJECT
    mgr = CandidateManager(tmp_path)
    assert mgr.get(st["candidate"]["candidate_id"])["status"] == "REJECTED"
    best = json.loads((tmp_path / "Workflows" / st["task_id"] / "artifacts"
                       / "best_feasible.json").read_text(encoding="utf-8"))
    assert best["selection"] == "seed"


def test_candidate_copy_of_seed_is_refused(tmp_path, qapp, monkeypatch):
    monkeypatch.setenv("FAKE_P3_COPY_ONLY", "1")
    svc, _ = _service(tmp_path, candidate_worker=FAKE_WORKER,
                      evaluation_runner=_fake_eval("PASS", True))
    svc.start()
    assert _wait(svc) == "FAILED"
    st = svc.get_state()
    assert st["error"]["stage"] == "CANDIDATE"
    assert "字节相同" in st["error"]["message"]


# --------------------------------------------------------------------------- #
# 5. supervisor rules (pure)
# --------------------------------------------------------------------------- #
def _decision(evaluation, **kw):
    contract = DT.cooke_contract()
    return DS.decide(run_id="r", task_id="t", candidate_id="c", contract=contract,
                     evaluation=evaluation,
                     seed={"sha256": "seed", "measured": {}},
                     candidate={"sha256": "cand",
                                "changed_variables": {"S1_R": {"delta": 0.1}}},
                     **kw)


def _record(status, passed, checks=None, sha="cand"):
    return {"evaluation_id": "e", "source_zmx_sha256": sha,
            "bundle": str(SEED.parent), "zemax_version": "2024 R1",
            "unified": {"hard_constraints": {
                "status": status, "passed": passed,
                "checks": checks or [{"key": "efl_mm", "label": "EFL",
                                      "status": status, "measured": 50.0,
                                      "target": 50.0, "unit": "mm"}]},
                "metrics": {}}}


def test_supervisor_pass_accepts():
    d = _decision(_record("PASS", True))
    assert d["action"] == DS.ACTION_ACCEPT
    assert d["design_status"] == DS.DESIGN_PASS


def test_supervisor_fail_rejects():
    d = _decision(_record("FAIL", False))
    assert d["action"] == DS.ACTION_REJECT
    assert d["design_status"] == DS.DESIGN_REJECTED


def test_supervisor_unverified_continues_only_with_budget():
    rec = _record("UNVERIFIED", None)

    class FakePath(str):
        def __new__(cls, v):
            return str.__new__(cls, v)

        def exists(self):
            return True

    rec["bundle"] = FakePath(rec["bundle"])
    assert _decision(rec, budget_remaining=2)["action"] == DS.ACTION_CONTINUE
    assert _decision(rec, budget_remaining=0)["action"] == DS.ACTION_REJECT
    assert _decision(rec)["design_status"] == DS.DESIGN_UNVERIFIED


def test_supervisor_stops_without_independent_measurement():
    missing_bundle = _record("PASS", True)
    missing_bundle["bundle"] = "Z:/does/not/exist"
    d = _decision(missing_bundle)
    assert d["action"] == DS.ACTION_STOP
    assert d["workflow_status"] == DS.WORKFLOW_FAIL


def test_supervisor_stops_on_engine_error():
    d = _decision(None, evaluation_error="Zemax ingest 失败")
    assert d["action"] == DS.ACTION_STOP


def test_supervisor_rejects_seed_copy_even_with_pass():
    contract = DT.cooke_contract()
    rec = _record("PASS", True, sha="same")
    d = DS.decide(run_id="r", task_id="t", candidate_id="c", contract=contract,
                  evaluation=rec, seed={"sha256": "same", "measured": {}},
                  candidate={"sha256": "same", "changed_variables": {}})
    assert d["action"] == DS.ACTION_STOP


# --------------------------------------------------------------------------- #
# 6. worker plan validation (no Zemax involved)
# --------------------------------------------------------------------------- #
def test_worker_plan_validation_rejects_unknown_variable():
    sys.path.insert(0, str(ROOT / "tools"))
    import agent_candidate_worker as W  # noqa: E402
    spec = DT.surface_variables(
        json.loads((SEED.parent / "osd.json").read_text(encoding="utf-8")))
    good = {"schema": "oda.agent_design_plan/1",
            "base_seed_sha256": hashlib.sha256(SEED.read_bytes()).hexdigest(),
            "action": "optimize", "variables": [spec["variables"][0]["id"]],
            "timeout_seconds": 60}
    plan = W.validate(dict(good), SEED, spec)
    assert plan["n_allowed"] == spec["n"]
    for mutate, msg in (
            ({"variables": ["S99_R"]}, "白名单"),
            ({"action": "delete"}, "action"),
            ({"base_seed_sha256": "0" * 64}, "不一致"),
            ({"timeout_seconds": 5}, "timeout")):
        with pytest.raises(W.PlanError, match=msg):
            W.validate({**good, **mutate}, SEED, spec)


def test_collector_refuses_traversal_and_symlink(tmp_path):
    from app.agent_gateway import ArtifactCollector, TaskWorkspace
    ws = TaskWorkspace(tmp_path, "run_collect")
    (ws.output_dir / "ok.json").write_text("{}", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    try:
        (ws.output_dir / "link.txt").symlink_to(outside)
    except (OSError, NotImplementedError):
        pass  # symlink creation may need privileges on Windows
    manifest = ArtifactCollector(ws).collect()
    names = {f["path"] for f in manifest["files"]}
    assert "output/ok.json" in names
    assert "output/link.txt" not in names


# --------------------------------------------------------------------------- #
# 7. UI entry point is wired to the same backend
# --------------------------------------------------------------------------- #
def test_ui_entry_uses_same_backend():
    bridge = (ROOT / "app" / "bridge.py").read_text(encoding="utf-8")
    window = (ROOT / "app" / "window.py").read_text(encoding="utf-8")
    js = (ROOT / "resources/ui/assets/app.js").read_text(encoding="utf-8")
    assert "def startAutoDesign" in bridge
    assert "def getAutoDesignState" in bridge
    assert "def cancelAutoDesign" in bridge
    assert "def start_auto_design" in window
    assert "AutoDesignService(" in window
    assert 'data-act="auto-design"' in js
    assert "startAutoDesign(" in js
