# -*- coding: utf-8 -*-
"""开源评价引擎适配器（P4-R2）。

离线 CLI 模式：主程序不依赖 Optiland；通过独立 venv 的 Python 调用
``optiland_eval.py``，校验输入 SHA256 与输出 schema 后返回 EvaluationResult。
任何导入/计算失败都显式抛出，不用 UNKNOWN→0 或假结果掩盖。
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

SCHEMA = "oda.evaluation_result/1"


class EvaluationUnavailable(RuntimeError):
    pass


class EvaluationFailed(RuntimeError):
    pass


class OpenSourceEvaluationAdapter:
    def __init__(self, python_exe: str | Path, script: str | Path,
                 timeout_seconds: int = 300, mtf_freq_lp_mm: float | None = None):
        self.python_exe = Path(python_exe)
        self.script = Path(script)
        self.timeout_seconds = int(timeout_seconds)
        self.mtf_freq_lp_mm = mtf_freq_lp_mm

    def _validate(self) -> None:
        if not self.python_exe.exists():
            raise EvaluationUnavailable(f"Optiland Python 不存在：{self.python_exe}")
        if not self.script.exists():
            raise EvaluationUnavailable(f"评价脚本不存在：{self.script}")

    def evaluate(self, zmx_path: str | Path, osd_path: str | Path,
                 name: str = "case", out_path: str | Path | None = None) -> dict:
        self._validate()
        zmx, osd = Path(zmx_path), Path(osd_path)
        if not zmx.exists():
            raise EvaluationFailed(f"ZMX 不存在：{zmx}")
        if not osd.exists():
            raise EvaluationFailed(f"OSD 不存在：{osd}")
        expected_sha = hashlib.sha256(zmx.read_bytes()).hexdigest()
        out = Path(out_path) if out_path else zmx.parent / f"{name}.evaluation.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        cmd = [str(self.python_exe), "-X", "utf8", str(self.script),
               "--zmx", str(zmx), "--osd", str(osd), "--out", str(out),
               "--name", name]
        if self.mtf_freq_lp_mm is not None:
            cmd += ["--mtf-freq", str(float(self.mtf_freq_lp_mm))]
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace",
                           timeout=self.timeout_seconds)
        if r.returncode != 0:
            raise EvaluationFailed(
                f"Optiland 评价失败 rc={r.returncode}: "
                f"{(r.stderr or r.stdout)[-800:]}")
        try:
            result = json.loads(out.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise EvaluationFailed(f"评价结果不可解析：{exc}") from exc
        if result.get("schema") != SCHEMA:
            raise EvaluationFailed(f"schema 不符：{result.get('schema')!r}")
        if result.get("source_zmx_sha256") != expected_sha:
            raise EvaluationFailed(
                "SHA256 不一致：结果不是由该 ZMX 生成 "
                f"({result.get('source_zmx_sha256')} != {expected_sha})")
        if result.get("import_status") not in ("VERIFIED", "VERIFIED_WITH_REMAP"):
            raise EvaluationFailed(f"导入未验证：{result.get('import_status')}")
        result["adapter"] = {"python": str(self.python_exe),
                             "script": str(self.script),
                             "result_path": str(out)}
        return result


class OpenSourceBundleAdapter:
    """Run the real Optiland bundle backend for a candidate ZMX (no Zemax)."""

    def __init__(self, python_exe: str | Path, bundle_script: str | Path,
                 timeout_seconds: int = 600, mtf_freq_lp_mm: float | None = None):
        self.python_exe = Path(python_exe)
        self.script = Path(bundle_script)
        self.timeout_seconds = int(timeout_seconds)
        self.mtf_freq_lp_mm = mtf_freq_lp_mm

    def evaluate(self, zmx_path: str | Path, out_dir: str | Path, *,
                 contract: dict | None = None, osd_path: str | Path | None = None) -> dict:
        if not self.python_exe.exists():
            raise EvaluationUnavailable(f"Optiland Python 不存在：{self.python_exe}")
        if not self.script.exists():
            raise EvaluationUnavailable(f"Optiland bundle 脚本不存在：{self.script}")
        zmx = Path(zmx_path)
        if not zmx.exists():
            raise EvaluationFailed(f"ZMX 不存在：{zmx}")
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        cmd = [str(self.python_exe), "-X", "utf8", str(self.script),
               "--zmx", str(zmx), "--out-dir", str(out_dir)]
        if self.mtf_freq_lp_mm is not None:
            cmd += ["--mtf-freq", str(float(self.mtf_freq_lp_mm))]
        if osd_path and Path(osd_path).exists():
            cmd += ["--osd", str(osd_path)]
        if contract:
            cp = out_dir / "contract_snapshot.json"
            cp.write_text(json.dumps(contract, ensure_ascii=False, indent=1), encoding="utf-8")
            cmd += ["--contract", str(cp)]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=self.timeout_seconds,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0:
            raise EvaluationFailed(
                f"Optiland bundle 生成失败 rc={r.returncode}: {(r.stderr or r.stdout)[-800:]}")
        try:
            metrics = json.loads((out_dir / "metrics.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise EvaluationFailed(f"Optiland metrics.json 不可解析：{exc}") from exc
        expected_sha = hashlib.sha256(zmx.read_bytes()).hexdigest()
        if metrics.get("sha256") and metrics.get("sha256") != expected_sha:
            raise EvaluationFailed("Optiland bundle 源哈希不一致")
        return {
            "bundle": str(out_dir),
            "metrics": metrics,
            "engine": metrics.get("engine") or {"id": "optiland", "name": "Optiland",
                                                "kind": "open_source",
                                                "commercial_license_required": False},
            "provenance": metrics.get("provenance") or {
                "computed_by": "Optiland (open-source)",
                "commercial_license_required": False,
                "zemax_verified": False,
            },
            "contract_checks": metrics.get("contract_checks") or [],
            "adapter": {"python": str(self.python_exe), "script": str(self.script)},
        }


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--python", required=True)
    ap.add_argument("--script", required=True)
    ap.add_argument("--zmx", required=True)
    ap.add_argument("--osd", required=True)
    ap.add_argument("--name", default="case")
    ap.add_argument("--out")
    args = ap.parse_args()
    adapter = OpenSourceEvaluationAdapter(args.python, args.script)
    result = adapter.evaluate(args.zmx, args.osd, args.name, args.out)
    print(json.dumps({"name": args.name,
                      "sha256": result["source_zmx_sha256"],
                      "import_status": result["import_status"],
                      "mtf_fft_worst_T": result["mtf_metrics"]["fft_mtf"]["worst_T"]},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
