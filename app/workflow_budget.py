# -*- coding: utf-8 -*-
"""Per-task persistent budget reservations for autonomous design workflows.

The previous implementation stored one project-wide counter and compared each
new task's limits against the lifetime project consumption.  After one
completed 3-round run every later task was blocked at DISPATCH with
``llm_requests 已用/预留 3，申请 1，上限 3``.  Limits belong to a task; consumed
usage must also be tracked per task so that:

* consumed / reserved / available are separate quantities;
* a reservation is idempotent for a given operation key;
* a reservation whose CLI/process never launched can be released without
  being counted as a real model request;
* failure, cancel and timeout settle the reservation deterministically;
* an insufficient budget is reported before starting a task, including the
  exact shortage;
* a clear upper bound is always present (no unlimited retry loop).

Storage remains one auditable project file ``Workflows/_budget_state.json``:

    schema oda.workflow_budget/2
    legacy:  migrated pre-v2 project-wide counters (audit only, never blocks)
    tasks:   {task_id: {limits, consumed, reserved, ops, ledger, events}}

The old v1 file is migrated on load; its counters are preserved under
``legacy`` and never reused as a new task's consumption.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from datetime import datetime
from pathlib import Path

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

SCHEMA = "oda.workflow_budget/2"
KINDS = ("llm_requests", "optimizations", "evaluations")


class BudgetError(RuntimeError):
    def __init__(self, message: str, *, shortages: dict | None = None,
                 details: dict | None = None):
        super().__init__(message)
        self.shortages = dict(shortages or {})
        self.details = dict(details or {})


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class _FileLock:
    def __init__(self, path: Path, timeout: float = 5.0):
        self.path = Path(path)
        self.timeout = timeout
        self.held = False

    def __enter__(self):
        end = time.time() + self.timeout
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                self.held = True
                return self
            except FileExistsError:
                if time.time() >= end:
                    raise BudgetError(f"预算锁超时：{self.path}")
                time.sleep(0.05)

    def __exit__(self, *exc):
        if self.held:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass


def _new_state() -> dict:
    return {"schema": SCHEMA, "updated_at": _now(), "legacy": {}, "tasks": {}}


def _empty_task(limits: dict | None = None) -> dict:
    return {
        "limits": {k: int(v) for k, v in (limits or {}).items() if k in KINDS},
        "consumed": {}, "reserved": {}, "ops": {}, "ledger": {}, "events": [],
    }


def default_budget_for_rounds(max_rounds: int = 3, *, repair: bool = True) -> dict:
    """Default bounded task budget.

    One complete autonomous three-round run needs 3 Agent plans, 3 ZEMAX
    optimizations and 3 independent evaluations.  With repair=True the task
    also gets a bounded headroom for up to two re-plans/repair prompts and one
    extra optimization/evaluation — still a fixed, explicit cost cap.
    """
    rounds = max(1, int(max_rounds or 1))
    return {
        "llm_requests": rounds + (2 if repair else 0),
        "optimizations": rounds + (1 if repair else 0),
        "evaluations": rounds + (1 if repair else 0),
    }


class BudgetManager:
    def __init__(self, project_dir: str | Path, policy: dict | None = None,
                 task_id: str = "default"):
        self.root = Path(project_dir).resolve() / "Workflows"
        self.root.mkdir(parents=True, exist_ok=True)
        self.state_path = self.root / "_budget_state.json"
        self.lock_path = self.root / "_budget.lock"
        self.task_id = str(task_id or "default")
        self.policy = policy
        if self.policy is None and (self.root / "budget_policy.json").exists():
            try:
                self.policy = json.loads(
                    (self.root / "budget_policy.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.policy = None
        self.limits = {k: int(v) for k, v in
                       (((self.policy or {}).get("limits") or {}).items())
                       if k in KINDS}

    # ------------------------------------------------------------------ #
    def _load(self) -> dict:
        """Load state, migrating the legacy project-wide v1 format."""
        raw = None
        if self.state_path.exists():
            try:
                raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = None
        if not isinstance(raw, dict):
            return _new_state()
        if raw.get("schema") == SCHEMA and isinstance(raw.get("tasks"), dict):
            raw.setdefault("legacy", {})
            raw.setdefault("tasks", {})
            return raw
        legacy = {
            "schema": raw.get("schema", "oda.workflow_budget/1"),
            "consumed": raw.get("consumed") or {},
            "reserved": raw.get("reserved") or {},
            "updated_at": raw.get("updated_at", ""),
            "migrated_at": _now(),
        }
        state = _new_state()
        state["legacy"] = legacy
        return state

    def _save(self, state: dict) -> None:
        state["schema"] = SCHEMA
        state["updated_at"] = _now()
        tmp = self.state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        for attempt in range(8):
            try:
                tmp.replace(self.state_path)
                return
            except PermissionError:
                time.sleep(0.03 * (attempt + 1))
        self.state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1),
                                   encoding="utf-8")
        try:
            tmp.unlink()
        except OSError:
            pass

    def _task(self, state: dict, task_id: str, *, create: bool = True,
              limits: dict | None = None) -> dict | None:
        tasks = state.setdefault("tasks", {})
        task = tasks.get(task_id)
        if task is None:
            if not create:
                return None
            task = _empty_task(limits if limits is not None else self.limits)
            tasks[task_id] = task
        else:
            task.setdefault("consumed", {})
            task.setdefault("reserved", {})
            task.setdefault("ops", {})
            task.setdefault("ledger", {})
            task.setdefault("events", [])
            task.setdefault("limits", {})
            if not task["limits"] and limits:
                task["limits"] = {k: int(v) for k, v in limits.items() if k in KINDS}
        return task

    @staticmethod
    def _used(consumed: dict, reserved: dict, kind: str) -> int:
        return int(consumed.get(kind, 0)) + sum(
            int(r.get("amount", 0)) for r in reserved.values()
            if r.get("kind") == kind)

    @staticmethod
    def _event(task: dict, event: str, **fields) -> None:
        row = {"at": _now(), "event": event, **fields}
        task.setdefault("events", []).append(row)
        if len(task["events"]) > 200:
            task["events"] = task["events"][-200:]

    def _find_reservation(self, state: dict, rid: str):
        for tid, task in (state.get("tasks") or {}).items():
            rec = (task.get("reserved") or {}).get(rid)
            if rec is not None:
                return tid, task, rec
        return None, None, None

    @staticmethod
    def _availability(task: dict | None, limits: dict) -> dict:
        if task is None:
            consumed, reserved = {}, {}
        else:
            consumed = task.get("consumed") or {}
            reserved = {rid: r for rid, r in (task.get("reserved") or {}).items()
                        if r.get("kind")}
        avail = {}
        used = {}
        kinds = set(limits) | set(consumed) | {r.get("kind") for r in reserved.values()}
        for kind in kinds:
            if not kind:
                continue
            u = BudgetManager._used(consumed, reserved, kind)
            used[kind] = u
            if kind in limits:
                avail[kind] = max(0, int(limits[kind]) - u)
        return {
            "consumed": {k: int(consumed.get(k, 0)) for k in set(consumed)},
            "reserved_total": {
                k: sum(int(r.get("amount", 0)) for r in reserved.values()
                       if r.get("kind") == k)
                for k in {r.get("kind") for r in reserved.values()} if k},
            "used": used, "available": avail,
        }

    def preflight(self, requirements: dict | None = None) -> dict:
        """Return {ok, requirements, limits, consumed, reserved, available,
        shortages, shortfall_total, message} without mutating state."""
        with _FileLock(self.lock_path):
            state = self._load()
        task = (state.get("tasks") or {}).get(self.task_id)
        limits = dict((task or {}).get("limits") or self.limits)
        reqs = {k: int(v) for k, v in (requirements or limits).items()
                if k in KINDS}
        av = self._availability(task, limits)
        shortages = {}
        for kind, need in reqs.items():
            if kind not in limits:
                shortages[kind] = need
                continue
            avail = int(av["available"].get(kind, 0))
            if avail < need:
                shortages[kind] = need - avail
        parts = []
        for kind, short in shortages.items():
            c = int(av["consumed"].get(kind, 0))
            r = int(av["reserved_total"].get(kind, 0))
            lim = limits.get(kind)
            parts.append(f"{kind} 需要 {reqs[kind]}，可用 {av['available'].get(kind, 0)}"
                         f"（已消耗 {c}，已预留 {r}，上限 {lim}），缺少 {short}")
        return {
            "schema": "oda.budget_preflight/1", "ok": not shortages,
            "task_id": self.task_id, "requirements": reqs, "limits": limits,
            "consumed": av["consumed"], "reserved": av["reserved_total"],
            "available": av["available"], "shortages": shortages,
            "shortfall_total": sum(shortages.values()),
            "message": ("预算不足：" + "；".join(parts)) if shortages else "",
        }

    @classmethod
    def preflight_new_task(cls, project_dir: str | Path, requested_limits: dict,
                           policy: dict | None = None) -> dict:
        """Validate a new task's requested budget before creating its task dir."""
        root = Path(project_dir).resolve() / "Workflows"
        reqs = {k: int(v) for k, v in (requested_limits or {}).items() if k in KINDS}
        if policy is None and (root / "budget_policy.json").exists():
            try:
                policy = json.loads((root / "budget_policy.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                policy = None
        policy = policy or {}
        allowed = {}
        cap = policy.get("limits") or {}
        shortages = {}
        parts = []
        for kind, need in reqs.items():
            lim = int(cap[kind]) if kind in cap else need
            allowed[kind] = lim
            if need > lim:
                shortages[kind] = need - lim
                parts.append(f"{kind} 需要 {need}，上限 {lim}，缺少 {need - lim}")
        project_cap = policy.get("project_limits") or {}
        if project_cap:
            with _FileLock(root / "_budget.lock"):
                st = cls(str(Path(project_dir).resolve()))._load()
            totals = {}
            legacy = st.get("legacy") or {}
            for kind in KINDS:
                totals[kind] = int((legacy.get("consumed") or {}).get(kind, 0))
                for task in (st.get("tasks") or {}).values():
                    totals[kind] += int((task.get("consumed") or {}).get(kind, 0))
                    totals[kind] += sum(int(r.get("amount", 0))
                                       for r in (task.get("reserved") or {}).values()
                                       if r.get("kind") == kind)
            for kind, need in reqs.items():
                if kind in project_cap:
                    lim = int(project_cap[kind])
                    avail = max(0, lim - int(totals.get(kind, 0)))
                    if avail < need:
                        short = need - avail
                        shortages[kind] = max(shortages.get(kind, 0), short)
                        parts.append(f"{kind} 项目总额度上限 {lim}，已用/预留 {totals.get(kind, 0)}，"
                                     f"需要 {need}，缺少 {short}")
        return {"schema": "oda.budget_preflight/1", "ok": not shortages,
                "requested": reqs, "allowed": allowed, "limits": allowed,
                "shortages": shortages, "shortfall_total": sum(shortages.values()),
                "message": ("预算不足：" + "；".join(parts)) if shortages else ""}

    def reserve(self, kind: str, amount: int, task_id: str | None = None,
                *, key: str | None = None, run_id: str = "") -> str:
        if int(amount) <= 0:
            raise BudgetError("预留数量必须为正")
        if kind not in KINDS:
            raise BudgetError(f"未知预算类型：{kind}")
        scope = self.task_id
        with _FileLock(self.lock_path):
            state = self._load()
            task = self._task(state, scope, create=True, limits=self.limits)
            if key:
                op = (task.get("ops") or {}).get(key)
                if op:
                    if op.get("status") == "reserved":
                        rid = op.get("rid", "")
                        if rid in task.get("reserved", {}):
                            return rid
                        led = (task.get("ledger") or {}).get(rid)
                        if led and led.get("status") == "committed":
                            return rid
                    elif op.get("status") == "committed":
                        return op.get("rid", "")
                    elif op.get("status") == "released":
                        task["ops"].pop(key, None)
            limits = task.get("limits") or self.limits
            if not limits:
                raise BudgetError(f"预算上限未配置：{kind}")
            limit = limits.get(kind)
            if limit is None:
                raise BudgetError(f"预算上限未配置：{kind}")
            used = self._used(task.get("consumed") or {}, task.get("reserved") or {}, kind)
            available = max(0, int(limit) - used)
            if available < int(amount):
                shortage = int(amount) - available
                consumed = int((task.get("consumed") or {}).get(kind, 0))
                reserved = sum(int(r.get("amount", 0))
                               for r in (task.get("reserved") or {}).values()
                               if r.get("kind") == kind)
                raise BudgetError(
                    f"预算不足：{kind} 已消耗 {consumed}，已预留 {reserved}，"
                    f"可用 {available}，申请 {amount}，上限 {limit}，缺少 {shortage}",
                    shortages={kind: shortage},
                    details={"kind": kind, "consumed": consumed,
                             "reserved": reserved, "available": available,
                             "limit": limit, "requested": int(amount)})
            rid = f"res_{uuid.uuid4().hex[:12]}"
            rec = {"kind": kind, "amount": int(amount), "task_id": scope,
                   "run_id": run_id or task_id or "", "created": _now(),
                   "idempotency_key": key or "", "launched": False, "pid": 0}
            task["reserved"][rid] = rec
            if key:
                task.setdefault("ops", {})[key] = {
                    "status": "reserved", "rid": rid, "kind": kind,
                    "amount": int(amount), "created": _now()}
            task.setdefault("ledger", {})[rid] = {
                "rid": rid, "kind": kind, "amount": int(amount),
                "key": key or "", "status": "reserved", "created": _now()}
            self._event(task, "reserved", rid=rid, kind=kind, amount=int(amount),
                        key=key or "", run_id=run_id or task_id or "")
            self._save(state)
            return rid

    def mark_launched(self, rid: str, pid: int = 0, detail: str = "") -> bool:
        if not rid:
            return False
        with _FileLock(self.lock_path):
            state = self._load()
            tid, task, rec = self._find_reservation(state, rid)
            if task is None:
                return False
            rec["launched"] = True
            rec["pid"] = int(pid or rec.get("pid") or 0)
            rec["launched_at"] = _now()
            if detail:
                rec["launch_detail"] = str(detail)[:300]
            led = (task.get("ledger") or {}).get(rid)
            if led is not None:
                led.update({"launched": True, "pid": rec["pid"],
                            "launched_at": rec["launched_at"]})
            self._event(task, "launched", rid=rid, kind=rec.get("kind"),
                        pid=rec["pid"], detail=str(detail)[:120])
            self._save(state)
            return True

    def commit(self, rid: str, amount: int | None = None, *,
               outcome: str = "success", detail: str = "") -> dict:
        if not rid:
            return {"ok": False, "reason": "empty rid"}
        with _FileLock(self.lock_path):
            state = self._load()
            tid, task, rec = self._find_reservation(state, rid)
            if task is None:
                for tid2, task2 in (state.get("tasks") or {}).items():
                    led = (task2.get("ledger") or {}).get(rid)
                    if led and led.get("status") == "committed":
                        return {"ok": True, "idempotent": True,
                                "kind": led.get("kind"), "amount": led.get("amount")}
                return {"ok": False, "reason": "reservation not found"}
            task["reserved"].pop(rid, None)
            used = int(rec.get("amount", 1) if amount is None else amount)
            kind = rec.get("kind")
            task.setdefault("consumed", {})[kind] = int(
                task.setdefault("consumed", {}).get(kind, 0)) + used
            key = rec.get("idempotency_key") or ""
            if key:
                task.setdefault("ops", {})[key] = {
                    "status": "committed", "rid": rid, "kind": kind,
                    "amount": used, "committed_at": _now()}
            led = task.setdefault("ledger", {}).setdefault(
                rid, {"rid": rid, "kind": kind, "amount": used,
                      "key": key, "created": rec.get("created", "")})
            led.update({"status": "committed", "amount": used, "kind": kind,
                        "committed_at": _now(), "outcome": outcome,
                        "detail": str(detail)[:300]})
            self._trim_ledger(task)
            self._event(task, "committed", rid=rid, kind=kind, amount=used,
                        outcome=outcome, detail=str(detail)[:120], key=key)
            self._save(state)
            return {"ok": True, "kind": kind, "amount": used,
                    "consumed": int(task["consumed"][kind])}

    def release(self, rid: str, reason: str = "") -> dict:
        if not rid:
            return {"ok": False, "reason": "empty rid"}
        with _FileLock(self.lock_path):
            state = self._load()
            tid, task, rec = self._find_reservation(state, rid)
            if task is None:
                for tid2, task2 in (state.get("tasks") or {}).items():
                    led = (task2.get("ledger") or {}).get(rid)
                    if led and led.get("status") == "released":
                        return {"ok": True, "idempotent": True}
                return {"ok": False, "reason": "reservation not found"}
            task["reserved"].pop(rid, None)
            key = rec.get("idempotency_key") or ""
            if key:
                task.setdefault("ops", {})[key] = {
                    "status": "released", "rid": rid, "kind": rec.get("kind"),
                    "amount": rec.get("amount", 0), "released_at": _now()}
            led = task.setdefault("ledger", {}).setdefault(
                rid, {"rid": rid, "kind": rec.get("kind"),
                      "amount": rec.get("amount", 0), "key": key})
            led.update({"status": "released", "released_at": _now(),
                        "reason": str(reason)[:300]})
            self._trim_ledger(task)
            self._event(task, "released", rid=rid, kind=rec.get("kind"),
                        amount=rec.get("amount", 0), reason=str(reason)[:120],
                        key=key)
            self._save(state)
            return {"ok": True, "reservation": rec}

    @staticmethod
    def _trim_ledger(task: dict, max_n: int = 300) -> None:
        ledger = task.get("ledger") or {}
        if len(ledger) <= max_n:
            return
        ordered = sorted(ledger.values(), key=lambda x: str(x.get("created", "")))
        keep = {x["rid"]: x for x in ordered[-max_n:] if x.get("rid")}
        task["ledger"] = keep

    def recover_task(self, task_id: str | None = None) -> dict:
        """Settle dangling reservations for a task after a crash/restart.

        Launched reservations are conservatively consumed; unlaunched ones are
        released without counting as a real model/Worker call.
        """
        tid = str(task_id or self.task_id)
        with _FileLock(self.lock_path):
            state = self._load()
            task = (state.get("tasks") or {}).get(tid)
            if task is None:
                return {"task_id": tid, "recovered": [], "released": [],
                        "consumed": {}, "released_total": {}}
            recovered, released = [], []
            released_total = {}
            for rid, rec in list((task.get("reserved") or {}).items()):
                kind = rec.get("kind")
                amount = int(rec.get("amount", 0))
                task["reserved"].pop(rid, None)
                led = task.setdefault("ledger", {}).setdefault(
                    rid, {"rid": rid, "kind": kind, "amount": amount,
                          "key": rec.get("idempotency_key", ""),
                          "created": rec.get("created", "")})
                key = rec.get("idempotency_key") or ""
                if rec.get("launched"):
                    task.setdefault("consumed", {})[kind] = int(
                        task.setdefault("consumed", {}).get(kind, 0)) + amount
                    led.update({"status": "committed", "outcome": "crash_recovered",
                                "committed_at": _now()})
                    if key:
                        task.setdefault("ops", {})[key] = {
                            "status": "committed", "rid": rid, "kind": kind,
                            "amount": amount, "committed_at": _now()}
                    self._event(task, "crash_recovered_commit", rid=rid,
                                kind=kind, amount=amount, key=key)
                    recovered.append(dict(rec))
                else:
                    led.update({"status": "released",
                                "reason": "crash_before_launch"})
                    if key:
                        task.setdefault("ops", {})[key] = {
                            "status": "released", "rid": rid, "kind": kind,
                            "amount": amount, "released_at": _now()}
                    self._event(task, "crash_recovered_release", rid=rid,
                                kind=kind, amount=amount, key=key)
                    released_total[kind] = released_total.get(kind, 0) + amount
                    released.append(dict(rec))
            self._save(state)
            return {"task_id": tid, "recovered": recovered, "released": released,
                    "consumed": dict(task.get("consumed") or {}),
                    "released_total": released_total}

    def status(self) -> dict:
        with _FileLock(self.lock_path):
            state = self._load()
        task = (state.get("tasks") or {}).get(self.task_id)
        limits = dict((task or {}).get("limits") or self.limits)
        if task is None:
            av = {"consumed": {}, "reserved_total": {},
                  "used": {k: 0 for k in limits},
                  "available": {k: int(v) for k, v in limits.items()}}
        else:
            av = self._availability(task, limits)
        project_totals = {k: 0 for k in KINDS}
        legacy = state.get("legacy") or {}
        for k in KINDS:
            project_totals[k] += int((legacy.get("consumed") or {}).get(k, 0))
            for t in (state.get("tasks") or {}).values():
                project_totals[k] += int((t.get("consumed") or {}).get(k, 0))
                project_totals[k] += sum(
                    int(r.get("amount", 0)) for r in (t.get("reserved") or {}).values()
                    if r.get("kind") == k)
        return {
            "schema": "oda.workflow_budget_status/2",
            "task_id": self.task_id, "limits": limits,
            "consumed": av["consumed"], "reserved": av["reserved_total"],
            "reserved_map": dict((task or {}).get("reserved") or {}),
            "used": av["used"], "available": av["available"],
            "project_totals": project_totals,
            "legacy_project_consumed": dict(legacy.get("consumed") or {}),
            "events_tail": list(((task or {}).get("events") or [])[-12:]),
            "note": "consumed/reserved/available 分离；v1 项目历史只记入 legacy，不阻塞新任务",
        }


class TaskLock:
    """One execution lock per task.  Stale locks from dead PIDs are removed."""

    def __init__(self, task_root: str | Path):
        self.root = Path(task_root)
        self.path = self.root / ".execution.lock"

    def _alive(self, pid: int) -> bool:
        if pid <= 0:
            return False
        if psutil is not None:
            return psutil.pid_exists(pid)
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def inspect(self) -> dict:
        if not self.path.exists():
            return {"locked": False, "pid": None}
        try:
            pid = int(self.path.read_text(encoding="utf-8").strip() or 0)
        except (OSError, ValueError):
            pid = 0
        if not self._alive(pid):
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
            return {"locked": False, "pid": pid, "stale_removed": True}
        return {"locked": True, "pid": pid}

    def acquire(self) -> bool:
        info = self.inspect()
        if info["locked"]:
            return False
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return True
        except FileExistsError:
            return False

    def release(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
