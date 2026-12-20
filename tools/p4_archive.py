# -*- coding: utf-8 -*-
"""Phase 4 归档：把运行证据、对比与报告写入 Arena 目录树 + 更新 manifest。"""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARENA = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_Optical_Arena"
EV = ROOT / "docs" / "evidence" / "P4"


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main() -> int:
    comp = json.loads((EV / "comparison.json").read_text(encoding="utf-8"))
    for d in ("comparison", "evidence", "final_report"):
        (ARENA / d).mkdir(parents=True, exist_ok=True)
    shutil.copy2(EV / "comparison.json", ARENA / "comparison/comparison.json")
    shutil.copy2(EV / "comparison.md", ARENA / "comparison/comparison.md")

    # 每 run 的 reports/report.json
    for r in comp["rows"]:
        base = ARENA / r["group"] / r["run"]
        rep = base / "reports"
        rep.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": "oda.phase4.run_report/1",
            "group": r["group"], "run": r["run"], "round": r["round"],
            "candidate": str(base / "candidates" / f"candidate_{r['round']:03d}.zmx"),
            "candidate_sha256": r["candidate_sha256"],
            "zmx_valid": r["zmx_valid"],
            "metrics": {k: r[k] for k in (
                "efl_mm", "working_fno", "spot_worst_rms_um", "mtf50_worst_T",
                "distortion_pct", "n_surfaces", "n_elements", "total_track_mm",
                "wavelengths_nm", "glasses")},
            "constraints": r["constraints"],
            "model_status": r["model_status"],
            "upstream_model_record_present": bool(r.get("upstream") or r.get("upstream_model_records")),
            "requests": r["requests"], "input_tokens": r["input_tokens"],
            "output_tokens": r["output_tokens"],
            "agent_seconds": r["agent_seconds"], "zemax_seconds": r["zemax_seconds"],
            "param_changes": r["param_changes"],
            "analysis_dir": str(base / "analyses" / f"round{r['round']}"),
        }
        (rep / "report.json").write_text(json.dumps(payload, ensure_ascii=False,
                                                    indent=1), encoding="utf-8")

    # 证据副本
    for f in sorted(EV.glob("*.json")):
        shutil.copy2(f, ARENA / "evidence" / f.name)

    # 报告副本（若已生成）
    for name in ("P4_ARENA_REPORT.md", "P4_COMPARISON.md", "P4_COST_REPORT.md",
                 "P4_FAILURE_CASES.md", "P4_REPRODUCE.md", "P4_FINAL_REPORT.md"):
        src = EV / name
        if src.exists():
            shutil.copy2(src, ARENA / "final_report" / name)

    # manifest 更新
    mp = ARENA / "manifest.json"
    m = json.loads(mp.read_text(encoding="utf-8"))
    m["results"] = {
        "baseline": comp["baseline"],
        "runs": {f"{r['group']}/{r['run']}/r{r['round']}": {
            "candidate_sha256": r["candidate_sha256"], "zmx_valid": r["zmx_valid"],
            "efl_mm": r["efl_mm"], "working_fno": r["working_fno"],
            "spot_worst_rms_um": r["spot_worst_rms_um"],
            "mtf50_worst_T": r["mtf50_worst_T"],
            "distortion_pct": r["distortion_pct"],
            "model_status": r["model_status"],
            "upstream_model_record_present": bool(r.get("upstream") or r.get("upstream_model_records")),
        } for r in comp["rows"]},
        "totals": comp["totals"],
        "any_candidate_beats_seed_rms": comp["any_candidate_beats_seed_rms"],
    }
    m["model_identity"] = {
        "identity": "redacted",
        "all_runs_matched": bool(comp["rows"]) and all(
            r.get("model_status") == "MODEL_MATCH" for r in comp["rows"]),
    }
    m["security"] = {
        "level": "L1_ASSET_PROTECTED", "os_sandbox": False,
        "seed_sha256": m["seed"]["sha256"],
        "seed_write_denied": True,
        "original_seed_sha256": m["seed"]["sha256"],
    }
    m["archived_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    m["hashes"] = {str(p.relative_to(ARENA)): sha(p)
                   for p in ARENA.rglob("*")
                   if p.is_file() and p.name != "manifest.json"}
    mp.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    print("archived runs:", len(comp["rows"]), "files hashed:", len(m["hashes"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
