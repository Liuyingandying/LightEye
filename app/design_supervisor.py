# -*- coding: utf-8 -*-
"""Single-round Supervisor: evidence → ACCEPT / REJECT / CONTINUE / STOP.

The supervisor never learns "the Agent said it succeeded".  It only reads:

  * the task's Design Contract (acceptance authority),
  * the candidate evaluation record produced by the independent Zemax ingest,
  * the seed report (hash + measured seed) and the candidate worker report.

Two statuses are kept strictly separate, because they answer different
questions:

  WORKFLOW_PASS     the execution chain really completed (CLI → plan → worker
                    → new ZMX → independent Zemax measurement → evaluation);
  DESIGN_PASS       the candidate satisfies the *stated* contract checks.

A candidate can have WORKFLOW_PASS with DESIGN_REJECTED — that is a real,
honest outcome of a working loop.  ``UNVERIFIED`` items are never promoted to
a pass.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

SCHEMA = "oda.design_decision/1"
ACTION_ACCEPT = "ACCEPT"
ACTION_REJECT = "REJECT"
ACTION_CONTINUE = "CONTINUE"
ACTION_STOP = "STOP"
ACTIONS = (ACTION_ACCEPT, ACTION_REJECT, ACTION_CONTINUE, ACTION_STOP)

WORKFLOW_PASS = "WORKFLOW_PASS"
WORKFLOW_FAIL = "WORKFLOW_FAIL"
DESIGN_PASS = "DESIGN_PASS"
DESIGN_REJECTED = "DESIGN_REJECTED"
DESIGN_UNVERIFIED = "DESIGN_UNVERIFIED"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sha(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _metric(unified: dict, key: str):
    cell = (unified.get("metrics") or {}).get(key) or {}
    return cell.get("value"), cell.get("status")


def decide(*, run_id: str, task_id: str, candidate_id: str,
           contract: dict, evaluation: dict | None, seed: dict,
           candidate: dict, evaluation_error: str = "",
           budget_remaining: int = 0) -> dict:
    """Produce the decision document.  Pure function (no I/O, no mutation)."""
    seed_sha = str(seed.get("sha256") or "")
    cand_sha = str(candidate.get("sha256") or "")
    doc = {
        "schema": SCHEMA, "run_id": run_id, "task_id": task_id,
        "candidate_id": candidate_id,
        "seed_sha256": seed_sha, "candidate_sha256": cand_sha,
        "contract_rev": int((contract or {}).get("version") or 0),
        "contract_sha256": (evaluation or {}).get("contract_sha256", ""),
        "workflow_status": WORKFLOW_FAIL,
        "design_status": DESIGN_UNVERIFIED,
        "action": ACTION_STOP,
        "reasons": [], "unverified_items": [], "measured": {},
        "changed_variables": (candidate.get("changed_variables") or {}),
        "acceptance_basis": [], "quality_claim": "NOT_CLAIMED",
        "next_round_recommended": False,
        "decided_at": _now(),
    }
    reasons = doc["reasons"]

    # ---- 1. workflow evidence gate ------------------------------------- #
    if evaluation_error:
        reasons.append(f"评价失败：{evaluation_error}")
        return doc
    if not isinstance(evaluation, dict) or not evaluation:
        reasons.append("没有独立评价记录：执行链未完成")
        return doc
    unified = evaluation.get("unified") or {}
    source_sha = str(evaluation.get("source_zmx_sha256") or "")
    bundle = str(evaluation.get("bundle") or "")
    if not source_sha:
        reasons.append("评价记录缺少 source_zmx_sha256，无法证明模型身份")
        return doc
    if cand_sha and source_sha != cand_sha:
        reasons.append(f"评价模型哈希 {source_sha[:12]} 与候选 {cand_sha[:12]} 不一致")
        return doc
    if not bundle or not Path(bundle).exists():
        reasons.append("评价没有独立的 Zemax 采集包（bundle 缺失）")
        return doc
    if not unified:
        reasons.append("评价记录没有统一指标（unified 缺失）")
        return doc
    if not cand_sha or cand_sha == seed_sha:
        reasons.append("候选与 Seed 字节相同：拒绝把复制件当作新候选")
        return doc
    if not doc["changed_variables"]:
        reasons.append("Worker 报告没有任何变量变化：候选无设计增量")
        return doc
    doc["workflow_status"] = WORKFLOW_PASS
    doc["evaluation_id"] = evaluation.get("evaluation_id", "")
    doc["zemax_version"] = evaluation.get("zemax_version", "")

    # ---- 2. contract gate ---------------------------------------------- #
    hard = unified.get("hard_constraints") or {}
    checks = hard.get("checks") or []
    status = str(hard.get("status") or unified.get("overall_status") or "UNVERIFIED")
    doc["contract_status"] = status
    for c in checks:
        row = {"key": c.get("key"), "label": c.get("label"),
               "measured": c.get("measured"), "target": c.get("target"),
               "unit": c.get("unit"), "status": c.get("status")}
        doc["acceptance_basis"].append(row)
        if c.get("status") == "UNVERIFIED":
            doc["unverified_items"].append(f"{c.get('label') or c.get('key')}："
                                           f"{c.get('detail') or '未验证'}")
    if not checks:
        reasons.append("合同没有任何可机检项：不能给出设计结论")
        doc["next_round_recommended"] = budget_remaining > 0
        return doc

    # measured values that matter, from the independent Zemax measurement
    for key in ("efl_mm", "f_number", "na", "magnification",
                "working_distance_mm", "mtf_at_req_T_worst",
                "mtf_at_req_freq_lpmm", "rms_worst_um", "mtf50_T_worst",
                "distortion_pct"):
        value, st = _metric(unified, key)
        doc["measured"][key] = {"value": value, "status": st}
    doc["comparison_to_seed"] = _compare_seed(doc["measured"],
                                              seed.get("measured") or {})
    if _has_quality_criterion(contract):
        doc["quality_claim"] = "CONTRACT_DEFINED"
    else:
        reasons.append("合同未设定像质（Spot/MTF）验收目标：本决策不声称像质达标")

    if status == "PASS":
        doc["design_status"] = DESIGN_PASS
        doc["action"] = ACTION_ACCEPT
        reasons.insert(0, "所有合同检查项均有独立实测并全部通过")
    elif status == "FAIL":
        doc["design_status"] = DESIGN_REJECTED
        doc["action"] = ACTION_REJECT
        blocking = [c for c in checks if c.get("status") == "FAIL"]
        reasons.insert(0, "合同检查未通过：" + "；".join(
            f"{c.get('label') or c.get('key')} {c.get('measured')} -> "
            f"{c.get('target')}（{c.get('detail') or ''}）" for c in blocking))
        doc["next_round_recommended"] = budget_remaining > 0
    else:
        doc["design_status"] = DESIGN_UNVERIFIED
        doc["action"] = ACTION_CONTINUE if budget_remaining > 0 else ACTION_REJECT
        reasons.insert(0, "合同检查存在无法核验项：不得当作通过")
        doc["next_round_recommended"] = budget_remaining > 0
    return doc


def _has_quality_criterion(contract: dict) -> bool:
    keys = {"spot_rms_max_um", "mtf_min", "distortion_max_pct"}
    if any(((contract or {}).get("parameters") or {}).get(k) for k in keys):
        return True
    for c in ((contract or {}).get("acceptance") or {}).get("criteria") or []:
        if isinstance(c, dict) and str(c.get("metric") or "") in (
                "spot", "rms", "spot_rms_max_um", "mtf", "mtf_min",
                "distortion", "distortion_max_pct"):
            return True
    return False


def _compare_seed(measured: dict, seed_measured: dict) -> dict:
    """Relationship to the seed, reported as evidence — never as acceptance."""
    base = {"rms_worst_um": "spot_worst_rms_um",
            "mtf50_T_worst": "mtf_50_T_worst",
            "mtf_at_req_T_worst": "mtf_at_req_T_worst",
            "working_distance_mm": "working_distance_mm",
            "efl_mm": "efl_mm", "f_number": "working_fno"}
    out = {}
    for key, seed_key in base.items():
        cur = (measured.get(key) or {}).get("value")
        old = seed_measured.get(seed_key)
        if key == "mtf_at_req_T_worst" and cur is None and old is None:
            continue
        if cur is None or old is None:
            out[key] = {"seed": old, "candidate": cur, "delta_pct": None,
                        "verdict": "MISSING"}
            continue
        try:
            delta = (float(cur) - float(old)) / abs(float(old)) * 100 if float(old) else None
        except (TypeError, ValueError):
            delta = None
        out[key] = {"seed": old, "candidate": cur, "delta_pct": delta,
                    "verdict": ("MISSING" if delta is None else
                                "UNCHANGED" if abs(delta) < 1e-6 else
                                "LOWER" if delta < 0 else "HIGHER")}
    return out


def write_decision(task_root: str | Path, doc: dict) -> Path:
    from .design_task import atomic_json
    root = Path(task_root)
    root.mkdir(parents=True, exist_ok=True)
    path = root / "decision.json"
    atomic_json(path, doc)
    return path


def seed_measured_from_bundle(bundle: str | Path,
                              mtf_freq: float | None = None) -> dict:
    """Seed baseline metrics used only for the comparison block."""
    from .zemax_metrics import zemax_from_bundle
    z = zemax_from_bundle(bundle, mtf_freq_lp_mm=mtf_freq)
    return {"efl_mm": z.get("efl_mm"), "working_fno": z.get("working_fno"),
            "na": z.get("na"), "magnification": z.get("magnification"),
            "working_distance_mm": z.get("working_distance_mm"),
            "spot_worst_rms_um": z.get("rms_worst_um"),
            "mtf_50_T_worst": z.get("mtf50_T_worst"),
            "mtf_at_req_T_worst": z.get("mtf_at_req_T_worst"),
            "mtf_at_req_freq_lpmm": z.get("mtf_at_req_freq_lpmm"),
            "distortion_pct": z.get("distortion_pct"),
            "n_elements": z.get("n_elements"),
            "total_track_mm": z.get("total_track_mm"),
            "sha256": z.get("source_sha256")}
