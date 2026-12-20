# -*- coding: utf-8 -*-
"""Phase 3.2: microscope workflow acceptance (offline, zero-cost tests).

Real OpticStudio/CLI runs are explicit opt-in tools; these tests use the
existing fake CLI/worker and an injected evaluation record so they never
spawn a model or Zemax.  They verify microscope contract checks, seed gate,
variable whitelist, multi-round lineage, pause/resume and final artifacts.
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
from app import design_contract as DC  # noqa: E402
from app import design_task as DT  # noqa: E402
from app import evaluation_contract as EC  # noqa: E402
from app import zemax_metrics as ZM  # noqa: E402
from app.agent_gateway import CliSpec  # noqa: E402
from app.auto_design import AutoDesignService  # noqa: E402
from app.candidate_manager import CandidateManager  # noqa: E402

MICRO_BUNDLE = ROOT / "tests/fixtures/microscope_100x"
MICRO_SEED = MICRO_BUNDLE / "model.zmx"
COOKE_SEED = ROOT / "resources/sample_data/cooke_triplet/versions/20261104_214644_optimized/model.zmx"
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


def microscope_contract() -> dict:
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


def test_microscope_parse_marks_sources_and_derives_efl():
    raw = CS.dispatch("parse", {"text": (
        "设计一个 100× 干式显微物镜，NA 0.9，工作距离 1 mm，"
        "盖玻片 0.17 mm，管镜焦距 200 mm，MTF 不低于 0.30，"
        "波长 486.1327 / 546.074 / 587.5618 / 656.2725 nm")})["contract"]
    assert raw["parameters"]["mtf_freq_lp_mm"]["source"] == "assumed"
    assert raw["parameters"]["mtf_freq_lp_mm"]["confirmed"] is False
    assert any("20 lp/mm" in a.get("value", "") for a in raw.get("assumptions", []))
    c = microscope_contract()
    p = c["parameters"]
    assert p["magnification"]["value"] == pytest.approx(-100.0)
    assert p["magnification"]["source"] == "user_specified"
    assert p["na"]["value"] == pytest.approx(0.9)
    assert p["na"]["source"] == "user_specified"
    assert p["working_distance_mm"]["value"] == pytest.approx(1.0)
    assert p["working_distance_mm"]["source"] == "user_specified"
    assert p["cover_glass_mm"]["value"] == pytest.approx(0.17)
    assert p["cover_glass_mm"]["source"] == "user_specified"
    assert p["tube_lens_focal_mm"]["value"] == pytest.approx(200.0)
    assert p["mtf_min"]["value"] == pytest.approx(0.3)
    assert p["mtf_freq_lp_mm"]["value"] == pytest.approx(20.0)
    assert p["mtf_freq_lp_mm"]["source"] == "assumed"
    assert p["mtf_freq_lp_mm"]["confirmed"] is True
    assert p["wavelengths_nm"]["value"] == [486.1327, 546.074, 587.5618, 656.2725]
    assert p["wavelengths_nm"]["source"] == "user_specified"
    assert p["wavelengths_nm"]["confirmed"] is True
    # Derived EFL from tube/|mag| is not an acceptance target.
    assert p["efl_mm"]["value"] == pytest.approx(2.0)
    assert p["efl_mm"]["source"] == "derived"
    assert not c["pending"]


def test_microscope_fixture_metrics_and_contract_checks():
    c = microscope_contract()
    z = ZM.zemax_from_bundle(MICRO_BUNDLE, mtf_freq_lp_mm=20.0, contract=c)
    assert z["n_surfaces"] == 24
    assert z["n_elements"] == 13  # 12 lens glasses + cover glass (synthetic fixture)
    assert z["working_distance_mm"] == pytest.approx(0.261042, abs=1e-5)
    assert z["tube_lens_focal_mm"] == pytest.approx(200.0)
    assert z["cover_glass_mm"] == pytest.approx(0.17)
    assert z["magnification"] == pytest.approx(-100.0, rel=1e-5)
    ext = EC.contract_checks(c, z)
    checks = {x["key"]: x for x in ext["checks"]}
    assert checks["na"]["status"] == "PASS"
    assert checks["magnification"]["status"] == "PASS"  # |PMAG| with inversion note
    assert checks["magnification"]["detail"].strip()
    assert checks["cover_glass_mm"]["status"] == "PASS"
    assert checks["tube_lens_focal_mm"]["status"] == "PASS"
    assert checks["working_distance_mm"]["status"] == "FAIL"
    assert checks["working_distance_mm"]["measured"] == pytest.approx(0.261042)
    assert checks["mtf_min"]["status"] == "FAIL"
    assert checks["mtf_min"]["measured"] == pytest.approx(z["mtf_at_req_T_worst"])
    assert ext["status"] == "FAIL"


def test_seed_target_gap_is_allowed_only_explicitly(tmp_path):
    c = microscope_contract()
    with pytest.raises(DT.TaskError, match="不一致"):
        DT.create_design_task(tmp_path, contract=c, seed_zmx=MICRO_SEED,
                              seed_bundle=MICRO_BUNDLE, task_id="gap-blocked")
    task = DT.create_design_task(
        tmp_path, contract=c, seed_zmx=MICRO_SEED, seed_bundle=MICRO_BUNDLE,
        task_id="gap-allowed", allow_target_gap=True,
        budget={"llm_requests": 3, "optimizations": 3, "evaluations": 3})
    assert task["seed_check"]["status"] == "FAIL"
    assert task["seed_check"]["gate"] == "TARGET_GAP_ALLOWED"
    assert set(task["seed_check"]["target_gap"]) == {"mtf_min", "working_distance_mm"}
    assert task["optimizable"]["n"] > 20
    var_ids = {v["id"] for v in task["optimizable"]["variables"]}
    assert "S1_T" not in var_ids, "cover glass thickness must stay fixed"
    assert "S2_T" in var_ids, "cover->L1 air gap is the working-distance variable"
    assert task["compute_budget"] == {"llm_requests": 3, "optimizations": 3,
                                     "evaluations": 3}


def test_microscope_mtf_cross_engine_metric_records_settings():
    c = microscope_contract()
    z = ZM.zemax_from_bundle(MICRO_BUNDLE, mtf_freq_lp_mm=20.0, contract=c)
    opti = {
        "paraxial_metrics": {"efl_mm": z["efl_mm"], "working_fno": 2.8},
        "spot_metrics": {"per_field": [{"rms_um_poly": z["rms_worst_um"]}]},
        "mtf_metrics": {
            "mtf_freq_lpmm": 20.0,
            "fft_mtf": {"worst_T": 0.19, "num_rays": 128},
            "fft_mtf_poly": {"worst_T": z["mtf_at_req_T_worst"] * 1.02,
                             "num_rays": 128},
        },
        "wavefront_metrics": {"opd_rms_waves": 0.04},
        "psf_metrics": {"strehl_ratio": 0.98},
        "distortion_metrics": {"max_pct": 0.04},
    }
    d = EC.build_unified("a" * 64, z, opti, contract=c)
    m = d["metrics"]["mtf_at_req_T_worst"]
    assert m["status"] == "VERIFIED"
    assert m["frequency_lp_mm"] == pytest.approx(20.0)
    assert m["settings"]["zemax"]["sample_size"] == "S_256x256"
    assert m["settings"]["optiland"]["num_rays"] == 128
    assert "mtf_at_req_T_worst" in d["metrics"]
    assert d["metrics"]["working_distance_mm"]["value"] == pytest.approx(0.261042)


_EVAL_SEQ = {"n": 0}


def _fake_eval(status, passed, metrics=None):
    def runner(zmx, cid, cancel):
        _EVAL_SEQ["n"] += 1
        n = _EVAL_SEQ["n"]
        digest = hashlib.sha256(Path(zmx).read_bytes()).hexdigest()
        contract = DT.cooke_contract()
        sha = DC.contract_sha256(contract)
        return {
            "schema": "oda.evaluation_record/1",
            "evaluation_id": f"eval_fake_{cid}_{n}",
            "candidate_id": cid, "source_zmx": str(zmx),
            "source_zmx_sha256": digest, "contract_rev": contract.get("version", 0),
            "contract_sha256": sha,
            "bundle": str(COOKE_SEED.parent),
            "unified": {
                "verdict": "EVALUATED", "overall_status": status,
                "mtf_status": "INCOMPARABLE",
                "hard_constraints": {
                    "passed": passed, "status": status,
                    "checks": [{"key": "efl_mm", "label": "EFL", "measured": 50.0,
                                "target": 50.0, "unit": "mm", "status": status}],
                    "contract_sha256": sha, "contract_rev": contract.get("version", 0),
                },
                "metrics": metrics or {
                    "rms_worst_um": {"value": 10.0 + n, "status": "VERIFIED"},
                    "mtf50_T_worst": {"value": 0.2, "status": "INCOMPARABLE"},
                    "distortion_pct": {"value": 0.1, "status": "VERIFIED"},
                },
            },
        }
    return runner


def _service(tmp_path, *, max_rounds=1, budget=None, runner=None, name="task"):
    task = DT.create_design_task(
        tmp_path, contract=DT.cooke_contract(), seed_zmx=COOKE_SEED,
        seed_bundle=COOKE_SEED.parent, task_id=name,
        budget=budget or {"llm_requests": 1, "optimizations": 1, "evaluations": 1})
    project = SimpleNamespace(path=tmp_path, project_id="p32test")
    spec = CliSpec(exe=sys.executable,
                   base_args=["-X", "utf8", str(FAKE_CLI)],
                   version="fake-1.0", entry_sha256="f" * 64)
    svc = AutoDesignService(
        None, project, task["task_id"], _Env(), cli_spec=spec,
        require_model_lock=False, host_root=tmp_path / "host",
        candidate_worker=FAKE_WORKER,
        evaluation_runner=runner or _fake_eval("PASS", True),
        max_rounds=max_rounds)
    return svc, task


def _wait(svc, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        QApplication.instance().processEvents()
        if svc.state.get("state") in ("DECIDED", "FAILED", "CANCELLED", "PAUSED"):
            return svc.state.get("state")
        time.sleep(0.03)
    return svc.state.get("state")


def test_multi_round_continues_after_reject_and_accepts_second_candidate(tmp_path, qapp):
    calls = {"n": 0}

    def runner(zmx, cid, cancel):
        calls["n"] += 1
        if calls["n"] == 1:
            return _fake_eval("FAIL", False)(zmx, cid, cancel)
        return _fake_eval("PASS", True)(zmx, cid, cancel)

    svc, task = _service(tmp_path, max_rounds=2, runner=runner, name="multi",
                         budget={"llm_requests": 2, "optimizations": 2,
                                 "evaluations": 2})
    svc.start()
    assert _wait(svc) == "DECIDED"
    st = svc.get_state()
    assert len(st["rounds"]) == 2
    assert st["rounds"][0]["decision_action"] == "REJECT"
    assert st["rounds"][1]["decision_action"] == "ACCEPT"
    assert st["rounds"][1]["parent_candidate_id"] == st["rounds"][0]["candidate_id"]
    mgr = CandidateManager(tmp_path)
    c1 = mgr.get(st["rounds"][0]["candidate_id"])
    c2 = mgr.get(st["rounds"][1]["candidate_id"])
    assert c2["lineage"] == c1["lineage"] + [c1["candidate_id"]]
    assert c2["status"] == "ACCEPTED"
    assert st["best_candidate"]["round"] == 2
    root = tmp_path / "Workflows" / task["task_id"]
    assert (root / "artifacts" / "round_1" / "generated_candidate.zmx").exists()
    assert (root / "artifacts" / "round_2" / "generated_candidate.zmx").exists()
    manifest = json.loads((root / "artifacts" / "artifact_manifest.json").read_text(encoding="utf-8"))
    assert manifest["schema"] == "oda.artifact_manifest/2"
    best = json.loads((root / "artifacts" / "best_feasible.json").read_text(encoding="utf-8"))
    assert best["selection"] == "candidate"
    assert best["best_evaluated_candidate"]["round"] == 2
    assert (root / "artifacts" / "generated_candidate.zmx").exists()
    assert st["budget"]["consumed"]["evaluations"] == 2


def test_pause_at_round_boundary_and_resume_finishes(tmp_path, qapp):
    calls = {"n": 0}

    def runner(zmx, cid, cancel):
        calls["n"] += 1
        if calls["n"] == 1:
            return _fake_eval("FAIL", False)(zmx, cid, cancel)
        return _fake_eval("PASS", True)(zmx, cid, cancel)

    svc, _ = _service(tmp_path, max_rounds=2, runner=runner, name="pause",
                      budget={"llm_requests": 2, "optimizations": 2,
                              "evaluations": 2})
    assert svc.pause() is True
    svc.start()
    assert _wait(svc) == "PAUSED"
    assert svc.get_state()["can_resume"] is True
    assert svc.get_state()["round"] == 1
    assert svc.resume() is True
    assert _wait(svc) == "DECIDED"
    st = svc.get_state()
    assert st["round"] == 2
    assert st["rounds"][1]["decision_action"] == "ACCEPT"


def test_microscope_prompt_contains_required_engineering_context(tmp_path):
    c = microscope_contract()
    task = DT.create_design_task(
        tmp_path, contract=c, seed_zmx=MICRO_SEED, seed_bundle=MICRO_BUNDLE,
        task_id="prompt-ctx", allow_target_gap=True,
        budget={"llm_requests": 3, "optimizations": 3, "evaluations": 3})
    project = SimpleNamespace(path=tmp_path, project_id="p32prompt")
    spec = CliSpec(exe=sys.executable, base_args=["-X", "utf8", str(FAKE_CLI)],
                   version="fake-1.0", entry_sha256="f" * 64)
    svc = AutoDesignService(None, project, task["task_id"], _Env(), cli_spec=spec,
                            require_model_lock=False, host_root=tmp_path / "host",
                            candidate_worker=FAKE_WORKER, max_rounds=3)
    md = svc.build_prompt()["markdown"]
    for heading in ("初始系统与结构", "初始处方", "材料与结构约束",
                    "像质评价与验收口径", "优化目标与优先级",
                    "计算预算与执行限制", "交付要求"):
        assert heading in md
    assert "K-LAFK58" in md and "N-BK7" in md
    assert "盖玻片厚度固定为合同值 0.17 mm" in md
    assert "S3_R" in md and "S20_T" in md
    assert "约束不可覆盖" in md
    assert "约束冲突" not in md  # working distance is not Gaussian object distance


def test_cancel_running_cli_marks_cancelled_and_cleans_process(tmp_path, qapp, monkeypatch):
    monkeypatch.setenv("FAKE_P3_SLEEP", "30")
    svc, task = _service(tmp_path, name="cancel", max_rounds=2,
                         budget={"llm_requests": 2, "optimizations": 2,
                                 "evaluations": 2})
    svc.start()
    deadline = time.time() + 10
    while time.time() < deadline:
        QApplication.instance().processEvents()
        if svc.gateway and svc.gw_task and svc.gw_task.final_status not in (
                "QUEUED", "RUNNING"):
            break
        if svc.state.get("state") in ("DISPATCHED", "CLI_RUNNING") and svc.gw_task:
            break
        time.sleep(0.03)
    assert svc.state.get("state") in ("DISPATCHED", "CLI_RUNNING")
    assert svc.gw_task is not None and svc.gw_task.final_status == "RUNNING"
    assert svc.cancel() is True
    assert _wait(svc, seconds=10) == "CANCELLED"
    # let the gateway finish its asynchronous process-tree cleanup
    end = time.time() + 10
    while time.time() < end:
        QApplication.instance().processEvents()
        if svc.gw_task.final_status in ("CANCELLED", "FAILED", "TIMED_OUT",
                                        "INTERRUPTED", "SUCCEEDED"):
            break
        time.sleep(0.03)
    st = svc.get_state()
    assert st["state"] == "CANCELLED"
    assert not st.get("candidate", {}).get("candidate_id")
    assert st["can_resume"] is False
    pid = int((st.get("cli") or {}).get("pid") or 0)
    if pid:
        try:
            import psutil
            end = time.time() + 5
            while time.time() < end and psutil.pid_exists(pid):
                QApplication.instance().processEvents()
                time.sleep(0.05)
            gone = not psutil.pid_exists(pid)
        except Exception:
            gone = True
        assert gone
