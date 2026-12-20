# -*- coding: utf-8 -*-
"""W1 Candidate Manager：真实 ZMX 候选的生命周期与血缘。

存储（项目内）：
  Candidates/<candidate_id>.json   元数据（不可覆盖）
  Candidates/<candidate_id>.zmx    候选处方（唯一副本）
  Candidates/best.json             当前接受版本指针（可回退）
"""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path

from . import design_contract as DC

SCHEMA = "oda.candidate/1"
STATUSES = ("CANDIDATE", "ACCEPTED", "REJECTED", "ROLLED_BACK")


class CandidateError(RuntimeError):
    pass


def _sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class CandidateManager:
    def __init__(self, project_dir: str | Path):
        self.project_dir = Path(project_dir).resolve()
        self.root = self.project_dir / "Candidates"
        self.root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ #
    def _path(self, cid: str) -> Path:
        return self.root / f"{cid}.json"

    def _zmx(self, cid: str) -> Path:
        return self.root / f"{cid}.zmx"

    def _load(self, cid: str) -> dict:
        p = self._path(cid)
        if not p.exists():
            raise CandidateError(f"候选不存在：{cid}")
        return json.loads(p.read_text(encoding="utf-8"))

    def _write(self, record: dict, *, refuse_existing: bool = False) -> None:
        p = self._path(record["candidate_id"])
        if refuse_existing and p.exists():
            raise CandidateError(f"候选记录已存在（不可覆盖）：{p}")
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(p)

    def _save(self, record: dict) -> None:
        self._write(record, refuse_existing=True)

    # ------------------------------------------------------------------ #
    def create_from_zmx(self, source_zmx: str | Path, *, method: str,
                        reason: str = "", source_candidate_id: str = "",
                        strategy_id: str = "", optimization_run_id: str = "",
                        task_id: str = "", contract: dict | None = None,
                        seed_contract_check: dict | None = None,
                        seed_case_id: str = "") -> dict:
        src = Path(source_zmx)
        if not src.exists():
            raise CandidateError(f"源 ZMX 不存在：{src}")
        digest = _sha(src)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        cid = f"cand_{stamp}_{digest[:8]}"
        n = 1
        while self._path(cid).exists() or self._zmx(cid).exists():
            n += 1
            cid = f"cand_{stamp}_{digest[:8]}_{n}"
        dst = self._zmx(cid)
        shutil.copy2(src, dst)
        if _sha(dst) != digest:
            raise CandidateError("候选副本 SHA256 校验失败")
        lineage = []
        if source_candidate_id:
            parent = self._load(source_candidate_id)
            lineage = list(parent.get("lineage") or []) + [source_candidate_id]
        record = {
            "schema": SCHEMA,
            "candidate_id": cid,
            "project_id": self.project_dir.name,
            "source_candidate_id": source_candidate_id,
            "source_zmx_sha256": digest,
            "candidate_zmx": str(dst),
            "candidate_zmx_sha256": digest,
            "creation_method": method,
            "reason": reason,
            "strategy_id": strategy_id,
            "optimization_run_id": optimization_run_id,
            "task_id": task_id,
            "contract_rev": (contract or {}).get("version", 0) if contract else 0,
            "contract_sha256": DC.contract_sha256(contract) if contract else "",
            "seed_contract_check": seed_contract_check or {},
            "seed_case_id": seed_case_id,
            "evaluation_id": "",
            "evaluation_path": "",
            "constraints_status": "UNKNOWN",
            "mtf_status": "UNKNOWN",
            "decision": "PENDING",
            "status": "CANDIDATE",
            "created_at": _now(),
            "lineage": lineage,
        }
        self._save(record)
        return record

    def derive(self, parent_id: str, new_zmx: str | Path, *,
               reason: str, method: str = "derived",
               strategy_id: str = "", optimization_run_id: str = "") -> dict:
        parent = self._load(parent_id)
        rec = self.create_from_zmx(
            new_zmx, method=method, reason=reason,
            source_candidate_id=parent_id, strategy_id=strategy_id,
            optimization_run_id=optimization_run_id)
        if parent.get("contract_sha256"):
            rec["contract_rev"] = int(parent.get("contract_rev") or 0)
            rec["contract_sha256"] = parent["contract_sha256"]
            self._write(rec)
        return rec

    # ------------------------------------------------------------------ #
    def list(self) -> list[dict]:
        out = []
        for p in sorted(self.root.glob("cand_*.json")):
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return out

    def get(self, cid: str) -> dict:
        return self._load(cid)

    def best(self) -> dict | None:
        p = self.root / "best.json"
        if not p.exists():
            return None
        try:
            cid = json.loads(p.read_text(encoding="utf-8")).get("candidate_id")
            return self._load(cid) if cid else None
        except (OSError, ValueError, CandidateError):
            return None
    # ------------------------------------------------------------------ #
    # Phase 1.1: legacy acceptance governance (read first, write only on
    # explicit confirmation; never rewrite status/accepted_at/model hash).
    # ------------------------------------------------------------------ #
    def audit_record(self, rec: dict, current_contract_sha256: str = "") -> dict:
        """Return a copy with an *effective* acceptance view.

        The stored state machine is untouched.  A historical ACCEPTED record
        without a contract SHA is still stored as ACCEPTED, but its effective
        status is UNVERIFIED and ``legacy_unverified`` is True, so no consumer
        can present it as a current valid acceptance.
        """
        out = dict(rec)
        stored = str(rec.get("status") or "")
        effective = stored
        verification = ""
        legacy = bool(rec.get("legacy_unverified"))
        reason = ""
        if stored == "ACCEPTED":
            old_contract = str(rec.get("contract_sha256") or "")
            if not old_contract:
                effective, verification, legacy = "UNVERIFIED", "UNVERIFIED", True
                reason = "missing_contract_sha256"
            elif not current_contract_sha256:
                effective, verification = "UNVERIFIED", "UNVERIFIED"
                reason = "contract_context_missing"
            elif old_contract != current_contract_sha256:
                effective, verification = "UNVERIFIED", "UNVERIFIED"
                reason = "contract_changed"
            else:
                try:
                    self._assert_evaluation_binding(rec)
                except CandidateError as exc:
                    effective, verification = "UNVERIFIED", "UNVERIFIED"
                    reason = f"evaluation_binding: {exc}"
                else:
                    verification = "VERIFIED"
        out.update({
            "stored_status": stored,
            "effective_status": effective,
            "verification_status": verification,
            "legacy_unverified": legacy,
            "acceptance_reason": reason,
        })
        return out

    def list_audited(self, current_contract_sha256: str = "") -> list[dict]:
        return [self.audit_record(r, current_contract_sha256) for r in self.list()]

    def best_audited(self, current_contract_sha256: str = "") -> dict | None:
        rec = self.best()
        return self.audit_record(rec, current_contract_sha256) if rec else None

    def audit(self, current_contract_sha256: str = "") -> dict:
        items = self.list_audited(current_contract_sha256)
        accepted = [r for r in items if r.get("stored_status") == "ACCEPTED"]
        legacy = [r for r in accepted if r.get("legacy_unverified")]
        verified = [r for r in accepted if r.get("verification_status") == "VERIFIED"]
        return {
            "schema": "oda.candidate_audit/1",
            "generated_at": _now(),
            "current_contract_sha256": current_contract_sha256,
            "n_candidates": len(items),
            "n_accepted": len(accepted),
            "n_legacy_unverified": len(legacy),
            "n_verified": len(verified),
            "items": items,
        }

    def migrate_legacy_acceptances(self, *, apply: bool = False,
                                   confirm: bool = False,
                                   current_contract_sha256: str = "") -> dict:
        """Dry-run by default.  ``apply=True`` requires ``confirm=True``.

        Only metadata is added: original status, accepted_at, model SHA and
        all other fields are preserved.  Nothing is deleted or set to REJECTED.
        """
        records = self.list()
        targets = [r for r in records
                   if r.get("status") == "ACCEPTED" and not r.get("contract_sha256")]
        preview = [{
            "candidate_id": r.get("candidate_id"),
            "accepted_at": r.get("accepted_at", ""),
            "candidate_zmx_sha256": r.get("candidate_zmx_sha256", ""),
            "stored_status": r.get("status"),
            "proposed_verification_status": "UNVERIFIED",
            "proposed_legacy_unverified": True,
            "reason": "missing_contract_sha256",
        } for r in targets]
        result = {
            "schema": "oda.candidate_legacy_migration/1",
            "dry_run": not apply,
            "current_contract_sha256": current_contract_sha256,
            "n_candidates": len(records),
            "n_would_migrate": len(targets),
            "n_migrated": 0,
            "items": preview,
        }
        if not apply:
            return result
        if not confirm:
            raise CandidateError("迁移会写入候选元数据；必须显式 confirm=True")
        for rec in targets:
            original = json.dumps(rec, ensure_ascii=False, sort_keys=True,
                                  default=str)
            rec["verification_status"] = "UNVERIFIED"
            rec["legacy_unverified"] = True
            rec["legacy_reason"] = "missing_contract_sha256"
            rec["legacy_migrated_at"] = _now()
            rec["legacy_original_status"] = rec.get("status")
            rec["legacy_original_accepted_at"] = rec.get("accepted_at", "")
            rec["legacy_original_record_sha256"] = hashlib.sha256(
                original.encode("utf-8")).hexdigest()
            rec["legacy_note"] = (
                "历史 ACCEPTED 缺少 Design Contract SHA；保留原状态/时间/模型哈希，"
                "仅标记为 UNVERIFIED，需重新评价后才能作为当前有效接受版本")
            self._write(rec)
            result["n_migrated"] += 1
        return result


    def _set_best(self, cid: str) -> None:
        p = self.root / "best.json"
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"candidate_id": cid, "updated_at": _now()},
                                  ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(p)

    def link_evaluation(self, cid: str, *, evaluation_id: str,
                        evaluation_path: str,
                        constraints_pass: bool | str | None,
                        mtf_status: str = "UNKNOWN",
                        metrics: dict | None = None,
                        contract_rev: int | None = None,
                        contract_sha256: str = "") -> dict:
        rec = self._load(cid)
        if rec.get("status") in ("ACCEPTED", "REJECTED", "ROLLED_BACK"):
            raise CandidateError(f"候选已是 {rec.get('status')}，不能替换评价")
        if constraints_pass is True or str(constraints_pass).upper() == "PASS":
            status = "PASS"
        elif constraints_pass is False or str(constraints_pass).upper() == "FAIL":
            status = "FAIL"
        else:
            status = "UNVERIFIED"
        rec["evaluation_id"] = evaluation_id
        rec["evaluation_path"] = evaluation_path
        rec["constraints_status"] = status
        rec["mtf_status"] = mtf_status
        rec["metrics"] = metrics or {}
        if contract_rev is not None:
            rec["contract_rev"] = int(contract_rev)
        if contract_sha256:
            rec["contract_sha256"] = str(contract_sha256)
        self._write(rec)
        return rec

    def link_seed_check(self, cid: str, check: dict,
                        contract: dict | None = None) -> dict:
        """Record a fresh Seed↔contract check without changing acceptance bindings.

        This is deliberately separate from ``contract_sha256``: the evaluation
        binding remains the old contract until the candidate is re-evaluated.
        """
        rec = self._load(cid)
        rec["seed_contract_check"] = check or {}
        rec["seed_revalidated_at"] = _now()
        rec["seed_contract_rev"] = int((contract or {}).get("version") or 0)
        rec["seed_contract_sha256"] = DC.contract_sha256(contract) if contract else ""
        self._write(rec)
        return rec

    def link_task(self, cid: str, task_id: str) -> dict:
        rec = self._load(cid)
        rec["task_id"] = task_id
        self._write(rec)
        return rec

    def mark_baseline(self, cid: str, reason: str = "") -> dict:
        """Mark a candidate as the *baseline* record (status untouched)."""
        rec = self._load(cid)
        rec["is_baseline"] = True
        rec["baseline_reason"] = str(reason or "")
        self._write(rec)
        return rec

    def link_version(self, cid: str, *, version_id: str,
                     version_path: str) -> dict:
        """Attach an analysis version (independent Zemax bundle copy)."""
        rec = self._load(cid)
        rec["analysis_version_id"] = str(version_id)
        rec["analysis_version_path"] = str(version_path)
        self._write(rec)
        return rec

    # ------------------------------------------------------------------ #
    def _assert_evaluation_binding(self, rec: dict) -> None:
        """Re-verify that the linked evaluation belongs to this exact ZMX."""
        if not rec.get("evaluation_id") or not rec.get("evaluation_path"):
            raise CandidateError("缺少独立评价证据，不能 ACCEPT")
        ev_path = Path(str(rec["evaluation_path"]))
        if not ev_path.exists():
            raise CandidateError(f"评价文件不存在：{ev_path}")
        try:
            ev = json.loads(ev_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CandidateError(f"评价文件不可读：{exc}") from exc
        src = str(ev.get("source_zmx_sha256") or "")
        if not src:
            raise CandidateError("评价记录缺少 source_zmx_sha256，不能证明模型身份")
        if src != rec.get("candidate_zmx_sha256"):
            raise CandidateError(
                f"评价对应的模型 SHA256 与候选不一致：{src[:12]} vs "
                f"{str(rec.get('candidate_zmx_sha256'))[:12]}")
        zmx = Path(str(rec.get("candidate_zmx") or ""))
        if not zmx.exists() or _sha(zmx) != rec.get("candidate_zmx_sha256"):
            raise CandidateError("候选 ZMX 缺失或已被修改，不能 ACCEPT")

    def _assert_contract_current(self, rec: dict, current_sha: str) -> None:
        """An accepted/candidate evaluation is valid only for its contract REV."""
        old_contract = str(rec.get("contract_sha256") or "")
        if rec.get("status") == "ACCEPTED" and not old_contract and current_sha:
            raise CandidateError(
                "历史 ACCEPTED 缺少 Design Contract SHA，不能作为当前有效 ACCEPT；"
                "请先按当前合同重新评价")
        if current_sha and old_contract and old_contract != current_sha:
            raise CandidateError("合同已变化：旧评价基于旧合同，候选需重新评价后才能 ACCEPT")

    def accept(self, cid: str, *, current_contract_sha256: str = "") -> dict:
        rec = self._load(cid)
        self._assert_contract_current(rec, current_contract_sha256)
        if rec.get("status") == "ACCEPTED":
            return rec
        if rec.get("status") != "CANDIDATE":
            raise CandidateError(f"候选状态 {rec.get('status')} 不能 ACCEPT")
        self._assert_evaluation_binding(rec)
        if rec.get("constraints_status") != "PASS":
            raise CandidateError(f"硬约束未通过（{rec.get('constraints_status')}），不能 ACCEPT")
        rec["decision"] = "ACCEPTED"
        rec["status"] = "ACCEPTED"
        rec["accepted_at"] = _now()
        self._write(rec)
        self._set_best(cid)
        return rec

    def reject(self, cid: str, reason: str = "") -> dict:
        rec = self._load(cid)
        if rec.get("status") in ("REJECTED", "ROLLED_BACK"):
            return rec
        if rec.get("status") == "ACCEPTED":
            # Rejecting an accepted candidate must also clear the best pointer.
            best = self.best()
            if best and best.get("candidate_id") == cid:
                (self.root / "best.json").unlink(missing_ok=True)
        rec["decision"] = "REJECTED"
        rec["status"] = "REJECTED"
        rec["reason"] = reason or rec.get("reason", "")
        self._write(rec)
        return rec

    def rollback(self, cid: str, reason: str = "") -> dict:
        """Roll back this candidate; best points to the nearest ACCEPTED ancestor."""
        rec = self._load(cid)
        if rec.get("status") == "ROLLED_BACK":
            return rec
        rec["decision"] = "ROLLED_BACK"
        rec["status"] = "ROLLED_BACK"
        rec["reason"] = reason or rec.get("reason", "")
        self._write(rec)
        for parent_id in reversed(rec.get("lineage") or []):
            try:
                parent = self._load(parent_id)
            except CandidateError:
                continue
            if parent.get("decision") == "ACCEPTED":
                self._set_best(parent_id)
                return parent
        best = self.best()
        if best and best.get("candidate_id") == cid:
            (self.root / "best.json").unlink(missing_ok=True)
        return rec

    # ------------------------------------------------------------------ #
    def lineage(self, cid: str) -> list[dict]:
        rec = self._load(cid)
        out = []
        for x in (rec.get("lineage") or []) + [cid]:
            try:
                out.append(self._load(x))
            except CandidateError:
                continue
        return out

    @staticmethod
    def diff(parent_zmx: str | Path, candidate_zmx: str | Path) -> dict:
        """最小处方差异：逐行比较（ZMX 文本；非解析器）。"""
        import difflib
        a = Path(parent_zmx).read_text(encoding="utf-8", errors="replace").splitlines()
        b = Path(candidate_zmx).read_text(encoding="utf-8", errors="replace").splitlines()
        added = removed = changed = 0
        for line in difflib.unified_diff(a, b, n=0):
            if line.startswith("+") and not line.startswith("+++"):
                added += 1
            elif line.startswith("-") and not line.startswith("---"):
                removed += 1
        changed = min(added, removed)
        return {"added_lines": added, "removed_lines": removed,
                "changed_lines": changed,
                "parent_sha256": _sha(Path(parent_zmx)),
                "candidate_sha256": _sha(Path(candidate_zmx))}
