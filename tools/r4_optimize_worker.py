# -*- coding: utf-8 -*-
"""P4-R4 Zemax 优化 worker（ZOS-API，受控变量白名单 + 有界优化）。

模式：
  perturb  —— 仅按相对扰动写候选（不优化），用于恢复能力测试
  optimize —— 设置白名单变量，运行一次 Local Optimization（≤120 s），保存候选
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "resources" / "copilot"))
from core import zos_session as Z  # noqa: E402

VARS = {
    "S1_R": (1, "RadiusCell"), "S2_R": (2, "RadiusCell"),
    "S3_R": (3, "RadiusCell"), "S4_R": (4, "RadiusCell"),
    "S5_R": (5, "RadiusCell"), "S6_R": (6, "RadiusCell"),
    "S6_T": (6, "ThicknessCell"),
}


def load_var_spec(path: str) -> dict:
    """Optional task-level whitelist: {id: (surface, cell)} from OSD."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema") != "oda.optimizable_vars/1":
        raise SystemExit("BLOCKED: var-spec schema 必须是 oda.optimizable_vars/1")
    out = {}
    for v in data.get("variables") or []:
        cell = str(v.get("cell") or "")
        if cell not in ("RadiusCell", "ThicknessCell"):
            raise SystemExit(f"BLOCKED: 不支持的变量单元格：{cell}")
        out[str(v["id"])] = (int(v["surface"]), cell)
    if not out:
        raise SystemExit("BLOCKED: var-spec 为空")
    return out


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _log(msg: str) -> None:
    print(f"[r4 {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _cell_val(surf, cell_name: str) -> float:
    prop = "Radius" if cell_name == "RadiusCell" else "Thickness"
    try:
        return float(getattr(surf, prop))
    except Exception:
        return float(getattr(surf, cell_name).Value)


def read_saved_values(zmx: Path, mapping: dict, var_ids: list[str]) -> dict:
    """Read variable values from the saved candidate ZMX itself.

    After a LocalOptimization timeout the live API surface wrapper can keep
    stale values even though SaveAs writes the updated prescription.  Parsing
    the saved file also guarantees the report describes the delivered ZMX.
    """
    raw = Path(zmx).read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = raw.decode("utf-16")
    else:
        text = raw.decode("utf-8", errors="replace")
    blocks = {}
    for m in re.finditer(r"(?ms)^\s*SURF\s+(\d+)\s*$", text):
        idx = int(m.group(1))
        start = m.end()
        nxt = re.search(r"(?m)^\s*SURF\s+\d+\s*$", text[start:])
        body = text[start:start + nxt.start()] if nxt else text[start:]
        blocks[idx] = body
    out = {}
    for vid in var_ids:
        surf, cell = mapping[vid]
        body = blocks.get(int(surf), "")
        if cell == "RadiusCell":
            m = re.search(r"(?m)^\s*CURV\s+([-+0-9.eE]+)", body)
            curv = float(m.group(1)) if m else 0.0
            out[vid] = (1.0 / curv) if abs(curv) > 1e-15 else 0.0
        else:
            m = re.search(r"(?m)^\s*DISZ\s+([-+0-9.eE]+)", body)
            out[vid] = float(m.group(1)) if m else 0.0
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zmx", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--mode", choices=["perturb", "optimize"], required=True)
    ap.add_argument("--variables", default=",".join(VARS))
    ap.add_argument("--var-spec", default="")      # task whitelist (Phase 3)
    ap.add_argument("--perturb", default="")       # S2_R=+5,S5_R=-3
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--report", required=True)
    args = ap.parse_args()
    mapping = load_var_spec(args.var_spec) if args.var_spec else dict(VARS)
    out = Path(args.out)
    if out.exists():
        raise SystemExit(f"BLOCKED: 输出已存在（不覆盖）：{out}")
    var_ids = [v.strip() for v in args.variables.split(",") if v.strip()]
    bad = [v for v in var_ids if v not in mapping]
    if bad:
        raise SystemExit(f"BLOCKED: 非白名单变量：{bad}")
    perturb = {}
    if args.perturb:
        for item in args.perturb.split(","):
            k, _, v = item.partition("=")
            if k.strip() not in mapping:
                raise SystemExit(f"BLOCKED: 扰动变量不在白名单：{k}")
            perturb[k.strip()] = float(v)

    t0 = time.time()
    _log(f"start mode={args.mode} n_vars={len(var_ids)} timeout={args.timeout}")
    report = {"schema": "oda.p4r4.optimizer_worker/1", "mode": args.mode,
              "input_zmx": str(Path(args.zmx).resolve()),
              "input_sha256": sha(Path(args.zmx)),
              "variables_allowed": var_ids, "perturb": perturb,
              "var_spec": args.var_spec or "legacy_cooke_map"}
    with Z.ModelWorkspace(args.zmx, mode="standalone") as ws:
        _log("model loaded")
        lde = ws.system
        # 先把所有曲率/厚度固定，再只开放白名单变量（确定性，不残留旧 solve）。
        # 原 solve 状态记入报告，便于审计是否改变了输入模型的约束方式。
        n_surfaces = int(lde.LDE.NumberOfSurfaces)
        previous_solves = {}
        for i in range(1, n_surfaces):
            surf = lde.LDE.GetSurfaceAt(i)
            for tag, cell in (("R", surf.RadiusCell), ("T", surf.ThicknessCell)):
                try:
                    previous_solves[f"S{i}_{tag}"] = str(cell.Status)
                except Exception:
                    previous_solves[f"S{i}_{tag}"] = "UNKNOWN"
            surf.RadiusCell.MakeSolveFixed()
            surf.ThicknessCell.MakeSolveFixed()
        report["previous_solves"] = previous_solves
        for vid in var_ids:
            surf, cell = mapping[vid]
            getattr(lde.LDE.GetSurfaceAt(surf), cell).MakeSolveVariable()
        before = {}
        for vid in var_ids:
            surf, cell = mapping[vid]
            before[vid] = _cell_val(lde.LDE.GetSurfaceAt(surf), cell)
        # 扰动（仅 perturb 模式或显式给出）
        for vid, pct in perturb.items():
            surf, cell = mapping[vid]
            c = getattr(lde.LDE.GetSurfaceAt(surf), cell)
            c.DoubleValue = float(c.Value) * (1.0 + pct / 100.0)
        if args.mode == "optimize":
            mfe = lde.MFE
            _log("calculating initial merit")
            report["merit_initial"] = float(mfe.CalculateMeritFunction())
            _log(f"initial merit={report['merit_initial']:.8g}; opening LocalOptimization")
            tool = lde.Tools.OpenLocalOptimization()
            try:
                _log(f"running LocalOptimization timeout={args.timeout}")
                status = str(tool.RunAndWaitWithTimeout(float(args.timeout)))
                _log(f"RunAndWaitWithTimeout returned: {status}")
            except Exception as exc:  # noqa: BLE001
                status = f"ERROR {type(exc).__name__}: {exc}"
                _log(f"RunAndWaitWithTimeout exception: {status}")
            report["run_status"] = status
            report["succeeded"] = bool(getattr(tool, "Succeeded", False))
            report["merit_final"] = float(getattr(tool, "CurrentMeritFunction", 0.0) or 0.0)
            report["tool_variables"] = int(getattr(tool, "Variables", 0) or 0)
            try:
                report["tool_status"] = str(getattr(tool, "Status", ""))
                report["tool_error"] = str(getattr(tool, "ErrorMessage", ""))
                report["tool_is_running"] = bool(getattr(tool, "IsRunning", False))
            except Exception:
                pass
            try:
                if bool(getattr(tool, "IsRunning", False)):
                    _log("tool still running after timeout; cancelling")
                    try:
                        tool.Cancel()
                    except Exception:
                        pass
                _log("closing tool")
                tool.Close()
                _log("tool closed")
            except Exception as exc:  # noqa: BLE001
                _log(f"tool close exception: {type(exc).__name__}: {exc}")
        _log("saving candidate")
        saved = ws.save_as(str(out))
        _log("candidate saved")
        after = read_saved_values(out, mapping, var_ids)
        report["variables"] = {
            k: {"before": before[k], "after": after[k],
                "delta": after[k] - before[k],
                "rel_pct": (100.0 * (after[k] - before[k]) / before[k]
                            if abs(before[k]) > 1e-12 else None)}
            for k in before}
        report["saved"] = str(saved)
        report["original_unchanged"] = ws.original_unchanged()
        report["seed_sha256"] = sha(Path(args.zmx))
    report["output_sha256"] = sha(out)
    report["elapsed_s"] = round(time.time() - t0, 1)
    report["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=1),
                                 encoding="utf-8")
    print(json.dumps({k: report[k] for k in (
        "mode", "run_status", "succeeded", "merit_initial", "merit_final",
        "elapsed_s", "output_sha256") if k in report}, ensure_ascii=False, indent=1))
    _log("report written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
