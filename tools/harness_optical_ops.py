# -*- coding: utf-8 -*-
"""Thin reusable optical operations exposed to the Z Code Harness.

These helpers do not decide a design strategy; they simply package existing
real ZOS-API / Optiland capabilities for the harness to call from shell:

  vars     derive an oda.optimizable_vars/1 whitelist from a Zemax OSD
  optimize run the existing real ZOS-API r4 LocalOptimization on a ZMX copy
  evaluate run the existing Optiland independent evaluator on a candidate ZMX

The harness is free to use these helpers, modify their inputs, or write its own
scripts directly with ZOS-API.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def derive_vars(osd: dict) -> dict:
    surfaces = {int(s["index"]): s for s in (osd.get("surfaces") or [])
                if isinstance(s, dict) and s.get("index") is not None}
    if not surfaces:
        raise SystemExit("OSD 没有 surfaces")
    last = max(surfaces)
    cover_first = None
    for idx, s in surfaces.items():
        comment = str(s.get("comment") or "").lower()
        mat = str(s.get("material") or "").upper()
        if mat == "N-BK7" and ("cover" in comment or comment.startswith("cg")
                               or comment.strip() == "cg" or "盖玻片" in comment):
            cover_first = idx
            break
    rows = []
    for idx in sorted(surfaces):
        s = surfaces[idx]
        if idx in (0, last):
            continue
        radius = s.get("radius")
        if isinstance(radius, (int, float)) and not s.get("is_plane"):
            rows.append({"id": f"S{idx}_R", "surface": idx, "cell": "RadiusCell",
                         "kind": "radius", "before": float(radius)})
    for idx in sorted(surfaces):
        s = surfaces[idx]
        if idx in (0, last) or idx + 1 >= last:
            continue
        if cover_first is not None and idx == cover_first:
            continue
        comment = str(s.get("comment") or "").lower()
        if str(s.get("material") or "").upper() == "N-BK7" and (
                "cover" in comment or comment.startswith("cg")
                or comment.strip() == "cg" or "盖玻片" in comment):
            continue
        nxt = surfaces.get(idx + 1) or {}
        is_glass = bool(s.get("material")) or bool(nxt.get("material"))
        if not is_glass:
            continue
        thickness = s.get("thickness")
        if isinstance(thickness, (int, float)) and abs(float(thickness)) > 1e-9:
            rows.append({"id": f"S{idx}_T", "surface": idx, "cell": "ThicknessCell",
                         "kind": "thickness", "before": float(thickness)})
    return {"schema": "oda.optimizable_vars/1", "n": len(rows),
            "variables": rows, "system_class": "",
            "cover_glass_surface_excluded": cover_first,
            "note": "derived from OSD; cover glass thickness excluded"}


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    pv = sub.add_parser("vars")
    pv.add_argument("--osd", required=True)
    pv.add_argument("--out", required=True)
    po = sub.add_parser("optimize")
    po.add_argument("--zmx", required=True)
    po.add_argument("--osd", required=True)
    po.add_argument("--out", required=True)
    po.add_argument("--report", required=True)
    po.add_argument("--var-spec", default="")
    po.add_argument("--variables", default="")
    po.add_argument("--timeout", type=float, default=90.0)
    po.add_argument("--python", default=sys.executable)
    pe = sub.add_parser("evaluate")
    pe.add_argument("--zmx", required=True)
    pe.add_argument("--osd", required=True)
    pe.add_argument("--out", required=True)
    pe.add_argument("--name", default="candidate")
    pe.add_argument("--mtf-freq", type=float, default=20.0)
    pe.add_argument("--optiland-python", default="")
    pe.add_argument("--optiland-script", default=str(HERE / "optiland_eval.py"))
    args = ap.parse_args()

    if args.cmd == "vars":
        osd = json.loads(Path(args.osd).read_text(encoding="utf-8"))
        spec = derive_vars(osd)
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({"ok": True, "n": spec["n"], "out": str(out),
                          "variables": [v["id"] for v in spec["variables"]]},
                         ensure_ascii=False))
        return 0

    if args.cmd == "optimize":
        zmx = Path(args.zmx).resolve()
        osd = Path(args.osd).resolve()
        out = Path(args.out).resolve()
        report = Path(args.report).resolve()
        if out.exists():
            raise SystemExit(f"BLOCKED: 输出已存在（不覆盖）：{out}")
        if report.exists():
            raise SystemExit(f"BLOCKED: 报告已存在（不覆盖）：{report}")
        var_spec = Path(args.var_spec).resolve() if args.var_spec else \
            report.parent / (out.stem + "_var_spec.json")
        osd_doc = json.loads(osd.read_text(encoding="utf-8"))
        spec = derive_vars(osd_doc)
        if args.variables.strip():
            wanted = [x.strip() for x in args.variables.split(",") if x.strip()]
            allowed = {v["id"]: v for v in spec["variables"]}
            bad = [w for w in wanted if w not in allowed]
            if bad:
                raise SystemExit(f"BLOCKED: 变量不在推导白名单：{bad}")
            spec = {**spec, "n": len(wanted),
                    "variables": [allowed[w] for w in wanted]}
        var_spec.parent.mkdir(parents=True, exist_ok=True)
        var_spec.write_text(json.dumps(spec, ensure_ascii=False, indent=1),
                            encoding="utf-8")
        variables = ",".join(v["id"] for v in spec["variables"])
        cmd = [args.python, "-X", "utf8", str(HERE / "r4_optimize_worker.py"),
               "--zmx", str(zmx), "--out", str(out), "--mode", "optimize",
               "--variables", variables, "--var-spec", str(var_spec),
               "--timeout", str(args.timeout), "--report", str(report)]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=args.timeout + 300)
        print(json.dumps({
            "ok": r.returncode == 0 and out.exists(),
            "returncode": r.returncode, "candidate": str(out),
            "candidate_exists": out.exists(),
            "report": str(report), "report_exists": report.exists(),
            "stdout_tail": (r.stdout or "")[-2000:],
            "stderr_tail": (r.stderr or "")[-2000:],
        }, ensure_ascii=False))
        return 0 if (r.returncode == 0 and out.exists()) else 1

    if args.cmd == "evaluate":
        py = args.optiland_python
        if not py:
            raise SystemExit("BLOCKED: --optiland-python 必须提供")
        script = Path(args.optiland_script).resolve()
        cmd = [py, "-X", "utf8", str(script), "--zmx", str(Path(args.zmx).resolve()),
               "--osd", str(Path(args.osd).resolve()), "--out", str(Path(args.out).resolve()),
               "--name", args.name, "--mtf-freq", str(args.mtf_freq)]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=600)
        print(json.dumps({
            "ok": r.returncode == 0 and Path(args.out).exists(),
            "returncode": r.returncode,
            "out": str(args.out), "out_exists": Path(args.out).exists(),
            "stdout_tail": (r.stdout or "")[-2000:],
            "stderr_tail": (r.stderr or "")[-2000:],
        }, ensure_ascii=False))
        return 0 if (r.returncode == 0 and Path(args.out).exists()) else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
