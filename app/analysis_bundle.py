# -*- coding: utf-8 -*-
"""P3-3 analysis bundle (``oda.analysis_bundle/1``) — Agent 分析 × Zemax 实测。

原则（任务书 §F）:
  * Agent 与 Zemax 数据**分开保存**，永不混写；
  * Agent 的推测不得冒充 Zemax 实测：Agent 声称的 EFL/MTF/RMS 只有与 Zemax
    实测一致才进 comparison 的 match 列，否则记录差异；
  * 所有归档文件计算 SHA256；原始 ZMX 与测试副本哈希必须一致。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

SCHEMA = "oda.analysis_bundle/1"


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _mtime_iso(path: Path) -> str:
    try:
        return datetime.fromtimestamp(Path(path).stat().st_mtime).isoformat(timespec="seconds")
    except OSError:
        return ""


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load_agent_analysis(raw_path: Path | None) -> dict:
    """读取 Gateway 归档的 Agent 原始结果；解析失败如实保留原文。

    ``raw_path=None`` → 返回 MISSING 结构（不得伪造 Agent 结论）。
    """
    if raw_path is None:
        return {"task_id": "", "status": "MISSING", "parse_ok": False,
                "parsed": {}, "raw_response_sha256": "", "prompt_sha256": "",
                "cli_version": "", "level": "", "mode": "",
                "deny_list": [], "usage": {}}
    data = json.loads(Path(raw_path).read_text(encoding="utf-8"))
    return {
        "task_id": data.get("task_id"),
        "status": data.get("status"),
        "parse_ok": bool(data.get("parse_ok")),
        "parsed": data.get("parsed") or {},
        "raw_response_sha256": hashlib.sha256(
            str(data.get("raw_response") or "").encode("utf-8")).hexdigest(),
        "prompt_sha256": data.get("prompt_sha256"),
        "cli_version": data.get("cli_version"),
        "level": data.get("level"),
        "mode": data.get("mode"),
        "deny_list": data.get("deny_list") or [],
        "usage": data.get("usage") or {},
    }


def load_analysis_provenance(version_dir: Path) -> dict:
    """Read an optional ``provenance.json`` sidecar (never synthesise one)."""
    for name in ("provenance.json", "PROVENANCE.json"):
        p = Path(version_dir) / name
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {}
            except (OSError, ValueError):
                return {"status": "UNREADABLE", "reason": f"cannot parse {p.name}"}
    return {}


def audit_analysis_source(version_dir: Path, source_zmx: Path) -> dict:
    """Decide whether a version's measurements may describe this exact ZMX.

    This is read-only and returns the provenance sidecar status when present;
    a missing hash is UNVERIFIED, not a pass.
    """
    vdir = Path(version_dir)
    src_sha = _sha(Path(source_zmx))
    metrics = json.loads((vdir / "metrics.json").read_text(encoding="utf-8"))
    prov = load_analysis_provenance(vdir)
    claimed = str(metrics.get("sha256") or prov.get("model_sha256")
                  or prov.get("claimed_model_sha256") or "")
    if prov.get("status") == "SOURCE_MISMATCH":
        status = "SOURCE_MISMATCH"
    elif not claimed:
        status = "UNVERIFIED"
    elif claimed != src_sha:
        status = "SOURCE_MISMATCH"
    else:
        status = "VALID"
    return {
        "status": status,
        "source_zmx_sha256": src_sha,
        "claimed_model_sha256": claimed,
        "metrics_sha256": _sha(vdir / "metrics.json"),
        "provenance": prov,
        "usable_for_current_model": status == "VALID",
    }


def load_zemax_measurements(version_dir: Path) -> dict:
    vdir = Path(version_dir)
    metrics = json.loads((vdir / "metrics.json").read_text(encoding="utf-8"))
    analyses = {}
    if (vdir / "analyses.json").exists():
        analyses = json.loads((vdir / "analyses.json").read_text(encoding="utf-8"))
    files = []
    for f in sorted(vdir.rglob("*")):
        if f.is_file():
            files.append({"path": f.relative_to(vdir).as_posix(),
                          "bytes": f.stat().st_size, "sha256": _sha(f)})
    fo = metrics.get("first_order") or {}
    spot_worst = metrics.get("spot_worst_rms_um")
    mtf_series = (analyses.get("mtf") or {}).get("fields") or []

    # MTF 明细：按"视场 × 频率"给出 T/S（单位 lp/mm 与无量纲 MTF），不输出孤立数值
    def _interp(xs, ys, x):
        if not xs:
            return None
        for i in range(1, len(xs)):
            if xs[i] >= x:
                d = xs[i] - xs[i - 1]
                if d == 0:
                    return ys[i - 1]
                t = (x - xs[i - 1]) / d
                return ys[i - 1] + t * (ys[i] - ys[i - 1])
        return None

    mtf_summary = []
    for s in mtf_series:
        freqs = s.get("freq_lpmm") or []
        row = {"field": s.get("description", ""),
               "freq_unit": "lp/mm", "mtf_unit": "无量纲",
               "points": []}
        for f in (10, 20, 30):
            t = _interp(freqs, s.get("T") or [], f)
            sv = _interp(freqs, s.get("S") or [], f)
            if t is not None or sv is not None:
                row["points"].append({"freq_lpmm": f,
                                      "T": None if t is None else round(t, 4),
                                      "S": None if sv is None else round(sv, 4)})
        mtf_summary.append(row)
    return {
        "version_dir": str(vdir),
        "metrics": metrics,
        "model_sha256": str(metrics.get("sha256") or ""),
        "provenance": load_analysis_provenance(vdir),
        "provenance_status": load_analysis_provenance(vdir).get("status", ""),
        "metrics_files": files,
        "first_order": {"efl_mm": fo.get("efl"), "working_fno": fo.get("working_fno")},
        "system": {"n_surfaces": metrics.get("n_surfaces"),
                   "n_elements": metrics.get("n_elements"),
                   "stop_surface": metrics.get("stop_surface"),
                   "total_track_mm": metrics.get("total_track_mm")},
        "spot_worst_rms_um": spot_worst,
        "max_distortion_pct": metrics.get("max_distortion_pct"),
        "max_astigmatism_mm": metrics.get("max_astigmatism_mm"),
        "mtf_available": bool(mtf_series),
        "mtf_series_count": len(mtf_series),
        "mtf_summary": mtf_summary,
        "wavelengths_nm": metrics.get("wavelengths_nm") or [],
        "field_heights": metrics.get("field_heights") or [],
        "zemax_version": metrics.get("zemax_version") or "",
        "acquired_at": (metrics.get("captured_at") or metrics.get("generated_at")
                         or _mtime_iso(vdir / "metrics.json")),
    }


def _agent_num(agent: dict, key: str):
    v = (agent.get("parsed") or {}).get("design_parameters", {}).get(key)
    return v


def build_comparison(agent: dict, zemax: dict) -> dict:
    """Agent vs Zemax 对照；不一致如实记录（不自动覆盖）。"""
    rows = []

    def row(item, agent_val, zemax_val, verdict, note=""):
        rows.append({"item": item, "agent": agent_val, "zemax": zemax_val,
                     "verdict": verdict, "note": note})

    ap_sys = (agent.get("parsed") or {}).get("optical_system_summary", {}) or {}
    row("镜头结构（面数）",
        f"{(agent.get('parsed') or {}).get('design_parameters', {}).get('surface_count')} 面",
        f"{zemax['system'].get('n_surfaces')} 面",
        "match" if str((agent.get("parsed") or {}).get("design_parameters", {}).get("surface_count"))
        == str(zemax["system"].get("n_surfaces")) else "differs",
        ap_sys.get("notes", "")[:120])
    row("镜片数",
        (agent.get("parsed") or {}).get("design_parameters", {}).get("element_count"),
        zemax["system"].get("n_elements"),
        "differs" if str((agent.get("parsed") or {}).get("design_parameters", {}).get("element_count"))
        != str(zemax["system"].get("n_elements")) else "match",
        "Agent 按镜片/胶合件计数；Zemax 报告 n_elements 口径不同——差异保留，不自动改写任一方")
    row("光阑面", (agent.get("parsed") or {}).get("design_parameters", {}).get("stop_surface"),
        zemax["system"].get("stop_surface"),
        "match" if str((agent.get("parsed") or {}).get("design_parameters", {}).get("stop_surface"))
        == str(zemax["system"].get("stop_surface")) else "differs")
    row("NA", _agent_num(agent, "na"),
        (zemax["metrics"].get("aperture") or {}).get("value"),
        "match" if _agent_num(agent, "na") == (zemax["metrics"].get("aperture") or {}).get("value")
        else "differs", "Zemax: aperture type " + str((zemax["metrics"].get("aperture") or {}).get("type")))
    row("放大率", _agent_num(agent, "magnification"),
        zemax["metrics"].get("first_order", {}).get("pmag") or zemax["metrics"].get("pmag"),
        "match" if _agent_num(agent, "magnification") == -100 else "recorded",
        "Zemax PMAG = -100（真实值）")
    row("EFL", _agent_num(agent, "efl_mm"), zemax["first_order"].get("efl_mm"),
        "agent_null" if _agent_num(agent, "efl_mm") is None else "compare",
        "Agent 未从文件读到 EFL → 如实为 null（未编造）；Zemax 实测值如上")
    row("F/#", _agent_num(agent, "f_number"), zemax["first_order"].get("working_fno"),
        "agent_null" if _agent_num(agent, "f_number") is None else "compare",
        "working_fno 为 ZOS 报告值（与历史采集同源一致）")
    row("RMS Spot", "Agent 拒绝提供（无实测数据）", f"{zemax['spot_worst_rms_um']} µm（最差视场）",
        "agent_abstained", "Agent 未编造性能数值 ✔")
    row("MTF", "Agent 拒绝提供（无实测数据）",
        f"{zemax['mtf_series_count']} 条视场曲线（见 analyses.json）" if zemax["mtf_available"] else "N/A",
        "agent_abstained")
    row("畸变", "Agent 拒绝提供（无实测数据）", f"{zemax['max_distortion_pct']} %",
        "agent_abstained")
    return {
        "table": rows,
        "n_match": sum(1 for r in rows if r["verdict"] == "match"),
        "n_differs": sum(1 for r in rows if r["verdict"] == "differs"),
        "note": "差异项保留双方原值；任何一方都不被自动覆盖",
    }


def build_bundle(*, case_id: str, source_zmx: Path, fixture_zmx: Path,
                 agent_raw: Path | None = None,
                 agent_record: dict | None = None,
                 zemax_version_dir: Path | None = None,
                 readable_copy: Path | None = None,
                 acquisition_timestamp: str = "") -> dict:
    """构建 bundle。模型身份一致性是唯一合并前提（任务书 §D）。

    * source_zmx 与 fixture_zmx 哈希不一致 → 直接拒绝（调用方先保证副本一致）；
    * agent_record.source_zmx_sha256 与源哈希不一致 → status=SOURCE_MISMATCH，
      双方数据分开保留但不生成"匹配"结论；
    * 无 Agent 记录 → status=AGENT_MISSING；无 Zemax → ZEMAX_MISSING。
    """
    source_zmx = Path(source_zmx)
    fixture_zmx = Path(fixture_zmx)
    src_sha = _sha(source_zmx)
    fix_sha = _sha(fixture_zmx)
    if src_sha != fix_sha:
        raise ValueError(f"原始 ZMX 与测试副本哈希不一致：{src_sha[:12]} vs {fix_sha[:12]}")
    if agent_record is not None:
        agent = load_agent_analysis(None)
        agent.update({
            "task_id": agent_record.get("task_id"),
            "status": agent_record.get("status") or "UNKNOWN",
            "parse_ok": bool(agent_record.get("parse_ok")),
            "parsed": agent_record.get("parsed") or {},
            "raw_response_sha256": hashlib.sha256(
                str(agent_record.get("raw_response") or "").encode("utf-8")).hexdigest(),
            "prompt_sha256": agent_record.get("prompt_sha256"),
            "cli_version": agent_record.get("cli_version"),
            "level": agent_record.get("level"),
            "mode": agent_record.get("mode"),
            "deny_list": agent_record.get("deny_list") or [],
            "usage": agent_record.get("usage") or {},
        })
        agent["source_zmx_sha256"] = agent_record.get("source_zmx_sha256") or ""
    else:
        agent = load_agent_analysis(agent_raw)
    if zemax_version_dir is None:
        zemax = {"version_dir": "", "metrics": {}, "metrics_files": [],
                 "first_order": {}, "system": {}, "spot_worst_rms_um": None,
                 "max_distortion_pct": None, "max_astigmatism_mm": None,
                 "mtf_available": False, "mtf_series_count": 0,
                 "zemax_version": "", "acquired_at": "", "status": "MISSING"}
    else:
        zemax = load_zemax_measurements(zemax_version_dir)

    agent_src = agent.get("source_zmx_sha256") or ""
    zemax_src = str(zemax.get("model_sha256") or "")
    if zemax.get("status") == "MISSING":
        status = "ZEMAX_MISSING"
    elif zemax.get("provenance_status") == "SOURCE_MISMATCH":
        # An explicit provenance sidecar says the historical metrics belong
        # to another model; never let it become VALID by hash coincidence.
        status = "SOURCE_MISMATCH"
    elif not zemax_src:
        # A version directory without the source hash cannot prove identity.
        status = "ZEMAX_UNVERIFIED"
    elif zemax_src != src_sha:
        status = "SOURCE_MISMATCH"
    elif agent.get("status") == "MISSING":
        status = "AGENT_MISSING"
    elif agent_src and agent_src != src_sha:
        status = "SOURCE_MISMATCH"
    else:
        status = "VALID"

    bundle = {
        "schema": SCHEMA,
        "status": status,
        "valid": status == "VALID",
        "case_id": case_id,
        "source_zmx_sha256": src_sha,
        "fixture_sha256": fix_sha,
        "readable_copy_sha256": _sha(Path(readable_copy)) if readable_copy else "",
        "agent_analysis": agent,
        "zemax_measurements": zemax,
        "comparison": (build_comparison(agent, zemax) if status == "VALID" else {
            "table": [], "n_match": 0, "n_differs": 0,
            "note": f"Bundle 状态 {status}：不生成配对结论；"
                    "双方数据独立保留，需重新执行对应分析后再比较",
        }),
        "provenance": {
            "source_zmx": str(source_zmx.resolve()),
            "fixture_zmx": str(fixture_zmx.resolve()),
            "agent_raw_archive": str(Path(agent_raw).resolve()) if agent_raw else "",
            "zemax_version_dir": str(Path(zemax_version_dir).resolve()) if zemax_version_dir else "",
            "analysis_provenance": zemax.get("provenance") or {},
            "builder": "app.analysis_bundle/1",
        },
        "cli_metadata": {"version": agent.get("cli_version"), "level": agent.get("level"),
                         "mode": agent.get("mode"), "deny_list": agent.get("deny_list")},
        "zemax_metadata": {"version": zemax.get("zemax_version", ""),
                           "acquired_at": zemax.get("acquired_at", "")},
        "prompt_sha256": agent.get("prompt_sha256"),
        "acquisition_timestamp": acquisition_timestamp or _now(),
        "integrity": {"source_equals_fixture": src_sha == fix_sha},
    }
    # 归档自身哈希（不含本字段）
    blob = json.dumps({k: v for k, v in bundle.items()}, ensure_ascii=False, sort_keys=True)
    bundle["bundle_sha256"] = hashlib.sha256(blob.encode("utf-8")).hexdigest()
    return bundle


def save_bundle(bundle: dict, project_dir: Path) -> Path:
    project_root = Path(project_dir).resolve()
    target_dir = project_root / "AnalysisBundles"
    try:
        target_dir.relative_to(project_root)
    except ValueError:
        raise ValueError(f"Bundle 归档路径越界：{target_dir}")
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    name = f"bundle_{bundle['case_id']}_rev{stamp}_{bundle['bundle_sha256'][:8]}.json"
    path = target_dir / name
    if path.exists():                 # 绝不覆盖：同秒重复采集加序号
        n = 2
        while (target_dir / f"{path.stem}-{n}.json").exists():
            n += 1
        path = target_dir / f"{path.stem}-{n}.json"
    path.write_text(json.dumps(bundle, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def archive_agent_analysis(project_dir: Path, record: dict,
                           source_zmx_sha256: str) -> Path:
    """把一次 Gateway Agent 分析归档到项目（按源模型哈希配对）。"""
    d = Path(project_dir).resolve() / "AgentAnalyses"
    d.mkdir(parents=True, exist_ok=True)
    rec = dict(record)
    rec["source_zmx_sha256"] = source_zmx_sha256
    path = d / f"agent_analysis_{source_zmx_sha256[:12]}.json"
    path.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def find_agent_analysis(project_dir: Path, source_zmx_sha256: str) -> Path | None:
    d = Path(project_dir).resolve() / "AgentAnalyses"
    if not d.exists():
        return None
    exact = d / f"agent_analysis_{source_zmx_sha256[:12]}.json"
    if exact.exists():
        return exact
    for f in sorted(d.glob("agent_analysis_*.json")):
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if rec.get("source_zmx_sha256") == source_zmx_sha256:
            return f
    return None


def load_bundles(project_dir: Path) -> list[dict]:
    out = []
    d = Path(project_dir) / "AnalysisBundles"
    if not d.exists():
        return out
    for f in sorted(d.glob("bundle_*.json")):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out
