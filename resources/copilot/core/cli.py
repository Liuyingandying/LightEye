# -*- coding: utf-8 -*-
"""Command line entry point for Optical Design Copilot.

    python -m core.cli ingest <model.zmx> [--project ID] [--label L] [--no-3d]
    python -m core.cli list
    python -m core.cli show <project_id> [version_id]
    python -m core.cli compare <project_id> <version_a> <version_b>
    python -m core.cli report <project_id> [version_id]
    python -m core.cli verify <model.zmx>     # read-only sanity check, no ingest
"""
from __future__ import annotations

import argparse
import json
import os
import sys

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import pipeline, report as R


def _print_kpis(m):
    fo = m.get("first_order", {})
    print(f"  面数 / 元件数      : {m.get('n_surfaces')} / {m.get('n_elements')}")
    print(f"  EFL / PMAG        : {fo.get('efl')} mm / {fo.get('pmag')}")
    print(f"  入瞳直径 / F#      : {fo.get('enpd')} mm / {fo.get('working_fno')}")
    print(f"  系统总长           : {m.get('total_track_mm')} mm")
    print(f"  最差 RMS 光斑      : {m.get('spot_worst_rms_um')} µm (视场 {m.get('spot_worst_field')})")
    print(f"  MTF 中频最差 (T)   : {m.get('mtf_mid_worst_T')}")
    print(f"  最大像散           : {m.get('max_astigmatism_mm')} mm")
    print(f"  最大畸变           : {m.get('max_distortion_pct')} %")
    print(f"  玻璃               : {', '.join(m.get('glasses', []))}")


def _broker_ingest(a):
    """Send ingest to the persistent ODA Zemax broker when configured."""
    base = os.environ.get("ODA_ZOS_BROKER_URL", "").strip().rstrip("/")
    token = os.environ.get("ODA_ZOS_BROKER_TOKEN", "")
    if not base or not token:
        return None
    import urllib.error
    import urllib.request
    payload = {
        "zmx_path": os.path.abspath(a.zmx),
        "project_id": a.project, "version_label": a.label,
        "mtf_max": a.mtf_max, "mtf_sample": a.mtf_sample,
        "with_3d": not a.no_3d, "with_layout": not a.no_layout,
        "projects_dir": a.projects_dir,
    }
    req = urllib.request.Request(
        base + "/ingest", data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST", headers={"Content-Type": "application/json",
                                "X-ODA-Token": token})
    try:
        with urllib.request.urlopen(req, timeout=900) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            err = json.loads(exc.read().decode("utf-8")).get("error")
        except Exception:
            err = str(exc)
        raise RuntimeError(f"Zemax broker ingest failed: {err}") from exc
    if not isinstance(data, dict) or not data.get("ok"):
        raise RuntimeError(f"Zemax broker ingest failed: {(data or {}).get('error')}")
    return data.get("result") or {}


def cmd_ingest(a):
    r = _broker_ingest(a)
    if r is None:
        r = pipeline.ingest(a.zmx, project_id=a.project, version_label=a.label,
                            mtf_max=a.mtf_max, mtf_sample=a.mtf_sample,
                            with_3d=not a.no_3d,
                            with_layout=not a.no_layout,
                            projects_dir=a.projects_dir)
    print("\n=== 采集完成 ===")
    print(f"  项目 / 版本 : {r['project_id']} / {r['version_id']}")
    print(f"  目录        : {r['dir']}")
    _print_kpis(r["metrics"])
    if not a.no_report:
        print(f"  报告        : {R.build_report(r['project_id'], r['version_id'])}")


def _broker_backfill(a):
    base = os.environ.get("ODA_ZOS_BROKER_URL", "").strip().rstrip("/")
    token = os.environ.get("ODA_ZOS_BROKER_TOKEN", "")
    if not base or not token:
        return None
    import urllib.error
    import urllib.request
    payload = {"version_dir": os.path.abspath(a.version_dir)}
    req = urllib.request.Request(
        base + "/backfill", data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST", headers={"Content-Type": "application/json",
                                "X-ODA-Token": token})
    try:
        with urllib.request.urlopen(req, timeout=900) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            err = json.loads(exc.read().decode("utf-8")).get("error")
        except Exception:
            err = str(exc)
        raise RuntimeError(f"Zemax broker backfill failed: {err}") from exc
    if not isinstance(data, dict) or not data.get("ok"):
        raise RuntimeError(f"Zemax broker backfill failed: {(data or {}).get('error')}")
    return data.get("result") or {}


def cmd_backfill(a):
    r = _broker_backfill(a)
    if r is None:
        r = pipeline.backfill_version(a.version_dir)
    print(json.dumps(r, ensure_ascii=False, indent=1))


def cmd_list(a):
    projs = pipeline.list_projects()
    if not projs:
        print("（没有项目）")
        return
    for p in projs:
        print(f"\n■ {p['project_id']}  —  {p.get('title', '')}")
        for v in p["versions"]:
            print(f"    {v['version_id']:<34} 面={v['n_surfaces']:<3} "
                  f"spot={v.get('spot_worst_rms_um')} µm  "
                  f"MTF={v.get('mtf_mid_worst_T')}  "
                  f"像散={v.get('max_astigmatism_mm')} mm  "
                  f"({v.get('elapsed_s')} s)")


def cmd_show(a):
    rec = pipeline.load_version(a.project_id, a.version_id)
    print(f"项目 {a.project_id} / 版本 {rec['version']['version_id']}")
    print(f"目录 {rec['dir']}\n")
    _print_kpis(rec["metrics"])
    print("\n--- 处方 ---")
    with open(os.path.join(rec["dir"], "prescription.txt"), encoding="utf-8") as fh:
        print(fh.read())


def cmd_compare(a):
    c = pipeline.compare_versions(a.project_id, a.version_a, a.version_b)
    print(f"{a.project_id}: {a.version_a}  →  {a.version_b}\n")
    print(f"{'指标':<28} {'A':>14} {'B':>14} {'Δ':>14}")
    print("-" * 74)
    for r in c["metrics"]:
        if r["delta"] is None:
            continue
        print(f"{r['metric']:<28} {str(r['a']):>14} {str(r['b']):>14} {str(r['delta']):>14}")
    print(f"\n面型变化：{len(c['surface_diff'])} 个面")
    for s in c["surface_diff"]:
        if s["change"] == "modified":
            parts = ", ".join(f"{k}: {v['a']:.6g}→{v['b']:.6g}"
                              for k, v in s["fields"].items()
                              if isinstance(v["a"], (int, float)))
            print(f"  面 {s['index']:>3}: {parts}")
        else:
            print(f"  面 {s['index']:>3}: {s['change']}")


def cmd_report(a):
    print(R.build_report(a.project_id, a.version_id))


def cmd_verify(a):
    """Read-only check: load the model, extract everything, print, touch nothing."""
    from core import zos_session as Z, osd as OSD, analyses as AN, geometry3d as G

    with Z.ModelWorkspace(a.zmx) as ws:
        osd = OSD.build_osd(ws.system, source_path=a.zmx, sha256=ws.src_sha256)
        print(OSD.prescription_table(osd))
        print("\n一阶量:", json.dumps(osd["system"]["first_order"], indent=1, ensure_ascii=False))
        with Z.scratch_dir("verify") as scratch:
            ana = AN.collect_all(ws.system, scratch, with_layout=False)
        print("\nMTF 系列数:", len(ana.get("mtf", {}).get("fields", [])))
        print("场曲系列数:", len(ana.get("fcd", {}).get("series", [])))
        print("点列图视场:", len(ana.get("spot", {}).get("fields", [])))
        lay = G.build_layout(ws.system, n_radial=6, n_theta=24, n_rings=2, n_arms=4)
        v = G.verify_against_zemax(ws.system, lay)
        print("\n三维重建校验:", json.dumps(v, ensure_ascii=False))
        print("\n源模型未被修改:", ws.original_unchanged())


def main(argv=None):
    p = argparse.ArgumentParser(prog="odc", description="Optical Design Copilot CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("ingest", help="采集一个 .zmx 模型")
    s.add_argument("zmx")
    s.add_argument("--project", default=None)
    s.add_argument("--label", default=None)
    s.add_argument("--mtf-max", type=float, default=None)
    s.add_argument("--mtf-sample", default=None,
                   help="FFT MTF 采样尺寸（如 S_256x256），用于跨引擎同口径评价")
    s.add_argument("--no-3d", action="store_true")
    s.add_argument("--no-layout", action="store_true")
    s.add_argument("--no-report", action="store_true")
    s.add_argument("--projects-dir", default=None,
                   help="覆盖默认工作区的 Projects 输出目录")
    s.set_defaults(func=cmd_ingest)

    s = sub.add_parser("backfill", help="为已有版本补齐缺失的真实分析数据")
    s.add_argument("--version-dir", required=True)
    s.set_defaults(func=cmd_backfill)

    s = sub.add_parser("list", help="列出所有项目与版本")
    s.set_defaults(func=cmd_list)

    s = sub.add_parser("show", help="显示一个版本")
    s.add_argument("project_id")
    s.add_argument("version_id", nargs="?")
    s.set_defaults(func=cmd_show)

    s = sub.add_parser("compare", help="比较两个版本")
    s.add_argument("project_id")
    s.add_argument("version_a")
    s.add_argument("version_b")
    s.set_defaults(func=cmd_compare)

    s = sub.add_parser("report", help="生成 HTML 报告")
    s.add_argument("project_id")
    s.add_argument("version_id", nargs="?")
    s.set_defaults(func=cmd_report)

    s = sub.add_parser("verify", help="只读校验一个模型（不落盘）")
    s.add_argument("zmx")
    s.set_defaults(func=cmd_verify)

    a = p.parse_args(argv)
    a.func(a)


if __name__ == "__main__":
    main()
    # ZOS-API/pythonnet RCW finalization can block interpreter shutdown even
    # after all outputs are written and flushed. All ingest outputs are on
    # disk by this point, so exit deterministically.
    try:
        sys.stdout.flush()
    except Exception:
        pass
    os._exit(0)
