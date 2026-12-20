# -*- coding: utf-8 -*-
"""P4-R3 最小评价闭环 CLI。

ZMX + Zemax Bundle + Optiland（自动或已有结果）→ 统一 EvaluationResult。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.evaluation_contract import build_unified  # noqa: E402
from app.open_source_eval import OpenSourceEvaluationAdapter  # noqa: E402


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _sag(radius, sd):
    if radius in (None, 0, float("inf")):
        return 0.0
    if abs(radius) < sd:
        return None
    return radius - math.copysign((radius * radius - sd * sd) ** 0.5, radius)


def zemax_from_bundle(bundle: Path) -> dict:
    m = json.loads((bundle / "metrics.json").read_text(encoding="utf-8"))
    a = json.loads((bundle / "analyses.json").read_text(encoding="utf-8"))
    fo = m.get("first_order") or {}
    worst = None
    for f in (a.get("mtf") or {}).get("fields") or []:
        pairs = [(fq, t) for fq, t in zip(f.get("freq_lpmm") or [],
                                         f.get("T") or []) if fq >= 50]
        if not pairs:
            continue
        fq, t = min(pairs, key=lambda x: x[0])
        if worst is None or t < worst[1]:
            worst = (fq, t)
    astig = m.get("astigmatism") or []
    dist = [x.get("max_distortion_pct") for x in astig
            if x.get("max_distortion_pct") is not None]
    edge_min = None
    osd_path = bundle / "osd.json"
    if osd_path.exists():
        osd = json.loads(osd_path.read_text(encoding="utf-8"))
        surfaces = {s["index"]: s for s in osd.get("surfaces") or []}
        vals = []
        for el in osd.get("elements") or []:
            s1, s2 = surfaces.get(el["first_surface"], {}), surfaces.get(el["last_surface"], {})
            sd = max(float(el.get("semi_diameter") or 0),
                     float(s1.get("semi_diameter") or 0),
                     float(s2.get("semi_diameter") or 0))
            g1, g2 = _sag(s1.get("radius"), sd), _sag(s2.get("radius"), sd)
            if g1 is None or g2 is None:
                vals.append(None); continue
            vals.append(float(el.get("thickness") or 0) + g2 - g1)
        vals = [v for v in vals if v is not None]
        edge_min = min(vals) if vals else None
    return {
        "source_sha256": m.get("sha256"),
        "efl_mm": fo.get("efl"), "working_fno": fo.get("working_fno"),
        "rms_worst_um": m.get("spot_worst_rms_um"),
        "mtf50_T_worst": worst[1] if worst else None,
        "distortion_pct": max(dist) if dist else None,
        "n_surfaces": m.get("n_surfaces"), "n_elements": m.get("n_elements"),
        "glasses": m.get("glasses"), "edge_min_mm": edge_min,
        "bundle": str(bundle),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zmx", required=True)
    ap.add_argument("--osd", required=True)
    ap.add_argument("--zemax-bundle", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--optiland-python")
    ap.add_argument("--optiland-script")
    ap.add_argument("--optiland-result")
    ap.add_argument("--mtf-correlation")
    ap.add_argument("--zemax-mono-mtf")
    ap.add_argument("--baseline")
    args = ap.parse_args()
    zmx = Path(args.zmx)
    digest = sha(zmx)
    z = zemax_from_bundle(Path(args.zemax_bundle))
    if args.zemax_mono_mtf:
        mono = json.loads(Path(args.zemax_mono_mtf).read_text(encoding="utf-8"))
        worst = None
        for f in mono.get("fields") or []:
            pairs = [(fq, t) for fq, t in zip(f.get("freq_lpmm") or [],
                                             f.get("T") or []) if fq >= 50]
            if not pairs:
                continue
            fq, t = min(pairs, key=lambda x: x[0])
            if worst is None or t < worst[1]:
                worst = (fq, t)
        z["mtf50_T_worst_mono"] = worst[1] if worst else None
        z["mono_mtf_source"] = args.zemax_mono_mtf
    if z["source_sha256"] and z["source_sha256"] != digest:
        raise SystemExit(f"Zemax Bundle 源哈希不符：{z['source_sha256']} != {digest}")
    if args.optiland_result:
        o = json.loads(Path(args.optiland_result).read_text(encoding="utf-8"))
    else:
        if not (args.optiland_python and args.optiland_script):
            raise SystemExit("需要 --optiland-result 或 --optiland-python/--optiland-script")
        o = OpenSourceEvaluationAdapter(args.optiland_python,
                                       args.optiland_script).evaluate(
            zmx, args.osd, args.name, Path(args.out).with_suffix(".optiland.json"))
    if o.get("source_zmx_sha256") != digest:
        raise SystemExit("Optiland 结果源哈希不符")
    corr = (json.loads(Path(args.mtf_correlation).read_text(encoding="utf-8"))
            if args.mtf_correlation else None)
    baseline = None
    if args.baseline:
        b = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        if "metrics" in b:
            baseline = {k: b["metrics"].get(k, {}).get("value")
                        for k in ("rms_worst_um", "mtf50_T_worst", "distortion_pct")}
        else:
            baseline = {k: b.get(k) for k in ("rms_worst_um", "mtf50_T_worst",
                                              "distortion_pct")}
    unified = build_unified(digest, z, o, baseline=baseline,
                            mtf_correlation=corr,
                            hard_constraints={"edge_min_mm": z.get("edge_min_mm")})
    unified["inputs"] = {"zmx": str(zmx), "zemax_bundle": args.zemax_bundle,
                         "optiland": {"engine": o.get("engine"),
                                      "version": o.get("engine_version"),
                                      "import_status": o.get("import_status")},
                         "mtf_correlation": args.mtf_correlation,
                         "zemax_mono_mtf": args.zemax_mono_mtf,
                         "baseline": args.baseline}
    out = Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(unified, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"name": args.name, "verdict": unified["verdict"],
                      "overall_status": unified["overall_status"],
                      "mtf_status": unified["mtf_status"],
                      "hard": unified["hard_constraints"]["passed"],
                      "comparison": unified["comparison_to_baseline"],
                      "sha256": unified["result_sha256"]},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
