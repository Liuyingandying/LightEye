# -*- coding: utf-8 -*-
"""Phase 1.1 Task C: real non-Cooke end-to-end evaluation (read-only).

Runs the existing production chain on an external ZMX:
  ZMX -> Zemax ingest (OSD/layout/metrics) -> Optiland adapter
      -> contract-driven unified evaluation -> Candidate record
      -> independent hash/geometry/metric checks -> repeat ingest.

It never edits the source ZMX and never runs optimization.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import analysis_bundle as AB  # noqa: E402
from app import design_contract as DC  # noqa: E402
from app.candidate_manager import CandidateManager  # noqa: E402
from app.evaluation_service import EvaluationService, make_real_runners  # noqa: E402
from app.zemax_metrics import zemax_from_bundle  # noqa: E402


def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def build_contract() -> dict:
    """Contract from microscope_100x/report_data.json spec, not from this run.

    The only non-spec threshold is explicitly labelled as a Phase 1.1
    validation floor (80% of the documented worst MTF@20 T = 0.187); it is
    NOT a product requirement.
    """
    c = DC.empty_contract()
    c["system_class"] = "microscope_objective"
    c["system_type"] = "显微物镜"
    c["application"] = "100× / NA0.90 干式显微物镜，200 mm 管镜，0.17 mm 盖玻片"
    c["conjugate"] = "finite"
    cells = {
        "na": (0.9, ""),
        "magnification": (-100.0, "×"),
        "object_height_mm": (0.11, "mm"),
        "tube_lens_focal_mm": (200.0, "mm"),
        "cover_glass_mm": (0.17, "mm"),
        "wavelengths_nm": ([486.1327, 546.074, 587.5618, 656.2725], "nm"),
        "mtf_freq_lp_mm": (20.0, "lp/mm"),
    }
    for key, (value, unit) in cells.items():
        c["parameters"][key] = DC.new_cell(
            value, unit, "user_specified",
            "microscope_100x/report_data.json spec（设计规格，非本次测量）",
            confirmed=True)
    c["acceptance"]["criteria"] = [{
        "metric": "mtf",
        "target": "≥0.15",
        "unit": "",
        "source": "phase1_1_validation_floor",
        "note": ("Phase 1.1 验证下限：文档 worst MTF@20 T=0.187 的约 80%；"
                 "仅用于跑通 PASS/FAIL 分支，不是产品验收指标"),
    }]
    c["provenance"] = {
        "parse_source": "manual",
        "parse_model": "",
        "ai_used": False,
        "evidence": "microscope_100x/report_data.json + 工程验收报告（设计规格）",
    }
    return c


def compare_ingests(a: dict, b: dict) -> list[dict]:
    checks = []

    def add(key, x, y, tol=0.0):
        ok = x is not None and y is not None and (
            abs(float(x) - float(y)) <= tol if tol else x == y)
        checks.append({"check": key, "first": x, "second": y, "ok": bool(ok)})

    add("metrics.sha256", a.get("sha256"), b.get("sha256"))
    add("n_surfaces", a.get("n_surfaces"), b.get("n_surfaces"))
    add("n_elements", a.get("n_elements"), b.get("n_elements"))
    add("spot_worst_rms_um", a.get("spot_worst_rms_um"),
        b.get("spot_worst_rms_um"), 1e-9)
    add("mtf_mid_worst_T", a.get("mtf_mid_worst_T"),
        b.get("mtf_mid_worst_T"), 1e-9)
    add("glasses", a.get("glasses"), b.get("glasses"))
    return checks


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zmx", required=True)
    ap.add_argument("--project-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--optiland-python", required=True)
    ap.add_argument("--mtf-freq", type=float, default=20.0)
    args = ap.parse_args()

    zmx = Path(args.zmx).resolve()
    pdir = Path(args.project_dir).resolve()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    pdir.mkdir(parents=True, exist_ok=True)
    before = sha(zmx)

    contract = build_contract()
    contract = DC.save_contract(pdir, contract, "phase1_1_e2e",
                                "non-Cooke microscope E2E contract")
    mgr = CandidateManager(pdir)
    candidate = mgr.create_from_zmx(
        zmx, method="phase1_1_e2e",
        reason="Phase 1.1 non-Cooke E2E: external ZMX copied read-only",
        contract=contract)
    assert sha(zmx) == before, "source ZMX changed during E2E"
    assert candidate["candidate_zmx_sha256"] == before

    ingest, opti = make_real_runners(
        python_exe=sys.executable,
        copilot_root=ROOT / "resources" / "copilot",
        optiland_python=args.optiland_python,
        optiland_script=ROOT / "tools" / "optiland_eval.py",
        mtf_freq_lp_mm=args.mtf_freq)
    svc = EvaluationService(pdir, ingest_runner=ingest, optiland_runner=opti)
    rec = svc.evaluate(candidate["candidate_zmx"], candidate_id=candidate["candidate_id"],
                       contract=contract)
    u = rec["unified"]
    mgr.link_evaluation(
        candidate["candidate_id"], evaluation_id=rec["evaluation_id"],
        evaluation_path=str(pdir / "Evaluations" / rec["evaluation_id"] / "evaluation.json"),
        constraints_pass=u["hard_constraints"]["passed"],
        mtf_status=u["mtf_status"],
        metrics={k: v.get("value") for k, v in u["metrics"].items()},
        contract_rev=contract["version"],
        contract_sha256=u["hard_constraints"].get("contract_sha256", ""))

    bundle = Path(rec["bundle"])
    z = zemax_from_bundle(bundle, mtf_freq_lp_mm=args.mtf_freq)
    osd = json.loads((bundle / "osd.json").read_text(encoding="utf-8"))
    layout = json.loads((bundle / "layout3d.json").read_text(encoding="utf-8"))
    analyses = json.loads((bundle / "analyses.json").read_text(encoding="utf-8"))
    o = json.loads(Path(rec["optiland"]).read_text(encoding="utf-8"))

    # Repeat a completely separate ingest (do not reuse the evaluation bundle).
    repeat_dir = out / "repeat_ingest"
    repeat_bundle = Path(ingest(zmx, repeat_dir))
    repeat_metrics = json.loads((repeat_bundle / "metrics.json").read_text(encoding="utf-8"))
    repeat_osd = json.loads((repeat_bundle / "osd.json").read_text(encoding="utf-8"))
    repeat_layout = json.loads((repeat_bundle / "layout3d.json").read_text(encoding="utf-8"))
    repeat = compare_ingests(
        json.loads((bundle / "metrics.json").read_text(encoding="utf-8")),
        repeat_metrics)
    repeat += [
        {"check": "osd.elements", "first": len(osd["elements"]),
         "second": len(repeat_osd["elements"]),
         "ok": len(osd["elements"]) == len(repeat_osd["elements"])},
        {"check": "osd.cemented_groups", "first": len(osd["cemented_groups"]),
         "second": len(repeat_osd["cemented_groups"]),
         "ok": len(osd["cemented_groups"]) == len(repeat_osd["cemented_groups"])},
        {"check": "layout.solids", "first": len(layout.get("solids") or []),
         "second": len(repeat_layout.get("solids") or []),
         "ok": len(layout.get("solids") or []) == len(repeat_layout.get("solids") or [])},
    ]

    materials = sorted({str(e.get("material")) for e in osd["elements"]
                        if e.get("material")})
    checks = []
    def add(name, ok, detail):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    add("source ZMX unmodified", sha(zmx) == before, before)
    add("candidate SHA == source", candidate["candidate_zmx_sha256"] == before,
        candidate["candidate_zmx_sha256"])
    add("evaluation record SHA == source", rec["source_zmx_sha256"] == before,
        rec["source_zmx_sha256"])
    add("Zemax bundle SHA == source", z.get("source_sha256") == before,
        z.get("source_sha256"))
    add("Optiland SHA == source", o.get("source_zmx_sha256") == before,
        o.get("source_zmx_sha256"))
    add("OSD surfaces == metrics", len(osd["surfaces"]) == z.get("n_surfaces"),
        [len(osd["surfaces"]), z.get("n_surfaces")])
    add("glass segments == solids", len(osd["elements"]) == len(layout.get("solids") or []),
        [len(osd["elements"]), len(layout.get("solids") or [])])
    add("glass materials resolved", set(materials) <= {
        "N-BK7", "K-LAFK58", "K-GFK70", "N-KZFS11", "S-FPL53",
        "FCD1B", "D-LAF50", "BPH50"}, materials)
    add("paraxial EFL Zemax~Optiland",
        abs(float(z["efl_mm"]) - float(o["paraxial_metrics"]["efl_mm"])) <= 0.01,
        [z["efl_mm"], o["paraxial_metrics"]["efl_mm"]])
    add("magnification Zemax~Optiland",
        abs(float(z["magnification"]) - float(o["paraxial_metrics"]["magnification"])) <= 0.01,
        [z["magnification"], o["paraxial_metrics"]["magnification"]])
    add("NA Zemax~Optiland",
        abs(float(z["na"]) - float(o["paraxial_metrics"]["na"])) <= 0.001,
        [z["na"], o["paraxial_metrics"]["na"]])
    z_spot = [x.get("rms_um") for x in json.loads((bundle / "metrics.json").read_text(
        encoding="utf-8")).get("spot_rms_um", [])]
    o_spot = [x.get("rms_um_poly") for x in o["spot_metrics"]["per_field"]]
    add("spot worst |Zemax-Optiland| <= 5%",
        abs(max(z_spot) - max(o_spot)) / max(z_spot) <= 0.05,
        [max(z_spot), max(o_spot)])
    o_mtf = float(o["mtf_metrics"]["fft_mtf"]["worst_T"])
    z_mtf = z.get("mtf_at_req_T_worst")
    add("MTF@req worst |Zemax-Optiland| <= 15%",
        z_mtf is not None and abs(float(z_mtf) - o_mtf) / max(float(z_mtf), 1e-9) <= 0.15,
        [z_mtf, o_mtf])

    result = {
        "schema": "oda.phase1_1_non_cooke_e2e/1",
        "source_zmx": str(zmx),
        "source_zmx_sha256": before,
        "contract": {
            "version": contract.get("version"),
            "sha256": DC.contract_sha256(contract),
            "parameters": {k: v.get("value") for k, v in contract["parameters"].items()},
            "acceptance": contract["acceptance"],
        },
        "candidate": mgr.get(candidate["candidate_id"]),
        "evaluation": {
            "evaluation_id": rec["evaluation_id"],
            "source_zmx_sha256": rec["source_zmx_sha256"],
            "overall_status": u.get("overall_status"),
            "verdict": u.get("verdict"),
            "hard_constraints": u.get("hard_constraints"),
            "metrics": u.get("metrics"),
            "contract_rev": rec.get("contract_rev"),
            "contract_sha256": rec.get("contract_sha256"),
        },
        "zemax": {
            "n_surfaces": z.get("n_surfaces"),
            "n_elements": z.get("n_elements"),
            "glass_segments": len(osd["elements"]),
            "cemented_groups": [
                {"segment_count": g["segment_count"],
                 "materials": g["materials"], "is_cemented": g["is_cemented"]}
                for g in osd["cemented_groups"]],
            "solids": len(layout.get("solids") or []),
            "materials": materials,
            "efl_mm": z.get("efl_mm"),
            "na": z.get("na"),
            "magnification": z.get("magnification"),
            "spot_worst_um": max(z_spot) if z_spot else None,
            "mtf_at_req_T_worst": z_mtf,
            "mtf_at_req_freq_lpmm": args.mtf_freq,
            "field_type": z.get("field_type"),
            "wavelengths_nm": z.get("wavelengths_nm"),
            "cover_glass_mm": z.get("cover_glass_mm"),
            "cover_glass_role": z.get("cover_glass_role"),
            "cover_glass_status": z.get("cover_glass_status"),
            "cover_glass_evidence": z.get("cover_glass_evidence"),
            "wavefront_header": (analyses.get("wavefront") or {}).get("header", []),
            "mtf_field_count": len((analyses.get("mtf") or {}).get("fields", [])),
            "surface_order": [
                {"index": s.get("index"), "type": s.get("type"),
                 "radius": s.get("radius"), "thickness": s.get("thickness"),
                 "material": s.get("material"), "is_stop": s.get("is_stop")}
                for s in osd.get("surfaces", [])],
        },
        "optiland": {
            "import_status": o.get("import_status"),
            "paraxial": o.get("paraxial_metrics"),
            "spot_rms_um": o_spot,
            "mtf_at_req_T_worst": o_mtf,
            "mtf_freq_lpmm": o.get("mtf_metrics", {}).get("mtf_freq_lpmm"),
            "opd_rms_waves": o.get("wavefront_metrics", {}).get("opd_rms_waves"),
            "strehl_ratio": o.get("psf_metrics", {}).get("strehl_ratio"),
            "distortion_pct": o.get("distortion_metrics", {}).get("max_pct"),
            "structure_check": o.get("import_detail", {}).get("structure_check", []),
        },
        "data_sources": {
            "candidate_json": str(pdir / "Candidates" / f"{candidate['candidate_id']}.json"),
            "evaluation_json": str(pdir / "Evaluations" / rec["evaluation_id"] / "evaluation.json"),
            "zemax_bundle": str(bundle),
            "optiland_json": str(rec["optiland"]),
            "repeat_ingest": str(repeat_bundle),
        },
        "checks": checks,
        "repeat_ingest": repeat,
        "all_checks_ok": all(c["ok"] for c in checks) and all(c["ok"] for c in repeat),
        "limitations": [
            "盖玻片厚度 0.17 mm 未由评价管线独立测量 -> contract check UNVERIFIED",
            "MTF/OPD 为 Optiland 单引擎/不同采样口径；仅做一致性对照，未宣称跨引擎 VERIFIED",
            "管镜为理想 Paraxial 面；未验证真实管镜像差",
            "未做公差、无热化、杂散光、镀膜与机械装配",
            "原始 microscopy 分析 metrics.json 的 lens_sha256 与当前 final_100x.zmx 哈希不同；本次以新采集的 metrics.sha256 为准",
        ],
    }
    (out / "e2e_result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({
        "source_sha": before[:12],
        "contract_rev": contract.get("version"),
        "candidate": candidate["candidate_id"],
        "overall_status": u.get("overall_status"),
        "verdict": u.get("verdict"),
        "glass_segments": len(osd["elements"]),
        "groups": len(osd["cemented_groups"]),
        "solids": len(layout.get("solids") or []),
        "checks_ok": result["all_checks_ok"],
        "out": str(out / "e2e_result.json"),
    }, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
