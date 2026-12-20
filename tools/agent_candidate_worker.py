# -*- coding: utf-8 -*-
"""Phase 3 deterministic candidate worker: plan → real ZMX via ZOS-API.

The Agent never writes a ZMX.  It writes a declarative plan
(``oda.agent_design_plan/1``); this worker validates it against the task's
optimizable-variable whitelist and executes it with the existing Zemax
workers:

  r7_merit_export  → reviewed merit profile on a copy of the seed
  r4_optimize_worker → bounded Local Optimization / controlled perturbation

Refusals (loud, exit≠0):
  * plan schema/hash mismatch, unknown action, variable outside the whitelist;
  * output candidate byte-identical to the seed (a copy is not a candidate);
  * Zemax reports no variable actually changed;
  * user project files changed (``original_unchanged`` false).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

ALLOWED_PROFILES = ("rms_priority",)
MICROSCOPE_PROFILES = ("microscope_wavefront", "microscope_mtf",
                       "microscope_balance", "microscope_wd")
DESIGN_SCOPE = "seed_based_optimization"
MERIT_OVERRIDE_BOUNDS = {
    "mtf_weight": (0.0, 100.0),
    "mtf_target": (0.05, 1.0),
    "wd_weight": (0.0, 100.0),
    "constraint_scale": (0.25, 50.0),
}


def validate_merit_overrides(raw) -> dict:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise PlanError("merit_overrides 必须是对象")
    out = {}
    for k, v in raw.items():
        if k not in MERIT_OVERRIDE_BOUNDS:
            raise PlanError(f"merit_overrides 不支持的字段：{k}")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            raise PlanError(f"merit_overrides.{k} 必须是有限数值")
        lo, hi = MERIT_OVERRIDE_BOUNDS[k]
        if not lo <= float(v) <= hi:
            raise PlanError(f"merit_overrides.{k}={v} 超出范围 [{lo}, {hi}]")
        out[k] = float(v)
    return out


def _contract_params(contract: dict | None) -> dict:
    params = ((contract or {}).get("parameters") or {})
    out = {"system_class": str((contract or {}).get("system_class") or "")}

    def val(key):
        cell = params.get(key)
        return cell.get("value") if isinstance(cell, dict) else None

    out["mtf_freq_lp_mm"] = val("mtf_freq_lp_mm")
    out["mtf_min"] = val("mtf_min")
    out["working_distance_mm"] = val("working_distance_mm")
    return out


class PlanError(RuntimeError):
    pass


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def load_json_relaxed(path: Path) -> dict:
    raw = Path(path).read_text(encoding="utf-8", errors="replace").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise PlanError(f"{Path(path).name} 中没有 JSON 对象")
    try:
        return json.loads(raw[start:end + 1])
    except ValueError as exc:
        raise PlanError(f"{Path(path).name} 不是合法 JSON：{exc}") from exc


def variable_spec(seed: Path, spec_path: str | None) -> dict:
    """Whitelist: the task's frozen spec, else derived from the seed's OSD."""
    if spec_path:
        spec = load_json_relaxed(Path(spec_path))
        if spec.get("schema") != "oda.optimizable_vars/1":
            raise PlanError("变量白名单 schema 必须是 oda.optimizable_vars/1")
        return spec
    from app.design_task import surface_variables
    osd_path = seed.parent / "osd.json"
    if not osd_path.exists():
        raise PlanError("没有 --var-spec 且 Seed 旁缺少 osd.json，无法确定白名单")
    return surface_variables(json.loads(osd_path.read_text(encoding="utf-8")))


def validate(plan: dict, seed: Path, spec: dict,
             allowed_profiles=None) -> dict:
    if plan.get("schema") != "oda.agent_design_plan/1":
        raise PlanError("schema 必须是 oda.agent_design_plan/1")
    digest = sha(seed)
    if plan.get("base_seed_sha256") != digest:
        raise PlanError("base_seed_sha256 与输入 Seed 不一致")
    action = plan.get("action")
    if action not in ("optimize", "perturb"):
        raise PlanError("action 必须是 optimize 或 perturb")
    if allowed_profiles is None:
        allowed_profiles = (MICROSCOPE_PROFILES
                            if spec.get("system_class") == "microscope_objective"
                            else ALLOWED_PROFILES)
    profile = plan.get("merit_profile", "rms_priority")
    if profile not in allowed_profiles:
        raise PlanError(f"不支持的 merit_profile：{profile}（允许 {list(allowed_profiles)}）")
    allowed = {v["id"]: v for v in spec.get("variables") or []}
    variables = plan.get("variables") or []
    if not isinstance(variables, list) or not variables:
        raise PlanError("variables 必须是非空数组")
    bad = [v for v in variables if v not in allowed]
    if bad:
        raise PlanError(f"变量不在本任务白名单：{bad}")
    perturb = plan.get("perturb") or {}
    if action == "perturb":
        if not isinstance(perturb, dict) or not perturb:
            raise PlanError("perturb 动作必须给出 perturb 值")
        for k, v in perturb.items():
            if k not in allowed:
                raise PlanError(f"扰动变量不在白名单：{k}")
            if not isinstance(v, (int, float)) or abs(float(v)) > 10.0:
                raise PlanError(f"扰动幅度非法：{k}={v}（|pct|<=10）")
    timeout = float(plan.get("timeout_seconds", 120))
    if not 30 <= timeout <= 300:
        raise PlanError("timeout_seconds 必须在 30–300 之间")
    overrides = validate_merit_overrides(plan.get("merit_overrides"))
    if overrides and list(allowed_profiles) != list(MICROSCOPE_PROFILES):
        raise PlanError("merit_overrides 仅支持显微物镜的 microscope_* profile")
    return {"seed_sha256": digest, "action": action, "profile": profile,
            "variables": variables, "perturb": perturb, "timeout": timeout,
            "merit_overrides": overrides, "design_scope": DESIGN_SCOPE,
            "n_allowed": len(allowed)}


def run(cmd: list, cwd: Path, timeout: float) -> dict:
    r = subprocess.run([str(x) for x in cmd], cwd=str(cwd),
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout)
    return {"cmd": [str(x) for x in cmd], "returncode": r.returncode,
            "stdout": (r.stdout or "")[-4000:],
            "stderr": (r.stderr or "")[-4000:]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", required=True)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--var-spec", default="")
    ap.add_argument("--contract", default="")
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--timeout", type=float, default=120.0)
    args = ap.parse_args()
    seed = Path(args.seed).resolve()
    plan_path = Path(args.plan).resolve()
    out = Path(args.out_dir).resolve()
    if out.exists():
        raise SystemExit(f"BLOCKED: 输出目录已存在（不覆盖）：{out}")
    out.mkdir(parents=True)
    report = {"schema": "oda.agent_candidate_report/2",
              "design_scope": DESIGN_SCOPE,
              "scope_note": "基于 Seed 的变量子集与 Merit/评价函数策略优化；"
                            "不生成新光学架构、不增删镜片、不替换玻璃",
              "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
              "seed": str(seed), "seed_sha256": sha(seed),
              "plan": str(plan_path), "plan_sha256": sha(plan_path),
              "steps": []}
    try:
        spec = variable_spec(seed, args.var_spec or None)
        contract = {}
        if args.contract:
            try:
                contract = json.loads(Path(args.contract).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                contract = {}
        cp = _contract_params(contract)
        ct = spec.get("contract_targets") or {}
        if isinstance(ct, dict):
            if not cp.get("system_class"):
                cp["system_class"] = str(ct.get("system_class") or
                                         spec.get("system_class") or "")
            for k in ("mtf_freq_lp_mm", "mtf_min", "working_distance_mm"):
                if cp.get(k) is None:
                    cp[k] = ct.get(k)
        micro = (cp["system_class"] == "microscope_objective"
                 or spec.get("system_class") == "microscope_objective")
        allowed_profiles = MICROSCOPE_PROFILES if micro else ALLOWED_PROFILES
        report["variable_spec"] = {"n": spec.get("n"),
                                   "ids": [v["id"] for v in spec["variables"]],
                                   "system_class": cp["system_class"],
                                   "allowed_profiles": list(allowed_profiles)}
        plan = validate(load_json_relaxed(plan_path), seed, spec,
                        allowed_profiles=allowed_profiles)
        report["plan_validated"] = plan
        spec_out = out / "var_spec.json"
        spec_out.write_text(json.dumps(spec, ensure_ascii=False, indent=1),
                            encoding="utf-8")
        merit_zmx = out / "merit_input.zmx"
        merit_json = out / "merit_spec.json"
        candidate = out / "candidate.zmx"
        optimizer_report = out / "optimizer_report.json"
        overrides = plan.get("merit_overrides") or {}
        r7_cmd = [args.python, "-X", "utf8", str(ROOT / "tools/r7_merit_export.py"),
                  "--zmx", str(seed), "--profile", plan["profile"],
                  "--out-zmx", str(merit_zmx), "--out-json", str(merit_json),
                  "--seed", str(seed)]
        if cp["mtf_freq_lp_mm"] is not None:
            r7_cmd += ["--mtf-freq", str(cp["mtf_freq_lp_mm"])]
        if "mtf_target" in overrides:
            r7_cmd += ["--mtf-target", str(overrides["mtf_target"])]
        elif cp["mtf_min"] is not None:
            r7_cmd += ["--mtf-target", "1.0"]
        if cp["working_distance_mm"] is not None:
            r7_cmd += ["--wd-target", str(cp["working_distance_mm"])]
        if "mtf_weight" in overrides:
            r7_cmd += ["--mtf-weight", str(overrides["mtf_weight"])]
        if "wd_weight" in overrides:
            r7_cmd += ["--wd-weight", str(overrides["wd_weight"])]
        if "constraint_scale" in overrides:
            r7_cmd += ["--constraint-scale", str(overrides["constraint_scale"])]
        r7 = run(r7_cmd, ROOT, timeout=600)
        report["steps"].append({"name": "merit", **r7})
        if r7["returncode"] != 0:
            raise RuntimeError("r7 merit export 失败")
        merit_spec = json.loads(merit_json.read_text(encoding="utf-8"))
        merit_meta = merit_spec.get("meta") or {}
        # Loud check: the Agent's merit_overrides must be reflected by r7.
        for k, v in overrides.items():
            applied = merit_meta.get(k)
            if applied is None:
                raise RuntimeError(f"r7 未回显 merit_overrides.{k}，拒绝静默忽略")
            if abs(float(applied) - float(v)) > 1e-9:
                raise RuntimeError(f"r7 生效值 {k}={applied} 与 Agent 计划 {v} 不一致")
        report["merit_applied"] = {
            "profile": plan["profile"],
            "merit_overrides": overrides,
            "effective": merit_meta,
            "merit_function_sha256": merit_spec.get("merit_function_sha256", ""),
            "merit_spec": str(merit_json),
            "n_mtft_mtfs": merit_spec.get("n_mtft_mtfs"),
            "metas_verified": True,
        }
        cmd = [args.python, "-X", "utf8", str(ROOT / "tools/r4_optimize_worker.py"),
               "--zmx", str(merit_zmx), "--out", str(candidate),
               "--mode", "optimize" if plan["action"] == "optimize" else "perturb",
               "--variables", ",".join(plan["variables"]),
               "--var-spec", str(spec_out),
               "--timeout", str(plan["timeout"]),
               "--report", str(optimizer_report)]
        if plan["action"] == "perturb":
            cmd += ["--perturb", ",".join(f"{k}={v:+g}"
                                          for k, v in plan["perturb"].items())]
        r4 = run(cmd, ROOT, timeout=plan["timeout"] + 240)
        report["steps"].append({"name": "optimize", **r4})
        if r4["returncode"] != 0:
            raise RuntimeError("r4 optimize worker 失败")
        if not candidate.exists():
            raise RuntimeError("r4 未产生 candidate.zmx")
        rep = json.loads(optimizer_report.read_text(encoding="utf-8"))
        variables = rep.get("variables") or {}
        changed = {k: v for k, v in variables.items()
                   if abs(float(v.get("delta") or 0.0)) > 1e-6}
        cand_sha = sha(candidate)
        report.update({
            "candidate": str(candidate), "candidate_sha256": cand_sha,
            "candidate_differs_from_seed": cand_sha != report["seed_sha256"],
            "changed_variables": changed,
            "n_changed_variables": len(changed),
            "merit_initial": rep.get("merit_initial"),
            "merit_final": rep.get("merit_final"),
            "original_unchanged": rep.get("original_unchanged"),
            "optimizer_report": str(optimizer_report),
            "optimizer_status": rep.get("run_status"),
            "succeeded": bool(rep.get("succeeded", rep.get("status") == "SUCCEEDED")),
            "applied_plan": {
                "design_scope": DESIGN_SCOPE,
                "action": plan["action"],
                "merit_profile": plan["profile"],
                "variables": plan["variables"],
                "perturb": plan["perturb"],
                "timeout_seconds": plan["timeout"],
                "merit_overrides": overrides,
            },
        })
        if not report["candidate_differs_from_seed"]:
            raise RuntimeError("候选与 Seed 字节相同：拒绝把复制件当新候选")
        if not changed:
            raise RuntimeError("Zemax 报告显示没有任何变量变化：候选无设计增量")
        if report["original_unchanged"] is False:
            raise RuntimeError("输入 Seed 被改动：original_unchanged=False")
        if plan["action"] == "optimize" and not rep.get("succeeded"):
            try:
                m0 = float(rep.get("merit_initial"))
                m1 = float(rep.get("merit_final"))
                improved = abs(m1) < abs(m0)
            except (TypeError, ValueError):
                improved = False
            if not improved:
                raise RuntimeError("Local Optimization 未成功："
                                   + str(rep.get("run_status") or "no success flag"))
            report["optimizer_partial"] = True
            report["partial_note"] = ("Local Optimization bounded/time-limited; "
                                      "candidate kept because merit improved")
        report["status"] = "SUCCEEDED"
        (out / "candidate_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({"status": "SUCCEEDED",
                          "candidate_sha256": cand_sha,
                          "changed": sorted(changed)}, ensure_ascii=False))
        return 0
    except Exception as exc:  # noqa: BLE001
        report["status"] = "FAILED"
        report["error"] = f"{type(exc).__name__}: {exc}"[:2000]
        (out / "candidate_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({"status": "FAILED", "error": report["error"]},
                         ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
