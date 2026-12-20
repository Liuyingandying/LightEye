# -*- coding: utf-8 -*-
"""P3-8 Phase H：生成 P38 版 Arena manifest（最小适配，不重建 SIDE-01 资产）。"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "evidence" / "P38"
LAB = ROOT.parent / "context_isolation_lab"
ARENA = LAB / "skill_arena"
SIDE01 = ARENA / "manifests" / "SKILL_ARENA_MANIFEST.json"


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main() -> int:
    side01 = json.loads(SIDE01.read_text(encoding="utf-8"))
    matrix = json.loads((OUT / "profile_matrix.json").read_text(encoding="utf-8"))
    model = json.loads((OUT / "model_lock.json").read_text(encoding="utf-8"))
    runs = {}
    for g, ev in {"G0": "run_G0_multiturn.json", "G1": "run_G1_canary.json",
                  "G2": "run_G2_canary.json", "G3": "run_G3_canary.json"}.items():
        runs[g] = json.loads((OUT / ev).read_text(encoding="utf-8"))

    common = {}
    for key, rel in {
        "contract": "common/requirements/design_contract_v1.json",
        "seed_model": "common/input/seed_cooke_optimized.zmx",
        "evaluation": "common/evaluation/evaluation_spec.json",
    }.items():
        p = ARENA / rel
        expect = side01["common"][key]["sha256"]
        common[key] = {"path": str(p), "sha256": sha(p), "expected": expect,
                       "verified": sha(p) == expect}

    groups = {}
    for g in ("G0", "G1", "G2", "G3"):
        local = matrix["skills"][g]["local_skills"]
        groups[g] = {
            "profile": matrix["groups"][g]["home"],
            "profile_group": g,
            "skill": ([{
                "name": s["name"], "directory": s["directory"],
                "skill_md_sha256": s["skill_md_sha256"],
                "license_status": s["license_status"],
                "source_repo": s["source_repo"],
                "source_commit": s["source_commit"],
            } for s in local] or None),
            "system_skill_count": matrix["skills"][g]["system_skill_count"],
            "canary": {
                "kind": runs[g]["kind"],
                "task_id": runs[g]["task_id"],
                "status": runs[g]["final_status"],
                "response": runs[g]["response_text"],
                "requests": (runs[g].get("rollout") or {}).get("requests"),
                "usage": (runs[g].get("rollout") or {}).get("usage_total"),
                "session_id": matrix["groups"][g]["session_id"],
                "marker_found": runs[g].get("marker_found"),
                "two_sequential_reads": runs[g].get("sequential_two_reads"),
            },
            "model_check": {
                "status": model["per_group"][g].get("status"),
                "verified": model["per_group"][g].get("status") == "MODEL_MATCH",
            },
        }

    manifest = {
        "schema": "oda.skill_arena_manifest/2-p38",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "basis": {"side01_manifest": str(SIDE01), "p37_provider": "c45838e"},
        "provider": {
            "identity": "redacted",
            "all_groups_matched": all(g["model_check"]["verified"] for g in groups.values()),
        },
        "cli": {"version": "0.17.1",
                "sha256": "d9afd58d694f98a5279bf548cdc7646413c125762e86730605a6071f9e0346d6",
                "node": "v24.18.0"},
        "profiles": {g: groups[g]["profile"] for g in groups},
        "groups": groups,
        "common": common,
        "execution_contract": {
            "level": "L0_READ_ONLY", "mode": "plan",
            "disallowed_tools": ["Bash", "Edit", "Write", "NotebookEdit", "Agent"],
            "require_model_lock": True,
            "workspace_rule": "每 run 独立 AgentRuns/<task_id>/；Skill 显式暂存到 cwd/.agents/skills",
            "output_dirs": ["output/", "logs/"],
            "evaluation_spec": common["evaluation"]["path"],
            "failure_log": "docs/evidence/P38/run_*.json + task.json",
            "cost_record": "rollout usage_total + docs/evidence/P38/run_*.json",
        },
        "validity": {
            "skills_snapshot": "skills list --json（隔离 HOME，20 条 system-only + 1 条组内）",
            "skill_isolation": "cwd 显式暂存；按 directory + SKILL.md SHA256 区分同名 G1/G2",
            "agent_md_inherited": False,
            "user_scope_skills": False,
            "model_consistency": model["cross_group"],
            "profile_paths_unique": matrix["checks"]["profile_paths_unique"],
            "session_ids_unique": matrix["checks"]["session_ids_unique_and_present"],
        },
        "restrictions": {
            "G1": "NO LICENSE（上游无 LICENSE 文件）：仅本地研究使用，禁止再分发/对外发布",
            "G2": "manifest 声称 MIT，但 vendored 目录无 LICENSE 文件；在取得许可文件前按受限处理",
            "G3": "MIT（LICENSE 文件在目录内）",
        },
        "status": {
            "environment_ready": True,
            "canary_passed": all(v["canary"]["status"] == "SUCCEEDED"
                                 for v in groups.values()),
            "official_arena_run": "NOT_EXECUTED（本阶段只做门口准备）",
            "L1_L2": "DISABLED（OS 隔离未验证）",
        },
    }
    (OUT / "ARENA_MANIFEST_P38.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print("wrote ARENA_MANIFEST_P38.json; common verified:",
          {k: v["verified"] for k, v in common.items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
