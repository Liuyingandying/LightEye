# -*- coding: utf-8 -*-
"""Phase 4 评价：汇总 11 次真实运行 + 基线，生成 comparison.json / comparison.md。"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARENA = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_Optical_Arena"
EV = ROOT / "docs" / "evidence" / "P4"

RUNS = [
    ("G0", "run_01", 1), ("G0", "run_02", 1), ("G0", "run_03", 1), ("G0", "run_04", 1),
    ("G0", "run_01", 2),
    ("G1", "run_01", 1), ("G1", "run_01", 2),
    ("G2", "run_01", 1), ("G2", "run_01", 2),
    ("G3", "run_01", 1), ("G3", "run_01", 2),
]
CONTRACT = {"efl_mm": 50.0, "fno": 5.0, "half_field_deg": 20.0,
            "mtf50_min": 0.2, "distortion_max_pct": 1.0,
            "wavelengths_nm": [486, 588, 656]}


def mtf50_worst(vdir: Path) -> dict:
    ap = vdir / "analyses.json"
    if not ap.exists():
        return {"unknown": True}
    a = json.loads(ap.read_text(encoding="utf-8"))
    worst = None
    for f in (a.get("mtf") or {}).get("fields") or []:
        pairs = [(fq, t) for fq, t in zip(f.get("freq_lpmm") or [],
                                         f.get("T") or []) if fq >= 50]
        if not pairs:
            continue
        fq, t = min(pairs, key=lambda x: x[0])
        if worst is None or t < worst[1]:
            worst = (fq, t, f.get("description"))
    return {"freq_lpmm": worst[0], "T": worst[1], "field": worst[2]} \
        if worst else {"unknown": True}


def seed_params() -> dict:
    text = (ARENA / "seed/seed_cooke_utf8.zmx").read_text(encoding="utf-8")
    vals = {}
    for line in text.splitlines():
        s = line.strip()
        if s.startswith(("CURV", "DISZ", "GLAS", "WAVM")):
            vals.setdefault(s.split()[0], []).append(s)
    return vals


def candidate_delta(cand: Path) -> dict:
    base = seed_params()
    cur = {"CURV": [], "DISZ": [], "GLAS": [], "WAVM": []}
    for line in cand.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        for k in cur:
            if s.startswith(k):
                cur[k].append(s)
    changes = {}
    for k in cur:
        a, b = base.get(k, []), cur[k]
        changed = sum(1 for x, y in zip(a, b) if x != y) + abs(len(a) - len(b))
        if changed:
            changes[k] = changed
    return changes


def main() -> int:
    baseline_dir = sorted((ARENA / "analyses/P4_baseline/versions").glob("*"))[-1]
    bm = json.loads((baseline_dir / "metrics.json").read_text(encoding="utf-8"))
    bo = bm.get("first_order") or {}
    baseline = {
        "label": "seed (UTF-8 baseline ingest)", "version_dir": str(baseline_dir),
        "efl_mm": bo.get("efl"), "working_fno": bo.get("working_fno"),
        "spot_worst_rms_um": bm.get("spot_worst_rms_um"),
        "mtf50": mtf50_worst(baseline_dir),
        "distortion_pct": max((a.get("max_distortion_pct") or 0)
                              for a in bm.get("astigmatism") or []),
        "n_surfaces": bm.get("n_surfaces"), "n_elements": bm.get("n_elements"),
        "total_track_mm": bm.get("total_track_mm"),
        "wavelengths_nm": bm.get("wavelengths_nm"),
        "glasses": bm.get("glasses"),
        "sha256": bm.get("sha256"),
    }

    rows = []
    for g, run, rnd in RUNS:
        evp = EV / f"run_{g}_{run}_r{rnd}.json"
        ev = json.loads(evp.read_text(encoding="utf-8"))
        z = ev.get("zemax") or {}
        m = z.get("metrics") or {}
        files = ev["files"]
        cand = Path(files["candidate"])
        rows.append({
            "group": g, "run": run, "round": rnd,
            "status": ev["final_status"],
            "model_status": (ev.get("model_check") or {}).get("status"),
            "upstream_model_records": ev.get(
                "upstream_model_records", len(ev.get("upstream_models") or [])),
            "candidate_sha256": files["candidate_sha256"],
            "zmx_valid": z.get("exit_code") == 0,
            "efl_mm": m.get("efl_mm"), "working_fno": m.get("working_fno"),
            "spot_worst_rms_um": m.get("spot_worst_rms_um"),
            "mtf50_worst_T": (z.get("mtf50") or {}).get("T"),
            "distortion_pct": m.get("distortion_pct"),
            "n_surfaces": m.get("n_surfaces"), "n_elements": m.get("n_elements"),
            "total_track_mm": m.get("total_track_mm"),
            "wavelengths_nm": m.get("wavelengths_nm"),
            "glasses": m.get("glasses"),
            "param_changes": candidate_delta(cand) if cand.exists() else {},
            "requests": ev.get("requests"),
            "input_tokens": (ev.get("token_usage") or {}).get("inputTokens"),
            "output_tokens": (ev.get("token_usage") or {}).get("outputTokens"),
            "agent_seconds": ev.get("elapsed_agent_s"),
            "zemax_seconds": z.get("elapsed_seconds"),
            "evidence": str(evp),
        })

    # 约束判定
    for r in rows:
        r["constraints"] = {
            "efl_ok": r["efl_mm"] is not None and abs(r["efl_mm"] - 50.0) <= 0.5,
            "fno_ok": r["working_fno"] is not None
            and abs(r["working_fno"] - 5.0) <= 0.1,
            "mtf50_ok": r["mtf50_worst_T"] is not None
            and r["mtf50_worst_T"] >= 0.2,
            "distortion_ok": r["distortion_pct"] is not None
            and r["distortion_pct"] <= 1.0,
            "structure_kept": r["n_surfaces"] == 8 and r["n_elements"] == 3,
        }

    def best(rs):
        valid = [r for r in rs if r["zmx_valid"] and r["spot_worst_rms_um"]]
        return min(valid, key=lambda r: r["spot_worst_rms_um"]) if valid else None

    by_group = {}
    for g in ("G0", "G1", "G2", "G3"):
        rs = [r for r in rows if r["group"] == g]
        by_group[g] = {
            "runs": len(rs),
            "best_by_rms": best(rs) | {} if best(rs) else None,
            "rms_values": [r["spot_worst_rms_um"] for r in rs],
            "mtf50_values": [r["mtf50_worst_T"] for r in rs],
            "requests_total": sum(r["requests"] or 0 for r in rs),
            "input_tokens_total": sum(r["input_tokens"] or 0 for r in rs),
            "output_tokens_total": sum(r["output_tokens"] or 0 for r in rs),
            "agent_seconds_total": round(sum(r["agent_seconds"] or 0 for r in rs), 1),
            "zemax_seconds_total": round(sum(r["zemax_seconds"] or 0 for r in rs), 1),
        }
        if by_group[g]["best_by_rms"]:
            b = by_group[g]["best_by_rms"]
            by_group[g]["best"] = {k: b.get(k) for k in (
                "group", "run", "round", "spot_worst_rms_um", "mtf50_worst_T",
                "distortion_pct", "efl_mm", "working_fno", "candidate_sha256")}

    improvements = []
    for r in rows:
        if r["spot_worst_rms_um"] is not None:
            improvements.append({
                "group": r["group"], "run": r["run"], "round": r["round"],
                "rms_vs_seed_pct": round(
                    (r["spot_worst_rms_um"] / baseline["spot_worst_rms_um"] - 1) * 100, 2),
                "mtf50_vs_seed": (None if r["mtf50_worst_T"] is None
                                  else round(r["mtf50_worst_T"]
                                             - baseline["mtf50"]["T"], 4)),
            })
    beat = [r for r in rows if r["spot_worst_rms_um"] is not None
            and r["spot_worst_rms_um"] < baseline["spot_worst_rms_um"] - 0.01]
    result = {
        "schema": "oda.phase4.comparison/1",
        "baseline": baseline,
        "contract": CONTRACT,
        "rows": rows,
        "by_group": by_group,
        "improvements": improvements,
        "any_candidate_beats_seed_rms": bool(beat),
        "beating_candidates": [{"group": r["group"], "run": r["run"],
                                "round": r["round"],
                                "rms": r["spot_worst_rms_um"]} for r in beat],
        "totals": {
            "runs": len(rows),
            "requests": sum(r["requests"] or 0 for r in rows),
            "input_tokens": sum(r["input_tokens"] or 0 for r in rows),
            "output_tokens": sum(r["output_tokens"] or 0 for r in rows),
            "agent_seconds": round(sum(r["agent_seconds"] or 0 for r in rows), 1),
            "zemax_seconds": round(sum(r["zemax_seconds"] or 0 for r in rows), 1),
        },
        "notes": [
            "mtf50_worst_T 取各视场 >=50 lp/mm 最低频点的最差 T（非单一视场）",
            "round 2 文档覆盖了 round 1 的 rationale/log 文件；候选 ZMX 与 Zemax 测量均保留",
        ],
    }
    outdir = ROOT / "docs" / "evidence" / "P4"
    (outdir / "comparison.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")

    # Markdown 表
    lines = ["# Phase 4 · 四组对比（自动生成）", "",
             f"基线（seed）：RMS {baseline['spot_worst_rms_um']} µm，"
             f"MTF50 worst T {baseline['mtf50'].get('T')}，"
             f"畸变 {baseline['distortion_pct']:.4f}%，"
             f"{baseline['n_surfaces']} 面 / {baseline['n_elements']} 元件", "",
             "| 组 | run | 轮 | ZMX | EFL | F/# | RMS µm | MTF50 T | 畸变 % | 请求 | 输入 tokens | 耗时 s |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(
            f"| {r['group']} | {r['run']} | {r['round']} | "
            f"{'OK' if r['zmx_valid'] else 'FAIL'} | "
            f"{r['efl_mm']:.4f} | {r['working_fno']:.4f} | "
            f"{r['spot_worst_rms_um']:.2f} | "
            f"{(r['mtf50_worst_T'] if r['mtf50_worst_T'] is not None else float('nan')):.4f} | "
            f"{r['distortion_pct']:.4f} | {r['requests']} | {r['input_tokens']} | "
            f"{r['agent_seconds']} |")
    (outdir / "comparison.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"baseline": {k: baseline[k] for k in (
        "spot_worst_rms_um", "n_surfaces", "n_elements")},
        "totals": result["totals"],
        "any_beats": result["any_candidate_beats_seed_rms"],
        "by_group": {g: v["best"].get("spot_worst_rms_um") if v.get("best") else None
                     for g, v in by_group.items()}}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
