# -*- coding: utf-8 -*-
"""Phase 4-R1：原生 Local Optimization（branch A=RMS / B=MTF）。

用法（conda python，cwd=resources/copilot）：
  python <path>/p4r1_optimize.py --branch A
  python <path>/p4r1_optimize.py --branch B
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "resources" / "copilot"))
from core import zos_session as Z  # noqa: E402

R1 = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_R1"
SEED = R1 / "seed/seed_copy.zmx"
OUT = HERE.parent / "docs" / "evidence" / "P4_R1"
TIMEOUT_S = 180.0
RADII = [1, 2, 3, 4, 5, 6]
BFL_SURFACE = 6
FIELDS = [1, 2, 3]
WAVES = [1, 2, 3]
FREQ = 50.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--branch", choices=["A", "B"], required=True)
    args = ap.parse_args()
    branch = args.branch
    dest = R1 / ("optimization_A/rms_target.zmx" if branch == "A"
                 else "optimization_B/mtf_target.zmx")
    if dest.exists():
        print("BLOCKED: 目标候选已存在（不覆盖）:", dest)
        return 2
    if not SEED.exists():
        print("BLOCKED: seed copy 不存在")
        return 3

    report = {"schema": "oda.p4r1.optimize/1", "branch": branch,
              "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
              "seed": str(SEED), "timeout_s": TIMEOUT_S,
              "variables": [], "mfe": {}, "result": {}}
    t0 = time.time()
    with Z.ModelWorkspace(str(SEED), mode="standalone") as ws:
        system = ws.system
        lde = system.LDE
        # 变量白名单：S1-S6 曲率 + 后截距（S6 厚度）；玻璃厚度/空气间隔固定
        for i in RADII:
            lde.GetSurfaceAt(i).RadiusCell.MakeSolveVariable()
        for i in RADII:
            s = lde.GetSurfaceAt(i)
            if i == BFL_SURFACE:
                s.ThicknessCell.MakeSolveVariable()
            else:
                s.ThicknessCell.MakeSolveFixed()
        before = {}
        for i in RADII:
            s = lde.GetSurfaceAt(i)
            before[f"S{i}_R"] = float(s.Radius)
            before[f"S{i}_T"] = float(s.Thickness)
        report["variables"] = [
            {"name": f"S{i}_R", "initial": before[f"S{i}_R"],
             "why": "曲率是像差平衡的主自由度"} for i in RADII
        ] + [{"name": f"S{BFL_SURFACE}_T",
              "initial": before[f"S{BFL_SURFACE}_T"],
              "why": "后截距=焦点位置；固定玻璃厚度保持结构与制造约束"}]

        mfe = system.MFE
        n_before = int(mfe.NumberOfOperands)
        mfe_info = {"operands_before": n_before}
        if branch == "B":
            # MTF 目标：压制原 TRAC（保留 DMFS/EFFL/厚度约束），加入 50 lp/mm MTF
            zeroed = 0
            added = 0
            for i in range(1, n_before + 1):
                row = mfe.GetOperandAt(i)
                if str(row.Type) == "TRAC":
                    row.Weight = 0.0
                    zeroed += 1
            for w in WAVES:
                for f in FIELDS:
                    for typ, wt in (("MTFT", 1.0), ("MTFS", 0.5)):
                        row = mfe.AddOperand()
                        row.ChangeType(Z.enum(
                            f"ZOSAPI.Editors.MFE.MeritOperandType.{typ}"))
                        row.GetCellAt(2).IntegerValue = w
                        row.GetCellAt(3).IntegerValue = f
                        row.GetCellAt(4).IntegerValue = 1
                        row.GetCellAt(5).DoubleValue = FREQ
                        row.Target = 1.0
                        row.Weight = wt
                        added += 1
            mfe_info.update({"trac_zeroed": zeroed, "mtf_added": added,
                             "mtf_freq_lpmm": FREQ, "mtf_fields": FIELDS,
                             "mtf_waves": WAVES, "mode": "REAL_MTF_OPERANDS"})
        merit_initial = float(mfe.CalculateMeritFunction())
        mfe_info["merit_initial"] = merit_initial
        report["mfe"] = mfe_info

        tool = system.Tools.OpenLocalOptimization()
        try:
            status = str(tool.RunAndWaitWithTimeout(TIMEOUT_S))
        except Exception as exc:  # noqa: BLE001
            status = f"ERROR {type(exc).__name__}: {exc}"
        elapsed = round(time.time() - t0, 1)
        result = {
            "run_status": status,
            "succeeded": bool(getattr(tool, "Succeeded", False)),
            "tool_status": str(getattr(tool, "Status", "")),
            "initial_merit": float(getattr(tool, "InitialMeritFunction", 0.0) or 0.0),
            "current_merit": float(getattr(tool, "CurrentMeritFunction", 0.0) or 0.0),
            "variables": int(getattr(tool, "Variables", 0) or 0),
            "elapsed_s": elapsed,
        }
        try:
            tool.Close()
        except Exception:
            pass

        after = {}
        for i in RADII:
            s = lde.GetSurfaceAt(i)
            after[f"S{i}_R"] = float(s.Radius)
            after[f"S{i}_T"] = float(s.Thickness)
        result["variable_delta"] = {
            k: {"before": before[k], "after": after[k],
                "delta": after[k] - before[k],
                "rel_pct": (100.0 * (after[k] - before[k]) / before[k]
                            if before[k] not in (0.0,) and abs(before[k]) > 1e-12
                            else None)}
            for k in before
        }
        report["result"] = result
        saved = ws.save_as(str(dest))
        report["saved"] = str(saved)
        report["original_unchanged"] = ws.original_unchanged()

    import hashlib
    report["candidate_sha256"] = hashlib.sha256(dest.read_bytes()).hexdigest()
    report["seed_sha256"] = hashlib.sha256(SEED.read_bytes()).hexdigest()
    report["finished_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    out = OUT / f"optimize_{branch}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report["result"], ensure_ascii=False, indent=1))
    print("saved:", dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
