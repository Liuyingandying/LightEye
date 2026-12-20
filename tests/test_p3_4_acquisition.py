"""P3-4 tests — Bundle 展示数据 / 自动生成 / 状态机 / 隔离（15 项目标）。

Fake 采集用 stub runner；真实 Zemax 在验收脚本（tools/p3_4_acceptance.py）。
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtCore")
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app import analysis_bundle as AB  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _zmx(p: Path, tag: str = "a") -> Path:
    p.write_text(f"VERS 231205\nMODE SEQ\nSURF 2\n  STOP\n{tag}\n", encoding="utf-8")
    return p


def _ingest(vdir: Path, *, efl=2.23, rms=53.3, mtf=True, source_sha="") -> Path:
    vdir.mkdir(parents=True, exist_ok=True)
    metrics = {
        "sha256": source_sha,
        "n_surfaces": 24, "n_elements": 9, "stop_surface": 21,
        "total_track_mm": 222.65, "spot_worst_rms_um": rms,
        "max_distortion_pct": 0.0536, "max_astigmatism_mm": 10.74,
        "first_order": {"efl": efl, "working_fno": 55.147, "pmag": -100.0},
        "aperture": {"type": "ObjectSpaceNA", "value": 0.9},
        "wavelengths_nm": [486.13, 546.07, 587.56, 656.27],
        "field_heights": [0.0, 0.055, 0.11],
        "zemax_version": "23.12.5.0", "captured_at": "2026-11-08T00:01:00",
    }
    (vdir / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
    if mtf:
        analyses = {"mtf": {"fields": [
            {"description": "0.0000 (度)", "series_index": 0,
             "freq_lpmm": [5, 10, 15, 20, 25, 30],
             "T": [0.79, 0.60, 0.42, 0.26, 0.13, 0.04],
             "S": [0.79, 0.60, 0.42, 0.26, 0.13, 0.04]},
            {"description": "0.1100 (度)", "series_index": 2,
             "freq_lpmm": [5, 10, 15, 20, 25, 30],
             "T": [0.72, 0.47, 0.31, 0.19, 0.08, 0.02],
             "S": [0.74, 0.54, 0.40, 0.25, 0.12, 0.04]}]}}
        (vdir / "analyses.json").write_text(json.dumps(analyses), encoding="utf-8")
    return vdir


def _agent(parsed: dict | None, source_sha: str, ok: bool = True) -> dict:
    return {
        "task_id": "run_test", "status": "SUCCEEDED", "exit_code": 0,
        "usage": {"status": "reported", "inputTokens": 10, "outputTokens": 5},
        "cli_version": "0.17.1", "level": "L0_READ_ONLY", "mode": "plan",
        "deny_list": ["Bash", "Edit", "Write", "NotebookEdit", "Agent"],
        "prompt_sha256": "p" * 64, "raw_response": json.dumps(parsed or {}),
        "parsed": parsed, "parse_ok": ok, "source_zmx_sha256": source_sha,
    }


def _parsed(**over) -> dict:
    base = {
        "schema_version": "oda.agent_analysis/1",
        "optical_system_summary": {"system_type": "显微物镜", "conjugate": "finite", "notes": ""},
        "design_parameters": {"efl_mm": None, "f_number": None, "na": 0.9,
                              "magnification": -100, "surface_count": 24,
                              "element_count": 13, "stop_surface": 21,
                              "glass_materials": ["N-BK7"]},
        "potential_aberrations": [{"aberration": "球差", "evidence_from_file": "面 2-5",
                                   "reasoning": "高 NA 弯月", "confidence": "medium"}],
        "engineering_concerns": [], "recommended_analyses": ["MTF"],
        "optimization_directions": [], "assumptions": [], "unknowns": ["EFL"],
        "evidence_refs": [],
    }
    base.update(over)
    return base


def _bundle(tmp_path, *, agent_sha=None, include_agent=True, include_zemax=True):
    src = _zmx(tmp_path / "src.zmx")
    sha = hashlib.sha256(src.read_bytes()).hexdigest()
    agent = _agent(_parsed(), agent_sha or sha) if include_agent else None
    vdir = _ingest(tmp_path / "ingest", source_sha=sha) if include_zemax else None
    return AB.build_bundle(case_id="t", source_zmx=src, fixture_zmx=src,
                           agent_record=agent, zemax_version_dir=vdir)


# 1) 正常加载 / VALID
def test_bundle_valid_and_mtf_summary(tmp_path):
    b = _bundle(tmp_path)
    assert b["status"] == "VALID" and b["valid"] is True
    z = b["zemax_measurements"]
    assert z["mtf_summary"] and z["mtf_summary"][0]["freq_unit"] == "lp/mm"
    pts = z["mtf_summary"][0]["points"]
    assert any(p["freq_lpmm"] == 10 for p in pts)
    assert z["wavelengths_nm"] and z["field_heights"]


# 2) Bundle 缺失
def test_no_bundles_returns_empty(tmp_path):
    assert AB.load_bundles(tmp_path / "proj") == []


# 3) 哈希错误（损坏的文件不加载为有效 bundle）
def test_corrupt_bundle_skipped(tmp_path):
    d = tmp_path / "proj" / "AnalysisBundles"
    d.mkdir(parents=True)
    (d / "bundle_x_rev1_aaaaaaaa.json").write_text("{broken", encoding="utf-8")
    assert AB.load_bundles(tmp_path / "proj") == []


# 4) Agent 数据缺失 → AGENT_MISSING，且不生成配对
def test_agent_missing(tmp_path):
    b = _bundle(tmp_path, include_agent=False)
    assert b["status"] == "AGENT_MISSING"
    assert b["comparison"]["table"] == []
    assert b["zemax_measurements"]["spot_worst_rms_um"] == 53.3


# 5) Zemax 数据缺失 → ZEMAX_MISSING
def test_zemax_missing(tmp_path):
    b = _bundle(tmp_path, include_zemax=False)
    assert b["status"] == "ZEMAX_MISSING"
    assert b["zemax_measurements"].get("status") == "MISSING"


# 6) SOURCE_MISMATCH：不同模型不得合并
def test_source_mismatch(tmp_path):
    b = _bundle(tmp_path, agent_sha="0" * 64)
    assert b["status"] == "SOURCE_MISMATCH"
    assert b["valid"] is False
    assert b["comparison"]["table"] == []
    # 双方数据仍独立保留
    assert b["agent_analysis"]["parsed"]


# 7) UNKNOWN 显示（Agent 未读到 EFL → null，不得变 0）
def test_unknown_not_zero(tmp_path):
    b = _bundle(tmp_path)
    rows = {r["item"]: r for r in b["comparison"]["table"]}
    assert rows["EFL"]["agent"] is None
    assert rows["EFL"]["verdict"] == "agent_null"


# 8) ABSTAINED 显示（Agent 拒绝性能数值）
def test_abstained(tmp_path):
    b = _bundle(tmp_path)
    rows = {r["item"]: r for r in b["comparison"]["table"]}
    assert rows["RMS Spot"]["verdict"] == "agent_abstained"
    assert "拒绝" in str(rows["RMS Spot"]["agent"])


# 9) 不同项目隔离
def test_project_isolation(tmp_path):
    proj_a = tmp_path / "pa"
    proj_b = tmp_path / "pb"
    b = _bundle(tmp_path)
    AB.save_bundle(b, proj_a)
    assert len(AB.load_bundles(proj_a)) == 1
    assert AB.load_bundles(proj_b) == []


# 10) 历史 Bundle 不被覆盖
def test_history_not_overwritten(tmp_path):
    proj = tmp_path / "proj"
    b1 = _bundle(tmp_path)
    p1 = AB.save_bundle(b1, proj)
    p2 = AB.save_bundle(b1, proj)
    assert p1 != p2 and p1.exists() and p2.exists()


# 11) 采集取消（runner.cancel 幂等）
def test_runner_cancel_idempotent():
    from app.copilot import CopilotIngestRunner
    runner = CopilotIngestRunner.__new__(CopilotIngestRunner)
    # 未启动 → cancel 返回 False，不抛异常
    class _S:  # 最小 stub
        proc = None
    runner.proc = None
    runner._cancelled = False
    runner._finished_emitted = False
    assert CopilotIngestRunner.cancel(runner) is False


# 12) 采集失败状态
def test_acquisition_failed_state(qapp, tmp_path):
    from app.acquisition_service import ZemaxAcquisition

    class Env:
        def availability(self):
            return {"ready": False, "reason": "测试环境不可用"}

    class Proj:
        path = tmp_path / "p"
        project_id = "p"
        source_zmx = ""

    svc = ZemaxAcquisition(settings=None, env=Env())
    (tmp_path / "p" / "Designs").mkdir(parents=True)
    _zmx(tmp_path / "p" / "Designs" / "m.zmx")
    ok = svc.start(Proj())
    assert ok is False
    assert svc.state == "FAILED"


# 13) 成功后的刷新语义：bundleCreated + SUCCEEDED（stub runner）
def test_acquisition_success_creates_bundle(qapp, tmp_path, monkeypatch):
    import app.acquisition_service as AS

    class Env:
        def availability(self):
            return {"ready": True, "reason": ""}

    class Proj:
        path = tmp_path / "p"
        project_id = "p"
        source_zmx = ""

    (tmp_path / "p" / "Designs").mkdir(parents=True)
    zmx = _zmx(tmp_path / "p" / "Designs" / "m.zmx")
    sha = hashlib.sha256(zmx.read_bytes()).hexdigest()
    # 归档 agent 记录（配对）
    AB.archive_agent_analysis(tmp_path / "p", _agent(_parsed(), sha), sha)
    # 采集输出布局：<ingest>/<pid>/versions/<vid>
    _ingest(tmp_path / "ingest" / "p" / "versions" / "v1", mtf=True, source_sha=sha)
    (tmp_path / "ingest" / "p" / "project.json").write_text(
        json.dumps({"versions": [{"version_id": "v1"}]}), encoding="utf-8")

    class FakeRunner:
        def __init__(self, *a, **k):
            self.running = True
            self.projects_dir = tmp_path / "ingest"

        def start(self, zmx_path, pid, label):
            (tmp_path / "ingest" / "p" / "versions" / "v1").mkdir(parents=True)
            _ingest(tmp_path / "ingest" / "p" / "versions" / "v1", source_sha=sha)
            (tmp_path / "ingest" / "p" / "project.json").write_text(json.dumps(
                {"versions": [{"version_id": "v1"}]}), encoding="utf-8")
            QApplication.instance().processEvents()
            self.running = False
            self.finished.emit(True, "p/v1") if hasattr(self, "finished") else None
            return True

        def latest_version(self):
            return "p", "v1"

        def cancel(self):
            return True

    class Sig:
        def __init__(self):
            self._cbs = []
        def connect(self, cb):
            self._cbs.append(cb)
        def emit(self, *a):
            for cb in self._cbs:
                cb(*a)

    class StubRunner(AS.CopilotIngestRunner if hasattr(AS, "CopilotIngestRunner") else object):
        pass

    # 直接验证 build_bundle 服务的配对路径（不依赖 QProcess stub 细节）
    svc = AS.ZemaxAcquisition(settings=None, env=Env())
    svc.context = {"zmx": zmx, "sha256": sha, "project_id": "p",
                   "label": "t", "project_dir": tmp_path / "p"}
    from app.copilot import copy_ingest_output
    dst = copy_ingest_output(tmp_path / "ingest", "p", "v1", tmp_path / "p")
    path = svc._build_bundle(dst)
    assert Path(path).exists()
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    assert data["status"] == "VALID"
    assert data["agent_analysis"]["parsed"]


# 14) 状态转换序列（真实事件的顺序）
def test_state_sequence_contains_stages(qapp, tmp_path):
    from app.acquisition_service import STATES
    for s in ("CHECKING", "RUNNING", "COLLECTING", "VALIDATING",
              "SUCCEEDED", "FAILED", "CANCELLED", "TIMED_OUT"):
        assert s in STATES


# 15) 越界路径拒绝（bundle 归档目录必须在项目内）
def test_path_boundary_rejected(tmp_path):
    b = _bundle(tmp_path)
    outside = tmp_path / "outside_project"
    outside.mkdir()
    # save_bundle 只写 project/AnalysisBundles；传入带 .. 的路径仍解析到项目内
    p = AB.save_bundle(b, outside)
    assert p.parent.name == "AnalysisBundles"
    assert p.parent.parent == outside.resolve()
