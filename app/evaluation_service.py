# -*- coding: utf-8 -*-
"""W1 统一评价服务：候选 ZMX → Zemax + Optiland → EvaluationResult。

设计：
* 真实 Zemax 采集通过现有 core.cli ingest（子进程），不重写采集；
* Optiland 通过现有 OpenSourceEvaluationAdapter（独立 venv）；
* 统一契约 build_unified 决定逐指标状态；
* 每次评价写入项目 Evaluations/<eval_id>/，已存在即拒绝（不可变）。
测试可注入 fake runner（不启动 Zemax/Optiland）。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from .evaluation_contract import build_unified
from .open_source_eval import OpenSourceEvaluationAdapter
from .zemax_metrics import zemax_from_bundle

SCHEMA = "oda.evaluation_record/1"


class EvaluationError(RuntimeError):
    pass


class EvaluationCancelled(EvaluationError):
    """Raised when a cancellation request is observed between stages."""


def _sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


class EvaluationService:
    def __init__(self, project_dir: str | Path, *, ingest_runner=None,
                 optiland_runner=None, open_source_runner=None,
                 baseline: dict | None = None,
                 mtf_correlation: dict | None = None, cancel_check=None):
        self.project_dir = Path(project_dir).resolve()
        self.root = self.project_dir / "Evaluations"
        self.root.mkdir(parents=True, exist_ok=True)
        self.ingest_runner = ingest_runner
        self.optiland_runner = optiland_runner
        self.open_source_runner = open_source_runner
        self.baseline = baseline
        self.mtf_correlation = mtf_correlation
        self.cancel_check = cancel_check

    def _cancelled(self, edir: Path, eid: str, cand_id: str, zmx: Path,
                   digest: str, stage: str) -> None:
        (edir / "evaluation.json").write_text(json.dumps({
            "schema": SCHEMA, "evaluation_id": eid, "candidate_id": cand_id,
            "source_zmx": str(zmx), "source_zmx_sha256": digest,
            "status": "CANCELLED", "cancelled_stage": stage,
            "partial": True, "unified": None,
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        raise EvaluationCancelled(f"评价已取消：{stage}")

    # ------------------------------------------------------------------ #
    def evaluate(self, zmx_path: str | Path, *, candidate_id: str = "",
                 contract: dict | None = None,
                 acceptance: dict | None = None) -> dict:
        zmx = Path(zmx_path).resolve()
        if not zmx.exists():
            raise EvaluationError(f"ZMX 不存在：{zmx}")
        digest = _sha(zmx)
        mtf_freq = None
        if isinstance(contract, dict):
            cell = (contract.get("parameters") or {}).get("mtf_freq_lp_mm")
            if isinstance(cell, dict):
                try:
                    mtf_freq = float(cell.get("value"))
                except (TypeError, ValueError):
                    mtf_freq = None
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        eid = f"eval_{stamp}_{digest[:8]}"
        n = 1
        edir = self.root / eid
        while edir.exists():
            n += 1
            eid = f"eval_{stamp}_{digest[:8]}_{n}"
            edir = self.root / eid
        edir.mkdir(parents=True)
        shutil.copy2(zmx, edir / "source.zmx")
        if self.ingest_runner is None or self.optiland_runner is None:
            raise EvaluationError("评价 runner 未配置（需要 Zemax 与 Optiland）")
        if self.cancel_check and self.cancel_check():
            self._cancelled(edir, eid, candidate_id, zmx, digest, "before_ingest")
        try:
            bundle = Path(self.ingest_runner(zmx, edir))
            if self.cancel_check and self.cancel_check():
                self._cancelled(edir, eid, candidate_id, zmx, digest, "after_ingest")
            if not bundle.exists():
                raise EvaluationError("Zemax 采集未产生 Bundle")
            z = zemax_from_bundle(bundle, mtf_freq_lp_mm=mtf_freq, contract=contract)
            if z.get("source_sha256") and z["source_sha256"] != digest:
                raise EvaluationError("Zemax Bundle 源哈希与候选不一致")
            opti_path = edir / "optiland.json"
            o = self.optiland_runner(zmx, bundle / "osd.json", opti_path)
            if self.cancel_check and self.cancel_check():
                self._cancelled(edir, eid, candidate_id, zmx, digest, "after_optiland")
            unified = build_unified(
                digest, z, o, contract=contract, acceptance=acceptance,
                baseline=self.baseline, mtf_correlation=self.mtf_correlation)
            bundle_mtf = {}
            try:
                bundle_ana = json.loads((bundle / "analyses.json").read_text(encoding="utf-8"))
                bundle_mtf = bundle_ana.get("mtf") or {}
            except (OSError, ValueError):
                bundle_mtf = {}
            record = {
                "schema": SCHEMA,
                "evaluation_id": eid,
                "candidate_id": candidate_id,
                "source_zmx": str(zmx),
                "source_zmx_sha256": digest,
                "contract_rev": (contract or {}).get("version", 0) if contract else 0,
                "contract_sha256": unified["hard_constraints"].get("contract_sha256", ""),
                "analysis_version_id": bundle.name,
                "zemax_version": z.get("zemax_version", ""),
                "analysis_settings": {
                    "mtf_freq_lp_mm": mtf_freq,
                    "mtf_sample_size": bundle_mtf.get("sample_size", "unknown"),
                    "optiland_mtf_num_rays": ((o.get("mtf_metrics") or {})
                                              .get("fft_mtf", {}).get("num_rays")),
                    "optiland_mtf_freq_lp_mm": ((o.get("mtf_metrics") or {})
                                                .get("mtf_freq_lpmm")),
                    "source": "core.cli ingest",
                    "bundle": str(bundle),
                    "osd": str(bundle / "osd.json"),
                },
                "bundle": str(bundle),
                "optiland": str(opti_path),
                "unified": unified,
                "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            }
            (edir / "evaluation.json").write_text(
                json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
            return record
        except Exception:
            # 失败记录保留，便于审计；不删除目录
            raise

    # ------------------------------------------------------------------ #
    def evaluate_open_source(self, zmx_path: str | Path, *, candidate_id: str = "",
                             contract: dict | None = None,
                             acceptance: dict | None = None) -> dict:
        """Evaluate a candidate with the real Optiland open-source engine only.

        This path never launches OpticStudio and never labels Optiland output
        as Zemax verification.
        """
        zmx = Path(zmx_path).resolve()
        if not zmx.exists():
            raise EvaluationError(f"ZMX 不存在：{zmx}")
        if self.open_source_runner is None:
            raise EvaluationError("Optiland open-source runner 未配置")
        digest = _sha(zmx)
        mtf_freq = None
        if isinstance(contract, dict):
            cell = (contract.get("parameters") or {}).get("mtf_freq_lp_mm")
            if isinstance(cell, dict):
                try:
                    mtf_freq = float(cell.get("value"))
                except (TypeError, ValueError):
                    mtf_freq = None
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        eid = f"eval_{stamp}_{digest[:8]}"
        n = 1
        edir = self.root / eid
        while edir.exists():
            n += 1
            eid = f"eval_{stamp}_{digest[:8]}_{n}"
            edir = self.root / eid
        edir.mkdir(parents=True)
        shutil.copy2(zmx, edir / "source.zmx")
        if self.cancel_check and self.cancel_check():
            self._cancelled(edir, eid, candidate_id, zmx, digest, "before_open_source")
        bundle = edir / "bundle"
        out = self.open_source_runner(zmx, bundle, contract=contract)
        metrics = out.get("metrics") or {}
        checks = out.get("contract_checks") or []
        if self.cancel_check and self.cancel_check():
            self._cancelled(edir, eid, candidate_id, zmx, digest, "after_open_source")
        if any(c.get("status") == "FAIL" for c in checks):
            cstatus = "FAIL"
        elif checks and all(c.get("status") == "PASS" for c in checks):
            cstatus = "PASS"
        else:
            cstatus = "UNVERIFIED"
        passed = True if cstatus == "PASS" else (False if cstatus == "FAIL" else None)
        mtf_check = next((c for c in checks if c.get("key") in ("mtf_min",)
                          or str(c.get("key") or "").startswith("mtf_")), None)
        mtf_status = str(mtf_check.get("status")) if mtf_check else "UNVERIFIED"
        engine = out.get("engine") or {"id": "optiland", "name": "Optiland",
                                       "kind": "open_source",
                                       "commercial_license_required": False}
        provenance = out.get("provenance") or {
            "computed_by": "Optiland (open-source)",
            "commercial_license_required": False, "zemax_verified": False}

        def _m(value, note=""):
            return {"value": value, "status": "OPEN_SOURCE_ONLY",
                    "source": "optiland", "note": note or
                    "仅 Optiland 开源引擎实测；非 Zemax 验证"}

        mtf_val = mtf_check.get("measured") if mtf_check else None
        metric_doc = {
            "efl_mm": _m(metrics.get("efl_mm")),
            "f_number": _m(metrics.get("working_fno")),
            "rms_worst_um": _m(metrics.get("rms_worst_um")),
            "distortion_pct": _m(metrics.get("distortion_pct")),
            "mtf_at_req_T_worst": _m(mtf_val),
            "opd_rms_waves": _m(None, "该简化 bundle 未包含 OPD"),
        }
        contract_present = bool(contract)
        contract_sha = ""
        try:
            from . import design_contract as DC
            contract_sha = DC.contract_sha256(contract) if contract_present else ""
        except Exception:
            contract_sha = ""
        unified = {
            "schema": "oda.evaluation_unified/1",
            "source_zmx_sha256": digest,
            "engine": engine,
            "provenance": provenance,
            "metrics": metric_doc,
            "hard_constraints": {
                "checks": checks, "passed": passed, "status": cstatus,
                "blocking": [c for c in checks if c.get("status") != "PASS"],
                "contract_present": contract_present,
                "contract_rev": (contract or {}).get("version", 0) if contract_present else 0,
                "contract_sha256": contract_sha,
            },
            "verdict": ("INVALID" if cstatus == "FAIL" else
                        ("UNVERIFIED" if cstatus != "PASS" else
                         "OPEN_SOURCE_PASS")),
            "overall_status": cstatus,
            "evaluation_status": cstatus,
            "legacy_overall_status": "OPEN_SOURCE_" + cstatus,
            "mtf_status": mtf_status,
            "contract": {"present": contract_present,
                         "revision": (contract or {}).get("version", 0) if contract_present else 0,
                         "sha256": contract_sha, "n_checks": len(checks),
                         "n_failed": sum(1 for c in checks if c.get("status") == "FAIL"),
                         "n_unverified": sum(1 for c in checks if c.get("status") == "UNVERIFIED")},
            "policy": {"note": "Open-source Optiland evaluation only; NOT Zemax/OpticStudio verification."},
        }
        record = {
            "schema": SCHEMA,
            "evaluation_id": eid,
            "candidate_id": candidate_id,
            "source_zmx": str(zmx),
            "source_zmx_sha256": digest,
            "contract_rev": (contract or {}).get("version", 0) if contract else 0,
            "contract_sha256": contract_sha,
            "analysis_version_id": "optiland",
            "zemax_version": "",
            "engine": engine,
            "provenance": provenance,
            "analysis_settings": {
                "engine": engine.get("id", "optiland"),
                "source": "tools/optiland_bundle.py real Optiland computation",
                "mtf_freq_lp_mm": mtf_freq,
                "mtf_sample_size": "optiland",
                "bundle": str(bundle),
                "osd": str(bundle / "osd.json"),
            },
            "bundle": str(bundle),
            "optiland": str(bundle / "metrics.json"),
            "unified": unified,
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        (edir / "evaluation.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
        return record

    # ------------------------------------------------------------------ #
    def list(self) -> list[dict]:
        out = []
        for p in sorted(self.root.glob("eval_*/evaluation.json")):
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return out


# --------------------------------------------------------------------------- #
# 真实 runner（dev/生产共用参数，不依赖 GUI）
# --------------------------------------------------------------------------- #
def make_real_runners(*, python_exe: str | Path, copilot_root: str | Path,
                      optiland_python: str | Path, optiland_script: str | Path,
                      mtf_freq_lp_mm: float | None = None,
                      mtf_sample: str | None = None, cancel_check=None,
                      env_extra: dict | None = None):
    import os as _os
    python_exe = str(python_exe)
    copilot_root = Path(copilot_root)

    def ingest(zmx: Path, edir: Path):
        project = f"W1_{edir.parent.parent.name}_{edir.name}".replace("-", "_")
        cmd = [python_exe, "-X", "utf8", "-m", "core.cli", "ingest",
               str(zmx), "--project", project, "--label", "w1",
               "--no-report", "--projects-dir", str(edir)]
        if mtf_sample:
            cmd += ["--mtf-sample", str(mtf_sample)]
        env = _os.environ.copy()
        if env_extra:
            env.update({str(k): str(v) for k, v in env_extra.items()})
        r = subprocess.run(cmd, env=env,
                           cwd=str(copilot_root), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=600)
        if r.returncode != 0:
            raise EvaluationError(f"Zemax ingest 失败：{(r.stderr or r.stdout)[-600:]}")
        versions = sorted((edir / project / "versions").glob("*_w1"))
        if not versions:
            raise EvaluationError("Zemax ingest 未产生版本目录")
        return versions[-1]

    def optiland(zmx: Path, osd: Path, out: Path):
        if cancel_check and cancel_check():
            raise EvaluationCancelled("评价已取消：before_optiland")
        adapter = OpenSourceEvaluationAdapter(optiland_python, optiland_script)
        if mtf_freq_lp_mm is not None:
            adapter.mtf_freq_lp_mm = float(mtf_freq_lp_mm)
        return adapter.evaluate(zmx, osd, out.stem, out)

    return ingest, optiland
