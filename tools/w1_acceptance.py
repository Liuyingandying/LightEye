# -*- coding: utf-8 -*-
"""W1 真实验收 A-D（无新 LLM、无新优化）。"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app import contract_service  # noqa: E402
from app.agent_gateway import CliSpec, GatewayAgent, STATUS_SUCCEEDED  # noqa: E402
from app.candidate_manager import CandidateManager  # noqa: E402
from app.initial_design import match_cases  # noqa: E402
from app.merit_binding import validate_binding  # noqa: E402
from app.optimization_strategy import SCHEMA  # noqa: E402

W = ROOT / "_work"
ACCEPT = W / "acceptance" / "project"
FAKE = ROOT / "tests" / "fake_zcode_cli.py"


def wait(qapp, task, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if task.final_status not in ("QUEUED", "RUNNING", "CANCEL_REQUESTED"):
            return task.final_status
        time.sleep(0.03)
    return task.final_status


def main() -> int:
    out = {"schema": "oda.w1.acceptance/1", "cases": {}}

    # A) 真实 ZMX：读取上一轮真实验收留下的 candidate/evaluation
    mgr = CandidateManager(ACCEPT)
    best = mgr.best()
    evs = sorted((ACCEPT / "Evaluations").glob("eval_*/evaluation.json"))
    out["cases"]["A_real_zmx"] = {
        "ok": bool(best and evs),
        "candidate_id": best.get("candidate_id") if best else None,
        "candidate_zmx_sha256": best.get("candidate_zmx_sha256") if best else None,
        "evaluation": json.loads(evs[-1].read_text(encoding="utf-8")) if evs else None,
    }

    # B) Contract → Feasibility → Retrieval → Prompt + Initial Design 匹配
    parsed = contract_service.dispatch("parse", {
        "text": "设计一个 50 mm、F/5、全视场 40° 的可见光成像物镜"})
    contract = parsed["contract"]
    review = contract_service.dispatch("review", {"contract": contract})["review"]
    prompt = contract_service.dispatch(
        "prompt", {"contract": contract, "stage": "initial_design"})["prompt"]
    matches = match_cases(contract)
    out["cases"]["B_contract_chain"] = {
        "ok": parsed["ok"] and bool(review) and bool(prompt.get("markdown")),
        "contract_schema": contract.get("schema"),
        "review": {k: review.get(k) for k in ("level", "ok", "reasons") if k in review},
        "prompt_record": {k: (prompt.get("record") or {}).get(k)
                          for k in ("stage", "case_match_status",
                                    "retrieved_case_ids", "prompt_sha256")},
        "initial_design_matches": [{"case_id": c["case_id"], "score": c["match_score"]}
                                   for c in matches[:3]],
        "prompt_markdown_len": len(prompt.get("markdown") or ""),
    }

    # B2) Agent 控制链路：Fake CLI（不冒充真实 LLM）
    qapp = QApplication.instance() or QApplication([])
    proj = W / "acceptance" / "agent_project"
    if (proj / "AgentRuns" / "w1_fake_task").exists():
        out["cases"]["B2_agent_task"] = {"ok": False, "error": "task dir exists"}
    else:
        spec = CliSpec(exe=sys.executable, base_args=["-X", "utf8", str(FAKE)],
                       version="fake-1.0", entry_sha256="f" * 64)
        gw = GatewayAgent(spec)
        task = gw.start_task(proj, "W1_Acceptance", "ok", mode="plan",
                             timeout_seconds=30, task_id="w1_fake_task")
        status = wait(qapp, task)
        data = json.loads((task.workspace.root / "task.json").read_text(encoding="utf-8"))
        out["cases"]["B2_agent_task"] = {
            "ok": status == STATUS_SUCCEEDED,
            "status": status,
            "execution_level": data.get("execution_level"),
            "disallowed_tools": data.get("disallowed_tools"),
            "fake_cli": True,
        }

    # C) Candidate 管理：派生 → 拒绝；回退保持已接受父版本
    child = mgr.derive(best["candidate_id"], best["candidate_zmx"],
                       reason="W1 acceptance C derive")
    rejected = mgr.reject(child["candidate_id"], "acceptance reject")
    rollback = mgr.rollback(child["candidate_id"], "acceptance rollback")
    out["cases"]["C_candidate_management"] = {
        "ok": (rejected["decision"] == "REJECTED"
               and mgr.best().get("candidate_id") == best["candidate_id"]),
        "derived": child["candidate_id"],
        "lineage": child.get("lineage"),
        "rejected": rejected["decision"],
        "rollback": rollback.get("decision"),
        "best_after": mgr.best().get("candidate_id"),
        "sha_equal_parent": child["candidate_zmx_sha256"] == best["candidate_zmx_sha256"],
    }

    # D) Supervisor/Merit Binding：用 R7 真实导出做只读校验
    r7 = ROOT.parent / "phase4_r7_calibration" / "docs" / "evidence" / "P4_R7" / "merit_profiles"
    spec = json.loads((r7 / "iter3_rms_priority.json").read_text(encoding="utf-8"))
    strategy = {"schema": SCHEMA, "strategy_type": "local_optimization",
                "objective": "rms_worst_field", "merit_profile": "rms_priority",
                "variable_set": ["S1_R", "S2_R"], "reason": "W1 acceptance",
                "expected_tradeoff": "n/a", "stop_condition": "n/a"}
    binding = validate_binding(strategy, spec)
    mismatch = {"schema": SCHEMA, "strategy_type": "local_optimization",
                "objective": "mtf_worst_field", "merit_profile": "balance",
                "variable_set": ["S1_R"], "reason": "mismatch",
                "expected_tradeoff": "n/a", "stop_condition": "n/a"}
    try:
        validate_binding(mismatch, spec)
        rejected_mismatch = False
    except Exception:
        rejected_mismatch = True
    out["cases"]["D_supervisor_binding"] = {
        "ok": binding.get("execution_verified") and rejected_mismatch,
        "binding": binding,
        "mismatch_rejected": rejected_mismatch,
        "new_optimization": False,
    }

    (W / "w1_acceptance.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v.get("ok") for k, v in out["cases"].items()},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
