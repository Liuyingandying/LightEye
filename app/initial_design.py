# -*- coding: utf-8 -*-
"""W1 最小 Initial Design：经典结构/案例选择 → 真实初始候选。

不生成虚假处方：只从知识库中**有真实 ZMX 且哈希可核验**的案例复制，
由 Candidate Manager 建立血缘；无法匹配时返回空列表，由用户选择。
"""
from __future__ import annotations

from pathlib import Path

from resources.copilot.knowledge import records

from .candidate_manager import CandidateManager, CandidateError
from . import design_contract as DC

KB_CASES = Path(__file__).resolve().parent.parent / "resources" / "copilot" / "knowledge" / "kb" / "cases"


def available_cases() -> list[dict]:
    out = []
    cases, _ = records.load_corpus(KB_CASES.parent)
    for d in cases:
        if d.get("corrupt"):
            continue
        ref = Path(str(d.get("prescription_ref") or ""))
        valid = False
        reason = "仅来源索引，缺少处方或文件校验失败"
        if ref.is_absolute() and ref.suffix.lower() == ".zmx" and d.get("model_hash"):
            try:
                records.validate_case(d)
            except (ValueError, OSError) as exc:
                reason = str(exc)
            else:
                valid = True
                reason = ""
        out.append({
            "case_id": d.get("case_id"), "title": d.get("title"),
            "system_class": d.get("system_class"),
            "conditions": d.get("optical_conditions") or {},
            "validation": d.get("validation") or {},
            "verification": d.get("verification") or {},
            "model_hash": d.get("model_hash"),
            "prescription_ref": str(ref) if valid else "",
            "available": valid,
            "reason": reason,
        })
    return out


def match_cases(contract: dict) -> list[dict]:
    """按系统类别/EFL/F# 做保守匹配；只返回 available 的真实案例。"""
    structured = ((contract or {}).get("parameters")
                  or (contract or {}).get("structured") or {})

    def _val(key):
        raw = structured.get(key)
        return raw.get("value") if isinstance(raw, dict) else raw

    efl = _val("efl_mm")
    fno = _val("f_number")
    out = []
    for c in available_cases():
        if not c["available"] or c["verification"] not in ("traced", "engineering_reviewed"):
            continue
        if (contract or {}).get("system_class") not in (None, "", "unknown", c["system_class"]):
            continue
        cond = c["conditions"]
        score = 0
        if efl and cond.get("efl_mm"):
            rel = abs(float(cond["efl_mm"]) - float(efl)) / max(abs(float(efl)), 1e-9)
            if rel <= 0.1:
                score += 2
        if fno and cond.get("working_fno"):
            rel = abs(float(cond["working_fno"]) - float(fno)) / max(abs(float(fno)), 1e-9)
            if rel <= 0.1:
                score += 1
        if score:
            out.append({**c, "match_score": score})
    return sorted(out, key=lambda x: (
        -x["match_score"], x["conditions"].get("spot_worst_rms_um") is None,
        x["conditions"].get("spot_worst_rms_um") or 0.0, x["case_id"]))


def create_initial_candidate(project_dir: str | Path, case_id: str,
                             reason: str = "", contract: dict | None = None) -> dict:
    case = next((c for c in available_cases() if c["case_id"] == case_id), None)
    if not case:
        raise CandidateError(f"未知案例：{case_id}")
    if not case["available"]:
        raise CandidateError(f"案例不可用：{case['reason']}")
    check = {}
    if contract:
        from .contract_seed_check import check_contract_seed
        check = check_contract_seed(contract, case.get("conditions") or {},
                                    str(case.get("system_class") or ""))
        if check["status"] == "FAIL":
            raise CandidateError("Seed 与 Design Contract 不一致：" + check["reason"])
    mgr = CandidateManager(project_dir)
    return mgr.create_from_zmx(
        case["prescription_ref"], method="initial_design_case",
        reason=reason or f"初始结构来自知识案例 {case_id}（{case['title']}）",
        contract=contract, seed_contract_check=check, seed_case_id=case_id)


def revalidate_seed_contract(project_dir: str | Path, contract: dict | None) -> dict:
    """Re-run Seed↔contract checks for candidates created from a KB case.

    Only metadata is written; the candidate's evaluation/contract binding and
    lifecycle status are untouched.  This makes a newly created or revised
    contract visible without silently re-accepting an old evaluation.
    """
    from .contract_seed_check import check_contract_seed
    cases = {c["case_id"]: c for c in available_cases()}
    mgr = CandidateManager(project_dir)
    checked = []
    for rec in mgr.list():
        if rec.get("status") in ("REJECTED", "ROLLED_BACK"):
            continue
        case_id = str(rec.get("seed_case_id") or "")
        case = cases.get(case_id)
        if not case or not contract:
            continue
        check = check_contract_seed(contract, case.get("conditions") or {},
                                    str(case.get("system_class") or ""))
        mgr.link_seed_check(rec["candidate_id"], check, contract)
        checked.append({"candidate_id": rec["candidate_id"],
                        "case_id": case_id, "status": check.get("status"),
                        "reason": check.get("reason", "")})
    return {"checked": len(checked), "items": checked,
            "contract_rev": int((contract or {}).get("version") or 0),
            "contract_sha256": DC.contract_sha256(contract) if contract else ""}
