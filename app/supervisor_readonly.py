# -*- coding: utf-8 -*-
"""W1: Optimization Supervisor 的只读视图。

只读取项目内已存在的运行记录：
  OptimizationRuns/<run_id>/strategy.json
  OptimizationRuns/<run_id>/merit_spec.json
  OptimizationRuns/<run_id>/evaluation.json（可选）
以及 Candidate Manager 中已关联的 strategy_id / optimization_run_id。
不创建候选、不运行优化、不修改任何文件。
"""
from __future__ import annotations

import json
from pathlib import Path

from .candidate_manager import CandidateManager
from .merit_binding import MeritBindingError, validate_binding

SCHEMA = "oda.supervisor_readonly/1"


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _binding_for(run_dir: Path) -> dict:
    strategy = _read(run_dir / "strategy.json")
    merit = _read(run_dir / "merit_spec.json")
    if not strategy or not merit:
        return {"status": "MISSING", "reason": "strategy.json 或 merit_spec.json 缺失"}
    try:
        binding = validate_binding(strategy, merit)
        return {"status": "VERIFIED", "binding": binding}
    except MeritBindingError as exc:
        return {"status": "REJECTED", "reason": str(exc)}


def supervisor_state(project_dir: str | Path) -> dict:
    project = Path(project_dir).resolve()
    root = project / "OptimizationRuns"
    runs = []
    if root.is_dir():
        for run_dir in sorted(p for p in root.iterdir() if p.is_dir()):
            entry = {"run_id": run_dir.name, "path": str(run_dir),
                     "binding": _binding_for(run_dir)}
            evaluation = _read(run_dir / "evaluation.json")
            if evaluation:
                entry["evaluation"] = {
                    "evaluation_id": evaluation.get("evaluation_id"),
                    "verdict": (evaluation.get("unified") or {}).get("verdict"),
                    "overall_status": (evaluation.get("unified") or {}).get("overall_status"),
                    "mtf_status": (evaluation.get("unified") or {}).get("mtf_status"),
                }
            runs.append(entry)
    by_run = {r["run_id"]: r for r in runs}
    candidates = []
    for record in CandidateManager(project).list():
        run_id = record.get("optimization_run_id") or ""
        evaluations = []
        if record.get("evaluation_path"):
            ev = _read(Path(str(record["evaluation_path"])))
            if ev:
                evaluations.append({
                    "evaluation_id": ev.get("evaluation_id"),
                    "verdict": (ev.get("unified") or {}).get("verdict"),
                    "overall_status": (ev.get("unified") or {}).get("overall_status"),
                })
        candidates.append({
            "candidate_id": record.get("candidate_id"),
            "decision": record.get("decision"),
            "strategy_id": record.get("strategy_id") or "",
            "optimization_run_id": run_id,
            "binding_status": (by_run.get(run_id) or {}).get("binding", {}).get("status", "UNLINKED"),
            "evaluations": evaluations,
        })
    return {"schema": SCHEMA, "project": project.name, "runs": runs,
            "candidates": candidates, "new_optimization": False,
            "read_only": True}
