# -*- coding: utf-8 -*-
"""Phase 3 design task: the one place a closed-loop run's inputs are frozen.

A task is *provisioning only* — it never executes anything.  Execution lives in
``app.auto_design.AutoDesignService`` (single execution entry point).

    <project>/Workflows/<task_id>/
        task.json              seed/contract/budget/variable manifest
        contract.json          Design Contract v2 snapshot (frozen for this run)
        seed/seed.zmx          read-only copy of the validated seed
        seed/metrics.json      Zemax measurements of the seed (if bundled)
        seed/analyses.json     Zemax analyses of the seed (if bundled)
        seed/osd.json          surface/material/stop/wavelength/field data
        seed/seed_report.json  seed↔contract readiness evidence

Honesty rules:
  * a seed whose measured identity disagrees with the contract is BLOCKED;
  * a seed without a measurement bundle is UNVERIFIED (never silently PASS);
  * the optimizable-variable whitelist is recorded before the Agent runs.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import time
from datetime import datetime
from pathlib import Path

from . import asset_guard
from . import contract_service
from . import design_contract as DC
from .evaluation_contract import contract_checks
from .zemax_metrics import zemax_from_bundle

SCHEMA = "oda.design_task/1"
BUNDLE_FILES = ("metrics.json", "analyses.json", "osd.json")

DEFAULT_BUDGET = {
    "llm_requests": 1,       # one Agent request per single-round run
    "optimizations": 1,      # one deterministic candidate build
    "evaluations": 1,        # one independent dual-engine evaluation
}

TERMINAL_TASK_STATES = ("DECIDED", "FAILED", "CANCELLED")


class TaskError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sha(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def atomic_json(path: Path, data: dict, *, retries: int = 12) -> None:
    """Write JSON atomically, tolerating transient Windows rename locks.

    ``os.replace`` fails with WinError 5 when another process (backup agent,
    antivirus, an external reader) holds a handle without FILE_SHARE_DELETE.
    That must never abort a run: retry with backoff, then fall back to an
    in-place write so the state stays current.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=1)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    for attempt in range(retries):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            time.sleep(0.05 * (attempt + 1))
    path.write_text(text, encoding="utf-8")
    try:
        tmp.unlink()
    except OSError:
        pass


def _atomic(path: Path, data: dict) -> None:
    atomic_json(path, data)


# --------------------------------------------------------------------------- #
# task contract used by the Phase 3 Cooke acceptance task
# --------------------------------------------------------------------------- #
def cooke_contract(text: str = "设计一个 50 mm、F/5、半视场 20° 的可见光 Cooke 三片式成像物镜") -> dict:
    """Design Contract v2 for the validated Cooke task.

    Every cell carries its evidence; nothing is invented beyond the task
    statement and the measured seed.  There is deliberately **no** spot-RMS or
    MTF acceptance criterion here: the task statement does not set one, and
    inventing one would silently change the design requirement.
    """
    c = DC.empty_contract()
    parsed = contract_service.dispatch("parse", {"text": text})
    if parsed.get("ok"):
        c = parsed["contract"]
    cells = [
        {"key": "system_type", "value": "成像物镜", "unit": "",
         "source": "measured", "evidence": "Seed design / task statement"},
        {"key": "conjugate", "value": "infinite", "unit": "",
         "source": "measured", "evidence": "Seed object at infinity"},
        {"key": "efl_mm", "value": 50.0, "unit": "mm",
         "source": "measured", "evidence": "Task statement; seed first_order.efl"},
        {"key": "f_number", "value": 5.0, "unit": "",
         "source": "measured", "evidence": "Task statement; seed working_fno"},
        {"key": "epd_mm", "value": 10.0, "unit": "mm",
         "source": "measured", "evidence": "Seed ENPD"},
        {"key": "field_mode", "value": "half", "unit": "",
         "source": "measured", "evidence": "Task statement: half field"},
        {"key": "field_deg", "value": 20.0, "unit": "°",
         "source": "measured", "evidence": "Task statement: half field 20°"},
        {"key": "wavelengths_nm", "value": [480.0, 550.0, 650.0], "unit": "nm",
         "source": "measured", "evidence": "Seed wavelengths (visible band)"},
        {"key": "element_count_max", "value": 3, "unit": "片",
         "source": "measured", "evidence": "Seed is a 3-element Cooke triplet"},
        {"key": "track_max_mm", "value": 60.0, "unit": "mm",
         "source": "measured", "evidence": "Seed total track 59.389 mm"},
    ]
    c, _ = contract_service.set_cells(c, cells)
    c["mode"] = "expert"
    c["acceptance"] = {"criteria": [], "method": "contract_checks_only"}
    return DC.normalize(c)


# --------------------------------------------------------------------------- #
# optimizable variables (one authority, shared with the candidate worker)
# --------------------------------------------------------------------------- #
def surface_variables(osd: dict, contract: dict | None = None) -> dict:
    """Deterministic whitelist of Zemax cells the worker may vary.

    Radii: every finite-radius surface except the image plane.
    Thicknesses: centre thicknesses (a glass follows the surface) plus air
    gaps between elements — never the object distance or the final image
    distance (that would silently change EFL/track).
    A contract ``optimizable`` entry may restrict/narrow the set.
    """
    surfaces = {int(s["index"]): s for s in (osd.get("surfaces") or [])
                if isinstance(s, dict) and s.get("index") is not None}
    if not surfaces:
        raise TaskError("Seed OSD 没有面数据，不能确定可优化变量")
    last = max(surfaces)
    cover_first = None
    try:
        from . import config
        if config.ensure_copilot_path() is not None:
            from knowledge import measure as M
            cg = M.cover_glass_element(osd, contract)
            if cg.get("role") == "cover_glass" and cg.get("element"):
                cover_first = int(cg["element"].get("first_surface"))
    except Exception:
        cover_first = None
    rows: list[dict] = []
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
            # The cover glass thickness is fixed by the design contract; only
            # the air gap after it (working distance) may be varied.
            continue
        comment = str(s.get("comment") or "").lower()
        if ("cover" in comment or comment.strip() == "cg" or "盖玻片" in comment) \
                and str(s.get("material") or "").upper() == "N-BK7":
            continue
        nxt = surfaces.get(idx + 1) or {}
        is_glass = bool(s.get("material")) or bool(nxt.get("material"))
        if not is_glass:
            continue
        thickness = s.get("thickness")
        if isinstance(thickness, (int, float)) and abs(float(thickness)) > 1e-9:
            rows.append({"id": f"S{idx}_T", "surface": idx, "cell": "ThicknessCell",
                         "kind": "thickness", "before": float(thickness)})
    wanted = [str(o.get("key") or "") for o in ((contract or {}).get("optimizable") or [])
              if isinstance(o, dict)]
    if wanted:
        allowed = [r for r in rows if r["id"] in wanted]
        if allowed:
            rows = allowed
    return {"schema": "oda.optimizable_vars/1", "n": len(rows),
            "variables": rows,
            "system_class": str((contract or {}).get("system_class") or ""),
            "cover_glass_surface_excluded": cover_first,
            "note": "白名单由 Seed OSD 推导；Agent 只能从中选择；盖玻片厚度固定，不开放为变量"}


# --------------------------------------------------------------------------- #
# seed readiness
# --------------------------------------------------------------------------- #
def seed_report(contract: dict, seed_zmx: str | Path,
                bundle_dir: str | Path | None = None) -> dict:
    """Measure the seed against the contract *before* any optimisation.

    Returns status PASS / FAIL / UNVERIFIED (never silently PASS).
    """
    seed = Path(seed_zmx).resolve()
    if not seed.exists():
        raise TaskError(f"Seed 不存在：{seed}")
    digest = _sha(seed)
    report = {"schema": "oda.seed_report/1", "generated_at": _now(),
              "seed_zmx": str(seed), "seed_sha256": digest,
              "contract_rev": int((contract or {}).get("version") or 0),
              "contract_sha256": DC.contract_sha256(contract),
              "measured": {}, "checks": [], "status": "UNVERIFIED",
              "bundle": "", "reason": ""}
    bundle = Path(bundle_dir).resolve() if bundle_dir else seed.parent
    missing = [n for n in ("metrics.json", "analyses.json") if not (bundle / n).exists()]
    if missing:
        report["reason"] = ("Seed 缺少 Zemax 测量包（" + ", ".join(missing)
                            + "）：不能校验 Seed 与合同是否一致，禁止优化")
        return report
    mtf_freq = None
    cell = ((contract or {}).get("parameters") or {}).get("mtf_freq_lp_mm")
    if isinstance(cell, dict):
        try:
            mtf_freq = float(cell.get("value"))
        except (TypeError, ValueError):
            mtf_freq = None
    z = zemax_from_bundle(bundle, mtf_freq_lp_mm=mtf_freq, contract=contract)
    if z.get("source_sha256") and z["source_sha256"] != digest:
        report["status"] = "FAIL"
        report["reason"] = (f"测量包来源哈希 {str(z['source_sha256'])[:12]} 与 Seed "
                            f"{digest[:12]} 不一致：该测量包不属于此 Seed")
        return report
    ext = contract_checks(contract, z)
    report["bundle"] = str(bundle)
    report["measured"] = {
        "efl_mm": z.get("efl_mm"), "working_fno": z.get("working_fno"),
        "na": z.get("na"), "magnification": z.get("magnification"),
        "working_distance_mm": z.get("working_distance_mm"),
        "tube_lens_focal_mm": z.get("tube_lens_focal_mm"),
        "cover_glass_mm": z.get("cover_glass_mm"),
        "mtf_at_req_T_worst": z.get("mtf_at_req_T_worst"),
        "mtf_at_req_freq_lpmm": z.get("mtf_at_req_freq_lpmm"),
        "field_type": z.get("field_type"), "field_max_abs": z.get("field_max_abs"),
        "wavelengths_nm": z.get("wavelengths_nm"),
        "n_elements": z.get("n_elements"), "total_track_mm": z.get("total_track_mm"),
        "spot_worst_rms_um": z.get("rms_worst_um"),
        "stop_surface": (json.loads((bundle / "osd.json").read_text(encoding="utf-8"))
                         .get("system") or {}).get("stop_surface")
        if (bundle / "osd.json").exists() else None,
    }
    report["checks"] = ext["checks"]
    report["status"] = ext["status"]
    report["reason"] = ("合同检查全部通过" if ext["status"] == "PASS" else
                        ("存在与合同不一致的项："
                         + "；".join(c["detail"] for c in ext["blocking"]))
                        if ext["status"] == "FAIL" else
                        "部分项目无法机检（缺验收依据或测量），不得当作通过")
    return report


# --------------------------------------------------------------------------- #
# provisioning
# --------------------------------------------------------------------------- #
def create_design_task(project_dir: str | Path, *, contract: dict,
                       seed_zmx: str | Path, seed_bundle: str | Path | None = None,
                       task_id: str | None = None,
                       budget: dict | None = None,
                       block_on_seed_mismatch: bool = True,
                       allow_target_gap: bool = False) -> dict:
    """Freeze contract + seed + variable whitelist + budget into a new task."""
    project = Path(project_dir).resolve()
    seed = Path(seed_zmx).resolve()
    contract = DC.normalize(contract)
    digest = _sha(seed) if seed.exists() else ""
    task_id = task_id or (f"p3_{datetime.now().strftime('%Y%m%d_%H%M%S')}_"
                          f"{(digest or 'noseed')[:8]}")
    task_root = project / "Workflows" / task_id
    if task_root.exists():
        raise TaskError(f"任务已存在（不覆盖）：{task_root}")
    (task_root / "seed").mkdir(parents=True)

    copy = task_root / "seed" / "seed.zmx"
    shutil.copy2(seed, copy)
    if _sha(copy) != digest:
        raise TaskError("Seed 副本哈希校验失败")
    guard = asset_guard.protect_readonly(copy)

    bundle = Path(seed_bundle).resolve() if seed_bundle else seed.parent
    copied_bundle = []
    for name in BUNDLE_FILES:
        src = bundle / name
        if src.exists():
            shutil.copy2(src, task_root / "seed" / name)
            copied_bundle.append(name)

    report = seed_report(contract, copy, task_root / "seed")
    target_gap_keys = {
        "working_distance_mm", "mtf_min", "mtf_freq_lp_mm",
        "spot_rms_max_um", "distortion_max_pct", "track_max_mm",
        "max_diameter_mm", "efl_mm", "f_number",
    }
    gap_allowed = False
    if report["status"] == "FAIL":
        failed_checks = [c for c in report["checks"] if c.get("status") == "FAIL"]
        structural = [c for c in failed_checks if c.get("key") not in target_gap_keys]
        if allow_target_gap and report["checks"] and not structural:
            gap_allowed = True
            report["gate"] = "TARGET_GAP_ALLOWED"
            report["target_gap"] = [c.get("key") for c in failed_checks]
            report["gate_note"] = (
                "Seed 作为基线尚未达到全部设计目标，允许继续优化；未通过项："
                + "、".join(f"{c.get('label') or c.get('key')}"
                            f"({c.get('measured')} vs {c.get('target')})"
                            for c in failed_checks))
        elif block_on_seed_mismatch:
            _atomic(task_root / "seed" / "seed_report.json", report)
            raise TaskError("Seed 与 Design Contract 不一致，禁止优化：" + report["reason"])
    if report["status"] == "UNVERIFIED" and block_on_seed_mismatch:
        _atomic(task_root / "seed" / "seed_report.json", report)
        raise TaskError("Seed 无法与合同核验（缺测量包），禁止优化：" + report["reason"])
    if report["status"] == "PASS" and not gap_allowed:
        report["gate"] = "PASS"
    _atomic(task_root / "seed" / "seed_report.json", report)

    osd_path = task_root / "seed" / "osd.json"
    if not osd_path.exists():
        raise TaskError("Seed 缺少 OSD：无法确定面序/光阑/可优化变量")
    osd = json.loads(osd_path.read_text(encoding="utf-8"))
    variables = surface_variables(osd, contract)
    if not variables["variables"]:
        raise TaskError("Seed 没有可优化变量（OSD 全是平面/固定厚度）")

    contract_path = task_root / "contract.json"
    _atomic(contract_path, contract)
    policy = dict(DEFAULT_BUDGET)
    policy.update({k: int(v) for k, v in (budget or {}).items() if k in DEFAULT_BUDGET})
    data = {
        "schema": SCHEMA, "task_id": task_id,
        "project_dir": str(project), "created_at": _now(), "updated_at": _now(),
        "state": "CREATED", "run_id": "",
        "seed": {"source_zmx": str(seed), "sha256": digest,
                 "task_copy": str(copy), "bundle": str(bundle),
                 "bundle_files": copied_bundle,
                 "readonly": guard},
        "contract": {"path": str(contract_path), "sha256": _sha(contract_path),
                     "revision": contract.get("version", 0),
                     "schema": contract.get("schema")},
        "seed_check": {"status": report["status"], "reason": report["reason"],
                       "report": str(task_root / "seed" / "seed_report.json"),
                       "gate": report.get("gate", ""),
                       "target_gap": report.get("target_gap", []),
                       "gate_note": report.get("gate_note", "")},
        "optimizable": variables,
        "compute_budget": policy,
        "asset_protection": {
            "claim": "ASSET_PROTECTION_VERIFIED",
            "os_sandbox_verified": False,
            "mechanism": "read-only file attribute + SHA256",
        },
        "note": ("任务只冻结输入；执行由 AutoDesignService 唯一入口完成。"
                 "Seed 只读，候选写入独立的 host 目录。"),
    }
    _atomic(task_root / "task.json", data)
    return data


def load_task(project_dir: str | Path, task_id: str) -> dict:
    path = Path(project_dir).resolve() / "Workflows" / task_id / "task.json"
    if not path.exists():
        raise TaskError(f"任务不存在：{task_id}")
    return json.loads(path.read_text(encoding="utf-8"))


def list_tasks(project_dir: str | Path) -> list[dict]:
    root = Path(project_dir).resolve() / "Workflows"
    out = []
    if not root.is_dir():
        return out
    for p in sorted(root.glob("*/task.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append({"task_id": d.get("task_id", p.parent.name),
                    "state": d.get("state", ""),
                    "seed_sha256": (d.get("seed") or {}).get("sha256", ""),
                    "seed_check": d.get("seed_check", {}),
                    "created_at": d.get("created_at", "")})
    return out
