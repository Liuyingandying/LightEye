# -*- coding: utf-8 -*-
"""P4-R4 Optimization Supervisor（最小真实闭环）。

职责：候选创建 → 变量白名单优化（调用 Zemax worker）→ 双引擎评价 →
硬约束 → Pareto/决策 → 不可覆盖归档。不实现数值优化算法本身。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from app.evaluation_contract import build_unified  # noqa: E402
from app.open_source_eval import OpenSourceEvaluationAdapter  # noqa: E402
from evaluate_candidate import zemax_from_bundle  # noqa: E402

ARENA = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_R7"
WORKER = ROOT / "tools" / "r4_optimize_worker.py"
ZEMAX_MTF = ROOT / "tools" / "zemax_mtf.py"
OPTI_MTF = ROOT / "tools" / "optiland_mtf_curves.py"
MTF_COMPARE = ROOT / "tools" / "mtf_compare.py"


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


class SupervisorError(RuntimeError):
    pass


class OptimizationSupervisor:
    def __init__(self, seed_zmx: Path, conda_python: str | Path,
                 optiland_python: str | Path,
                 copilot_root: Path | None = None,
                 optiland_script: Path | None = None,
                 timeout_optimize: float = 120.0):
        self.seed = Path(seed_zmx)
        if not self.seed.exists():
            raise SupervisorError(f"Seed 不存在：{self.seed}")
        self.conda = str(conda_python)
        self.opti_py = str(optiland_python)
        self.copilot = Path(copilot_root or (ROOT / "resources" / "copilot"))
        self.opti_script = Path(optiland_script or (ROOT / "tools" / "optiland_eval.py"))
        self.timeout_optimize = float(timeout_optimize)
        self.optimizations = 0
        self.max_optimizations = 6

    # ------------------------------------------------------------------ #
    def new_run(self, run_id: str) -> Path:
        run = ARENA / run_id
        if run.exists():
            raise SupervisorError(f"运行目录已存在（不覆盖）：{run}")
        for d in ("input", "candidates", "evaluations", "measurements", "reports"):
            (run / d).mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.seed, run / "input/seed.zmx")
        return run

    def _run(self, args, cwd=None, timeout=300):
        r = subprocess.run([str(a) for a in args], cwd=str(cwd) if cwd else None,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        if r.returncode != 0:
            raise SupervisorError(
                f"命令失败 rc={r.returncode}: {' '.join(str(a) for a in args)}\n"
                f"{(r.stderr or r.stdout)[-1200:]}")
        return r

    # ------------------------------------------------------------------ #
    def optimizer_worker(self, run: Path, input_zmx: Path, tag: str,
                         mode: str, variables: list[str],
                         perturb: dict | None = None) -> dict:
        if mode == "optimize":
            if self.optimizations >= self.max_optimizations:
                raise SupervisorError("优化预算耗尽")
            self.optimizations += 1
        out = run / "candidates" / f"{tag}.zmx"
        report = run / "reports" / f"optimizer_{tag}.json"
        if out.exists():
            raise SupervisorError(f"候选已存在（不覆盖）：{out}")
        args = [self.conda, "-X", "utf8", str(WORKER),
                "--zmx", str(input_zmx), "--out", str(out), "--mode", mode,
                "--variables", ",".join(variables),
                "--timeout", str(self.timeout_optimize), "--report", str(report)]
        if perturb:
            args += ["--perturb", ",".join(f"{k}={v:+g}" for k, v in perturb.items())]
        self._run(args, timeout=self.timeout_optimize + 180)
        return json.loads(report.read_text(encoding="utf-8"))

    # ------------------------------------------------------------------ #
    def evaluate(self, run: Path, zmx: Path, tag: str,
                 baseline: dict | None = None) -> dict:
        zmx = Path(zmx).resolve()
        base = run / "evaluations" / tag
        base.mkdir(parents=True, exist_ok=True)
        project = f"P4R7_{run.name}_{tag}".replace("-", "_")
        # 1) Zemax 独立采集
        self._run([self.conda, "-X", "utf8", "-m", "core.cli", "ingest",
                   str(zmx), "--project", project, "--label", tag,
                   "--no-report", "--projects-dir", str(run / "measurements")],
                  cwd=self.copilot, timeout=600)
        versions = sorted((run / "measurements" / project / "versions").glob(f"*_{tag}"))
        if not versions:
            raise SupervisorError("Zemax 采集未产生版本目录")
        bundle = versions[-1]
        bundle_copy = base / "bundle"
        if bundle_copy.exists():
            raise SupervisorError(f"Bundle 已存在（不覆盖）：{bundle_copy}")
        shutil.copytree(bundle, bundle_copy)
        z = zemax_from_bundle(bundle_copy)
        if Path(zmx).read_bytes() != Path(bundle_copy / "model.zmx").read_bytes():
            # 采集会把模型复制进 Bundle；哈希不同说明不是同一文件
            if z.get("source_sha256") != sha(zmx):
                raise SupervisorError("Zemax Bundle 源哈希与候选 ZMX 不符")
        # 2) Optiland
        o = OpenSourceEvaluationAdapter(self.opti_py, self.opti_script).evaluate(
            zmx, bundle_copy / "osd.json", tag, base / "optiland.json")
        # 3) 单色 MTF（Zemax / Optiland）+ 对照
        zmono = base / "zemax_mono_mtf.json"
        omono = base / "optiland_mono_mtf.json"
        corr = base / "mtf_correlation.json"
        self._run([self.conda, "-X", "utf8", str(ZEMAX_MTF), "--zmx", str(zmx),
                   "--out", str(zmono), "--mode", "mono",
                   "--sample", "S_256x256"], timeout=300)
        self._run([self.opti_py, "-X", "utf8", str(OPTI_MTF), "--zmx", str(zmx),
                   "--osd", str(bundle_copy / "osd.json"), "--out", str(omono),
                   "--num-rays", "256"], timeout=300)
        self._run([self.conda, "-X", "utf8", str(MTF_COMPARE), "--zemax",
                   str(zmono), "--optiland", str(omono), "--out", str(corr)],
                  timeout=120)
        # 4) 统一评价
        z["mtf50_T_worst_mono"] = _mono_worst(zmono)
        corr_doc = json.loads(corr.read_text(encoding="utf-8"))
        if isinstance(baseline, dict) and "metrics" in baseline:
            baseline = {k: v.get("value") for k, v in baseline["metrics"].items()}
        unified = build_unified(sha(zmx), z, o, baseline=baseline,
                                mtf_correlation=corr_doc,
                                hard_constraints={"edge_min_mm": z.get("edge_min_mm")})
        unified["inputs"] = {"zmx": str(zmx), "bundle": str(bundle_copy),
                             "optiland": str(base / "optiland.json"),
                             "mtf_correlation": str(corr)}
        (base / "unified.json").write_text(
            json.dumps(unified, ensure_ascii=False, indent=1), encoding="utf-8")
        return {
            "tag": tag, "bundle": str(bundle_copy), "optiland": str(base / "optiland.json"),
            "zemax": z, "optiland_result": o,
            "mono": {"zemax": str(zmono), "optiland": str(omono), "corr": corr_doc},
            "unified": unified, "unified_path": str(base / "unified.json"),
        }

    # ------------------------------------------------------------------ #
    @staticmethod
    def decide(candidate: dict, input_metrics: dict, seed_metrics: dict,
               recovery_only: bool = False) -> dict:
        u = candidate["unified"]
        hard = u["hard_constraints"]["passed"]
        c = u["metrics"]

        def _v(x):
            return x.get("value") if isinstance(x, dict) else x

        cand_rms = _v(c["rms_worst_um"])
        cand_mtf = _v(c["mtf50_T_worst"])
        in_rms = _v(input_metrics.get("rms_worst_um"))
        seed_rms = _v(seed_metrics.get("rms_worst_um"))
        rms_gain = (None if not in_rms or cand_rms is None
                    else (in_rms - cand_rms) / in_rms * 100)
        vs_seed = (None if not seed_rms or cand_rms is None
                   else (seed_rms - cand_rms) / seed_rms * 100)
        if not hard:
            decision = "ROLLBACK"
            reason = "硬约束未通过"
        elif recovery_only and rms_gain is not None and rms_gain >= 5.0:
            decision = "ACCEPT"
            reason = f"相对扰动输入 RMS 改善 {rms_gain:.2f}%"
        else:
            mtf_delta = None
            seed_mtf = seed_metrics.get("mtf50_T_worst")
            seed_mtf = seed_mtf.get("value") if isinstance(seed_mtf, dict) else seed_mtf
            if seed_mtf and cand_mtf is not None:
                mtf_delta = (cand_mtf - seed_mtf) / seed_mtf * 100
            dist = _v(c.get("distortion_pct"))
            seed_dist = _v(seed_metrics.get("distortion_pct"))
            mtf_ok = c["mtf50_T_worst"]["status"] == "VERIFIED"
            if (not recovery_only and mtf_ok and mtf_delta is not None
                    and mtf_delta >= 20.0 and vs_seed is not None and vs_seed >= -25.0
                    and dist is not None and dist <= 1.0):
                decision = "ACCEPT"
                rms_word = "改善" if vs_seed >= 0 else "恶化"
                reason = (f"多目标：MTF 提升 {mtf_delta:.2f}%，"
                          f"RMS {rms_word} {abs(vs_seed):.2f}%（在 -25% 政策内），"
                          f"硬约束通过")
            elif (not recovery_only and mtf_ok and mtf_delta is not None
                  and mtf_delta >= 20.0 and vs_seed is not None
                  and vs_seed < -25.0):
                decision = "REJECT"
                reason = (f"MTF 提升 {mtf_delta:.2f}%，但 RMS 恶化 "
                          f"{-vs_seed:.2f}% 超出 -25% 政策，保留 Seed")
            elif (not recovery_only and vs_seed is not None and vs_seed >= 5.0
                  and mtf_ok):
                decision = "ACCEPT"
                reason = f"相对 Seed RMS 改善 {vs_seed:.2f}% 且 MTF 同口径已验证"
            else:
                decision = "REJECT"
                reason = ("恢复不足" if recovery_only else "未超过 Seed 或 MTF 不可比")
        return {
            "decision": decision, "reason": reason,
            "hard_constraints_passed": hard,
            "rms_vs_input_pct": rms_gain, "rms_vs_seed_pct": vs_seed,
            "candidate_rms": cand_rms, "input_rms": in_rms, "seed_rms": seed_rms,
            "candidate_mtf50": cand_mtf,
            "mtf_status": c["mtf50_T_worst"]["status"],
            "rms_status": c["rms_worst_um"]["status"],
            "distortion_status": c["distortion_pct"]["status"],
            "comparison_to_seed": u["comparison_to_baseline"],
            "overall_status": u["overall_status"],
        }

    def save_decision(self, run: Path, tag: str, decision: dict,
                      strategy: dict | None = None) -> Path:
        doc = {"schema": "oda.p4r4.decision/1", "tag": tag,
               "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
               "strategy": strategy, "decision": decision}
        p = run / "reports" / f"decision_{tag}.json"
        if p.exists():
            raise SupervisorError(f"决策已存在（不覆盖）：{p}")
        p.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        return p


def _mono_worst(path: Path) -> float | None:
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    worst = None
    for f in doc.get("fields") or []:
        pairs = [(fq, t) for fq, t in zip(f.get("freq_lpmm") or [],
                                         f.get("T") or []) if fq >= 50]
        if not pairs:
            continue
        fq, t = min(pairs, key=lambda x: x[0])
        if worst is None or t < worst:
            worst = t
    return worst
