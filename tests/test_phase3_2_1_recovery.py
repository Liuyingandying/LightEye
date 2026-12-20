# -*- coding: utf-8 -*-
"""Phase 3.2.1 recovery tests (offline, zero-cost).

Covers the durable budget state machine, Prompt Compiler retrieval/integrity,
prompt SHA ↔ CLI argv binding, and Worker merit_overrides validation/echo.
No real model or OpticStudio is invoked.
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
for path in (ROOT, ROOT / "resources" / "copilot"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from PySide6.QtWidgets import QApplication  # noqa: E402

from app import contract_service as CS  # noqa: E402
from app import design_task as DT  # noqa: E402
from app.agent_gateway import CliSpec  # noqa: E402
from app.auto_design import AutoDesignService  # noqa: E402
from app.workflow_budget import (BudgetError, BudgetManager,  # noqa: E402
                                 default_budget_for_rounds)

MICRO_BUNDLE = ROOT / "tests/fixtures/microscope_100x"
MICRO_SEED = MICRO_BUNDLE / "model.zmx"
COOKE_SEED = (ROOT / "resources/sample_data/cooke_triplet/versions/"
              "20261104_214644_optimized/model.zmx")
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


def _microscope_contract() -> dict:
    text = ("设计一个 100× 干式显微物镜，NA 0.9，工作距离 1 mm，"
            "盖玻片 0.17 mm，管镜焦距 200 mm，MTF 不低于 0.30，"
            "波长 486.1327 / 546.074 / 587.5618 / 656.2725 nm")
    c = CS.dispatch("parse", {"text": text})["contract"]
    c = CS.dispatch("setCells", {
        "contract": c, "assistant_context": {"unified": True, "text": text},
        "cells": [{
            "key": "mtf_freq_lp_mm", "value": 20.0, "unit": "lp/mm",
            "source": "assumed", "confirmed": True,
            "evidence": "沿用项目 100× 显微物镜报告 MTF 评价频率 20 lp/mm",
        }]})["contract"]
    return c


# --------------------------------------------------------------------------- #
# 1. Budget v2 lifecycle
# --------------------------------------------------------------------------- #
def test_legacy_v1_budget_does_not_block_new_task(tmp_path):
    wf = tmp_path / "Workflows"
    wf.mkdir()
    (wf / "_budget_state.json").write_text(json.dumps({
        "consumed": {"llm_requests": 3, "optimizations": 3, "evaluations": 3},
        "reserved": {},
    }), encoding="utf-8")
    limits = default_budget_for_rounds(3)
    mgr = BudgetManager(tmp_path, policy={"limits": limits}, task_id="new_task")
    st = mgr.status()
    assert st["schema"] == "oda.workflow_budget_status/2"
    assert st["limits"] == limits
    assert st["consumed"] == {}
    assert st["reserved"] == {}
    assert st["available"] == limits
    assert st["legacy_project_consumed"]["llm_requests"] == 3
    pre = mgr.preflight({k: limits[k] for k in limits})
    assert pre["ok"] is True
    rid = mgr.reserve("llm_requests", 1, key="new_task:r1:llm", run_id="new_task")
    assert rid
    raw = json.loads((wf / "_budget_state.json").read_text(encoding="utf-8"))
    assert raw["schema"] == "oda.workflow_budget/2"
    assert raw["legacy"]["consumed"]["llm_requests"] == 3
    assert "new_task" in raw["tasks"]


def test_reservation_lifecycle_is_separated_idempotent_and_bounded(tmp_path):
    mgr = BudgetManager(tmp_path, policy={"limits": {
        "llm_requests": 3, "optimizations": 3, "evaluations": 3}}, task_id="t1")
    rid1 = mgr.reserve("llm_requests", 1, key="k1", run_id="t1")
    assert mgr.reserve("llm_requests", 1, key="k1", run_id="t1") == rid1
    st = mgr.status()
    assert st["consumed"].get("llm_requests", 0) == 0
    assert st["reserved"] == {"llm_requests": 1}
    assert st["available"]["llm_requests"] == 2
    rid2 = mgr.reserve("llm_requests", 1, key="k2", run_id="t1")
    rid3 = mgr.reserve("llm_requests", 1, key="k3", run_id="t1")
    assert mgr.status()["available"]["llm_requests"] == 0
    with pytest.raises(BudgetError) as exc:
        mgr.reserve("llm_requests", 1, key="k4", run_id="t1")
    msg = str(exc.value)
    assert "已消耗 0，已预留 3" in msg and "可用 0" in msg
    assert "申请 1，上限 3，缺少 1" in msg
    assert exc.value.shortages == {"llm_requests": 1}
    # launch tracking + commit idempotency
    assert mgr.mark_launched(rid1, pid=1234, detail="test") is True
    res = mgr.commit(rid1, 1, outcome="success")
    assert res["ok"] and res["consumed"] == 1
    again = mgr.commit(rid1, 1, outcome="success")
    assert again.get("idempotent") is True
    st = mgr.status()
    assert st["consumed"]["llm_requests"] == 1
    assert st["reserved"]["llm_requests"] == 2
    assert st["available"]["llm_requests"] == 0
    # unlaunched release does not consume; release is idempotent
    rel = mgr.release(rid2, reason="cli_not_launched")
    assert rel["ok"]
    assert mgr.release(rid2, reason="again")["idempotent"] is True
    st = mgr.status()
    assert st["consumed"]["llm_requests"] == 1
    assert st["reserved"]["llm_requests"] == 1
    assert st["available"]["llm_requests"] == 1
    # released key is reusable
    rid4 = mgr.reserve("llm_requests", 1, key="k2", run_id="t1")
    assert rid4 != rid2
    # unknown id is rejected, not silently ignored
    assert mgr.release("res_missing")["ok"] is False
    assert mgr.commit("res_missing")["ok"] is False


def test_preflight_reports_exact_shortage_without_mutation(tmp_path):
    mgr = BudgetManager(tmp_path, policy={"limits": {
        "llm_requests": 2, "optimizations": 2, "evaluations": 2}},
        task_id="pre")
    rid = mgr.reserve("llm_requests", 1, key="a", run_id="pre")
    before = (tmp_path / "Workflows" / "_budget_state.json").read_text(encoding="utf-8")
    pre = mgr.preflight({"llm_requests": 2, "optimizations": 2, "evaluations": 2})
    assert pre["ok"] is False
    assert pre["shortages"] == {"llm_requests": 1}
    assert pre["consumed"].get("llm_requests", 0) == 0
    assert pre["reserved"] == {"llm_requests": 1}
    assert "需要 2，可用 1（已消耗 0，已预留 1，上限 2），缺少 1" in pre["message"]
    after = (tmp_path / "Workflows" / "_budget_state.json").read_text(encoding="utf-8")
    assert before == after
    mgr.mark_launched(rid, detail="x")
    mgr.commit(rid)
    pre2 = mgr.preflight({"llm_requests": 2})
    assert pre2["shortages"] == {"llm_requests": 1}
    assert "已消耗 1，已预留 0" in pre2["message"]


def test_preflight_new_task_blocks_before_task_creation_with_policy_cap(tmp_path):
    wf = tmp_path / "Workflows"
    wf.mkdir()
    (wf / "budget_policy.json").write_text(json.dumps({
        "limits": {"llm_requests": 3, "optimizations": 2, "evaluations": 2},
        "project_limits": {"llm_requests": 4, "optimizations": 4, "evaluations": 4},
    }), encoding="utf-8")
    pre = BudgetManager.preflight_new_task(
        tmp_path, default_budget_for_rounds(3, repair=True))
    assert pre["ok"] is False
    assert pre["shortages"] == {"llm_requests": 2,
                                "optimizations": 2, "evaluations": 2}
    assert "缺少 2" in pre["message"]
    assert not (wf / "anything").exists()


def test_recover_task_settles_launched_and_unlaunched_reservations(tmp_path):
    mgr = BudgetManager(tmp_path, policy={"limits": {
        "llm_requests": 2, "optimizations": 2, "evaluations": 2}}, task_id="rec")
    rid_llm = mgr.reserve("llm_requests", 1, key="rec:r1:llm", run_id="rec")
    mgr.mark_launched(rid_llm, pid=4321)
    rid_opt = mgr.reserve("optimizations", 1, key="rec:r1:opt", run_id="rec")
    rec = mgr.recover_task("rec")
    assert [r["kind"] for r in rec["recovered"]] == ["llm_requests"]
    assert [r["kind"] for r in rec["released"]] == ["optimizations"]
    assert rec["consumed"] == {"llm_requests": 1}
    st = mgr.status()
    assert st["reserved"] == {}
    assert st["consumed"]["llm_requests"] == 1
    assert st["consumed"].get("optimizations", 0) == 0
    # an idempotent reserve after crash recovery observes the committed ledger
    assert mgr.reserve("llm_requests", 1, key="rec:r1:llm", run_id="rec") == rid_llm
    rid_new = mgr.reserve("optimizations", 1, key="rec:r1:opt", run_id="rec")
    assert rid_new != rid_opt


def test_default_budget_supports_three_rounds_with_bounded_headroom():
    b = default_budget_for_rounds(3, repair=True)
    assert b == {"llm_requests": 5, "optimizations": 4, "evaluations": 4}
    # One planning call + one optimization + one evaluation per round is
    # covered with an explicit, finite headroom for one repair/extra round.
    assert b["llm_requests"] >= 3 and b["optimizations"] >= 3
    assert b["evaluations"] >= 3
    assert default_budget_for_rounds(1, repair=False) == {
        "llm_requests": 1, "optimizations": 1, "evaluations": 1}


def test_auto_design_preflight_blocks_dispatch_before_cli_launch(tmp_path, qapp):
    task = DT.create_design_task(
        tmp_path, contract=DT.cooke_contract(), seed_zmx=COOKE_SEED,
        seed_bundle=COOKE_SEED.parent, task_id="low_budget",
        budget={"llm_requests": 1, "optimizations": 1, "evaluations": 1})
    project = SimpleNamespace(path=tmp_path, project_id="p321pre")
    spec = CliSpec(exe=sys.executable, base_args=["-X", "utf8", str(FAKE_CLI)],
                   version="fake-1.0", entry_sha256="f" * 64)
    svc = AutoDesignService(
        None, project, task["task_id"], _Env(), cli_spec=spec,
        require_model_lock=False, host_root=tmp_path / "host",
        candidate_worker=FAKE_WORKER, max_rounds=3)
    st = svc.start()
    assert st["state"] == "FAILED"
    assert st["error"]["stage"] == "DISPATCH"
    assert st["cli"]["status"] == "CLI_NOT_LAUNCHED"
    assert st["cli"]["launched"] is False
    assert "缺少 2" in st["error"]["message"]
    assert "CLI_NOT_LAUNCHED" in st["error"].get("cli_status", "")
    nl = svc.evidence / "cli_not_launched.json"
    assert nl.exists()
    rec = json.loads(nl.read_text(encoding="utf-8"))
    assert rec["schema"] == "oda.cli_not_launched/1"
    assert rec["stage"] == "DISPATCH"
    assert rec["prompt_compiled"] is False
    assert not (svc.host / "dispatch.json").exists()
    assert not (svc.host / "AgentRuns").exists()
    # the task budget was NOT consumed by a CLI that never started
    bst = svc.budget.status()
    assert bst["consumed"] == {}
    assert bst["reserved"] == {}
    assert bst["available"] == {"llm_requests": 1, "optimizations": 1,
                                "evaluations": 1}


def test_auto_design_cli_prompt_sha_matches_argv_and_input_file(tmp_path, qapp):
    task = DT.create_design_task(
        tmp_path, contract=DT.cooke_contract(), seed_zmx=COOKE_SEED,
        seed_bundle=COOKE_SEED.parent, task_id="sha_bind",
        budget={"llm_requests": 2, "optimizations": 2, "evaluations": 2})
    project = SimpleNamespace(path=tmp_path, project_id="p321sha")
    spec = CliSpec(exe=sys.executable, base_args=["-X", "utf8", str(FAKE_CLI)],
                   version="fake-1.0", entry_sha256="f" * 64)
    svc = AutoDesignService(
        None, project, task["task_id"], _Env(), cli_spec=spec,
        require_model_lock=False, host_root=tmp_path / "host",
        candidate_worker=FAKE_WORKER, stop_after="cli", max_rounds=1)
    svc.start()
    deadline = time.time() + 30
    while time.time() < deadline:
        QApplication.instance().processEvents()
        if svc.state.get("state") in ("CLI_SUCCEEDED", "FAILED", "CANCELLED"):
            break
        time.sleep(0.03)
    st = svc.get_state()
    assert st["state"] == "CLI_SUCCEEDED", st.get("error")
    dispatch = json.loads(svc.dispatch_path.read_text(encoding="utf-8"))
    pkg = json.loads((svc.evidence / "prompt_package.json").read_text(encoding="utf-8"))
    prompt_file = svc.evidence / "prompt.md"
    file_sha = hashlib.sha256(prompt_file.read_bytes()).hexdigest()
    assert file_sha == pkg["prompt_sha256"]
    assert dispatch["prompt_sha256"] == pkg["prompt_sha256"]
    assert dispatch["prompt_input_file_sha256"] == file_sha
    assert dispatch["prompt_arg_sha256"] == file_sha
    prompt_arg = [a for a in dispatch["argv"] if len(a) > 1000]
    assert prompt_arg, "compiled prompt must be present verbatim in CLI argv"
    assert hashlib.sha256(prompt_arg[0].encode("utf-8")).hexdigest() == file_sha
    gw_prompt = svc.gw_task.workspace.input_dir / "prompt.md"
    assert hashlib.sha256(gw_prompt.read_bytes()).hexdigest() == file_sha
    ev = json.loads((svc.evidence / "cli" / "cli_evidence.json").read_text(
        encoding="utf-8"))
    assert ev["launched"] is True
    assert ev["prompt_sha256"] == ev["prompt_arg_sha256"] == \
        ev["prompt_input_file_sha256"] == file_sha
    bst = svc.budget.status()
    assert bst["consumed"] == {"llm_requests": 1}
    assert bst["reserved"] == {}
    assert bst["available"] == {"llm_requests": 1, "optimizations": 2,
                                "evaluations": 2}


# --------------------------------------------------------------------------- #
# 2. Worker merit_overrides are validated, passed and echoed (no silent ignore)
# --------------------------------------------------------------------------- #
def test_worker_merit_overrides_validation_and_honored(tmp_path, monkeypatch):
    import tools.agent_candidate_worker as W

    with pytest.raises(W.PlanError):
        W.validate_merit_overrides({"mtf_weight": 101})
    with pytest.raises(W.PlanError):
        W.validate_merit_overrides({"mtf_target": 0.0})
    with pytest.raises(W.PlanError):
        W.validate_merit_overrides({"wd_weight": -1})
    with pytest.raises(W.PlanError):
        W.validate_merit_overrides({"constraint_scale": 0.1})
    with pytest.raises(W.PlanError):
        W.validate_merit_overrides({"unknown_field": 1})
    with pytest.raises(W.PlanError):
        W.validate_merit_overrides({"mtf_weight": float("nan")})
    ok = W.validate_merit_overrides({
        "mtf_weight": 12.5, "mtf_target": 0.6,
        "wd_weight": 7.5, "constraint_scale": 3.0})
    assert ok == {"mtf_weight": 12.5, "mtf_target": 0.6,
                  "wd_weight": 7.5, "constraint_scale": 3.0}

    seed = tmp_path / "seed.zmx"
    seed.write_bytes(b"seed-zmx-bytes")
    spec = {
        "schema": "oda.optimizable_vars/1",
        "system_class": "microscope_objective", "n": 1,
        "variables": [{"id": "S1_R"}],
        "contract_targets": {"system_class": "microscope_objective",
                             "mtf_freq_lp_mm": 20.0, "mtf_min": 0.3,
                             "working_distance_mm": 1.0},
    }
    spec_path = tmp_path / "vars.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    plan = {
        "schema": "oda.agent_design_plan/1",
        "base_seed_sha256": hashlib.sha256(seed.read_bytes()).hexdigest(),
        "action": "optimize", "merit_profile": "microscope_mtf",
        "variables": ["S1_R"], "timeout_seconds": 60,
        "merit_overrides": {"mtf_weight": 12.5, "mtf_target": 0.6,
                            "wd_weight": 7.5, "constraint_scale": 3.0},
        "rationale": "test", "expected_tradeoff": "test", "risks": ["test"],
    }
    plan_path = tmp_path / "candidate_plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    out = tmp_path / "out"
    calls = []

    def fake_run(cmd, cwd, timeout):
        calls.append([str(x) for x in cmd])
        scmd = [str(x) for x in cmd]
        if any(x.endswith("r7_merit_export.py") for x in scmd):
            out_json = Path(scmd[scmd.index("--out-json") + 1])
            out_json.write_text(json.dumps({
                "schema": "oda.merit_profile/1",
                "profile": "microscope_mtf",
                "n_mtft_mtfs": 8,
                "merit_function_sha256": "a" * 64,
                "meta": {
                    "mode": "microscope", "profile": "microscope_mtf",
                    "mtf_freq": 20.0, "mtf_target": 0.6,
                    "mtf_weight": 12.5, "wd_weight": 7.5,
                    "constraint_scale": 3.0, "wd_target": 1.0,
                    "n_constraints_scaled": 42,
                },
            }), encoding="utf-8")
            return {"cmd": scmd, "returncode": 0, "stdout": "", "stderr": ""}
        if any(x.endswith("r4_optimize_worker.py") for x in scmd):
            cand = Path(scmd[scmd.index("--out") + 1])
            cand.write_bytes(b"candidate-zmx-bytes")
            rep_path = Path(scmd[scmd.index("--report") + 1])
            rep_path.write_text(json.dumps({
                "schema": "oda.optimizer_report/1", "status": "SUCCEEDED",
                "run_status": "SUCCESS", "succeeded": True,
                "merit_initial": 100.0, "merit_final": 50.0,
                "variables": {"S1_R": {"before": 1.0, "after": 1.01,
                                       "delta": 0.01}},
                "original_unchanged": True,
            }), encoding="utf-8")
            return {"cmd": scmd, "returncode": 0, "stdout": "", "stderr": ""}
        return {"cmd": scmd, "returncode": 1, "stdout": "", "stderr": "unexpected"}

    monkeypatch.setattr(W, "run", fake_run)
    monkeypatch.setattr(sys, "argv", [
        "agent_candidate_worker.py", "--seed", str(seed), "--plan", str(plan_path),
        "--out-dir", str(out), "--var-spec", str(spec_path),
        "--python", sys.executable, "--timeout", "120"])
    rc = W.main()
    assert rc == 0
    report = json.loads((out / "candidate_report.json").read_text(encoding="utf-8"))
    assert report["status"] == "SUCCEEDED"
    assert report["design_scope"] == "seed_based_optimization"
    assert report["merit_applied"]["metas_verified"] is True
    assert report["merit_applied"]["merit_overrides"] == {
        "mtf_weight": 12.5, "mtf_target": 0.6,
        "wd_weight": 7.5, "constraint_scale": 3.0}
    assert report["applied_plan"]["merit_overrides"] == {
        "mtf_weight": 12.5, "mtf_target": 0.6,
        "wd_weight": 7.5, "constraint_scale": 3.0}
    r7cmd = next(c for c in calls if any(x.endswith("r7_merit_export.py") for x in c))
    for flag, val in (("--mtf-weight", "12.5"), ("--mtf-target", "0.6"),
                      ("--wd-weight", "7.5"), ("--constraint-scale", "3.0")):
        assert r7cmd[r7cmd.index(flag) + 1] == val
    r4cmd = next(c for c in calls if any(x.endswith("r4_optimize_worker.py") for x in c))
    assert r4cmd[r4cmd.index("--variables") + 1] == "S1_R"
    assert r4cmd[r4cmd.index("--mode") + 1] == "optimize"


def test_worker_rejects_r7_silent_override_mismatch(tmp_path, monkeypatch):
    import tools.agent_candidate_worker as W
    seed = tmp_path / "seed.zmx"
    seed.write_bytes(b"seed-zmx")
    spec = {"schema": "oda.optimizable_vars/1",
            "system_class": "microscope_objective", "n": 1,
            "variables": [{"id": "S1_R"}],
            "contract_targets": {"system_class": "microscope_objective"}}
    spec_path = tmp_path / "vars.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    plan = {"schema": "oda.agent_design_plan/1",
            "base_seed_sha256": hashlib.sha256(seed.read_bytes()).hexdigest(),
            "action": "optimize", "merit_profile": "microscope_mtf",
            "variables": ["S1_R"], "merit_overrides": {"mtf_weight": 9.0}}
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    out = tmp_path / "out2"

    def fake_run(cmd, cwd, timeout):
        scmd = [str(x) for x in cmd]
        if any(x.endswith("r7_merit_export.py") for x in scmd):
            out_json = Path(scmd[scmd.index("--out-json") + 1])
            out_json.write_text(json.dumps({
                "meta": {"mtf_weight": 5.0}, "n_mtft_mtfs": 8,
                "merit_function_sha256": "b" * 64}), encoding="utf-8")
            return {"cmd": scmd, "returncode": 0, "stdout": "", "stderr": ""}
        return {"cmd": scmd, "returncode": 1, "stdout": "", "stderr": ""}

    monkeypatch.setattr(W, "run", fake_run)
    monkeypatch.setattr(sys, "argv", [
        "agent_candidate_worker.py", "--seed", str(seed), "--plan", str(plan_path),
        "--out-dir", str(out), "--var-spec", str(spec_path),
        "--python", sys.executable])
    assert W.main() == 1
    report = json.loads((out / "candidate_report.json").read_text(encoding="utf-8"))
    assert report["status"] == "FAILED"
    assert "不一致" in report["error"]


# --------------------------------------------------------------------------- #
# 3. Prompt Compiler integrity against the microscope contract
# --------------------------------------------------------------------------- #
def _prompt_service(tmp_path):
    c = _microscope_contract()
    task = DT.create_design_task(
        tmp_path, contract=c, seed_zmx=MICRO_SEED, seed_bundle=MICRO_BUNDLE,
        task_id="prompt_integrity", allow_target_gap=True,
        budget={"llm_requests": 5, "optimizations": 4, "evaluations": 4})
    project = SimpleNamespace(path=tmp_path, project_id="p321prompt")
    spec = CliSpec(exe=sys.executable, base_args=["-X", "utf8", str(FAKE_CLI)],
                   version="fake-1.0", entry_sha256="f" * 64)
    svc = AutoDesignService(
        None, project, task["task_id"], _Env(), cli_spec=spec,
        require_model_lock=False, host_root=tmp_path / "host",
        candidate_worker=FAKE_WORKER, max_rounds=3)
    return svc


def test_microscope_prompt_preserves_contract_and_excludes_foreign_retrieval(tmp_path):
    svc = _prompt_service(tmp_path)
    built = svc.build_prompt()
    md = built["markdown"]
    pkg = built["package"]
    record = pkg["record"]
    # user-confirmed REV10 values are present verbatim
    for frag in (
        "| 放大率 | -100.0 | × | 用户指定",
        "| 数值孔径 NA | 0.9 |  | 用户指定",
        "| 工作距离 | 1.0 | mm | 用户指定",
        "| 盖玻片厚度 | 0.17 | mm | 用户指定",
        "| 管镜焦距 | 200.0 | mm | 用户指定",
        "| MTF 频率 | 20.0 | lp/mm | 假设",
        "| MTF 下限 | 0.3 |  | 用户指定",
        "| 波段 | 486.1327/546.074/587.5618/656.2725 | nm | 用户指定",
        "Seed-based optimization",
        "merit_overrides",
        "constraint_scale",
    ):
        assert frag in md, f"missing prompt fragment: {frag}"
    low = md.lower()
    for forbidden in (
        "exp_telescope_design_chain",
        "exp_ff35_total_length_relax_tactic",
        "exp_cooke50_baseline_optimized",
        "telescope", "cooke", "ff35", "zebase",
        "15×", "15.0", "160.0", "160 mm", "180 mm", "180.0",
        "exit_pupil", "entrance_pupil", "出瞳", "入瞳",
        "3 mm", "16 mm", "50 lp/mm",
    ):
        assert forbidden.lower() not in low, f"foreign token leaked: {forbidden}"
    retr = record["retrieval"]
    assert "exp_telescope_design_chain" in retr["excluded_experience_ids"]
    assert "exp_ff35_total_length_relax_tactic" in retr["excluded_experience_ids"]
    assert "exp_cooke50_baseline_optimized" in retr["excluded_experience_ids"]
    assert all("exp_telescope" not in x and "cooke" not in str(x).lower()
               for x in retr["entered_prompt_experience_ids"])
    audit = retr["hits_audit"]
    assert audit
    for item in audit:
        assert item["source"] or item["kind"] in ("rule", "aberration")
        assert isinstance(item["relevance"], list)
        assert item["reason"]
        assert "entered_prompt" in item
    excluded_case_audit = [h for h in audit if h["kind"] == "case"
                           and h["id"] in ("case_zebase_0013", "case_zebase_0119")]
    if excluded_case_audit:
        assert all(not h["entered_prompt"] for h in excluded_case_audit)


def test_prompt_compilation_is_deterministic_for_same_contract(tmp_path):
    svc = _prompt_service(tmp_path)
    a = svc.build_prompt()
    b = svc.build_prompt()
    assert a["markdown"] == b["markdown"]
    assert a["package"]["prompt_sha256"] == b["package"]["prompt_sha256"]
    assert hashlib.sha256(a["markdown"].encode("utf-8")).hexdigest() == \
        a["package"]["prompt_sha256"]
    assert a["package"]["record"]["contract_sha256"] == \
        b["package"]["record"]["contract_sha256"]


def test_generate_prompt_bootstraps_knowledge_path_in_fresh_process(tmp_path):
    """GUI/packaged callers may invoke generate_prompt before any parse call."""
    import subprocess
    contract_path = tmp_path / "contract.json"
    contract_path.write_text(json.dumps(_microscope_contract(), ensure_ascii=False),
                             encoding="utf-8")
    code = (
        "import json,sys; from pathlib import Path; "
        f"sys.path.insert(0, {str(ROOT)!r}); "
        "from app import contract_service as CS; "
        f"c=json.loads(Path({str(contract_path)!r}).read_text(encoding='utf-8')); "
        "r=CS.generate_prompt(c,'optimization'); "
        "print(json.dumps({'sha':r['record']['prompt_sha256'],"
        "'has_mtf':'MTF' in r['markdown']}))"
    )
    out = subprocess.run([sys.executable, "-X", "utf8", "-c", code],
                         cwd=str(ROOT), capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    payload = json.loads(out.stdout.strip().splitlines()[-1])
    assert len(payload["sha"]) == 64 and payload["has_mtf"] is True


def test_reconcile_stale_cli_state_backs_up_and_settles_budget(tmp_path, monkeypatch):
    from app import auto_design as AD
    T = "stale_task"
    wf = tmp_path / "Workflows" / T
    wf.mkdir(parents=True)
    limits = {"llm_requests": 2, "optimizations": 2, "evaluations": 2}
    (wf / "task.json").write_text(json.dumps({"task_id": T, "compute_budget": limits}),
                                  encoding="utf-8")
    mgr = BudgetManager(tmp_path, policy={"limits": limits}, task_id=T)
    rid = mgr.reserve("llm_requests", 1, key=f"{T}:r1:llm")
    mgr.mark_launched(rid, pid=999999, detail="stale test")
    state = {"schema": "oda.auto_design/3", "run_id": T, "task_id": T,
             "state": "DISPATCHED", "stage": "CLI", "round": 1,
             "updated_at": "2026-12-15T12:00:00+08:00",
             "cli": {"status": "RUNNING", "pid": 999999, "launched": True},
             "error": {}}
    (wf / "agent_design.json").write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setattr(AD, "_pid_is_zcode_cli", lambda pid: False)
    out = AD.reconcile_stale_state(tmp_path, state)
    assert out["state"] == "FAILED" and out["stage"] == "RECOVERY"
    assert out["cli"]["status"] == "INTERRUPTED_RECOVERED"
    assert "异常中断" in out["error"]["message"]
    assert (wf / "agent_design.before_recovery.json").exists()
    assert out["budget_recovery"]["consumed"] == {"llm_requests": 1}
    bst = mgr.status()
    assert bst["consumed"] == {"llm_requests": 1}
    assert bst["reserved"] == {}
    saved = json.loads((wf / "agent_design.json").read_text(encoding="utf-8"))
    assert saved["state"] == "FAILED" and saved["stage"] == "RECOVERY"
    # already terminal -> no further mutation
    n_events = len(saved["recovery"]["events"])
    again = AD.reconcile_stale_state(tmp_path, saved)
    assert len(again["recovery"]["events"]) == n_events
    # live CLI pid -> untouched
    live = {"schema": "oda.auto_design/3", "run_id": "live", "task_id": "live",
            "state": "DISPATCHED", "stage": "CLI",
            "cli": {"status": "RUNNING", "pid": 12345, "launched": True}}
    monkeypatch.setattr(AD, "_pid_is_zcode_cli", lambda pid: True)
    assert AD.reconcile_stale_state(tmp_path, live) is live
