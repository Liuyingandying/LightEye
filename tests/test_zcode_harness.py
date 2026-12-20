# -*- coding: utf-8 -*-
"""Offline tests for the Z Code Harness driven ODA architecture.

No real model/Zemax invocation: fake CLI writes only into pytest tmp_path.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6.QtCore")
ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "resources" / "copilot"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from PySide6.QtWidgets import QApplication  # noqa: E402

from app import harness_prompt as HP  # noqa: E402
from app.agent_gateway import CliSpec  # noqa: E402
from app.harness_service import HarnessService  # noqa: E402

FAKE_CLI = ROOT / "tests" / "fake_harness_cli.py"


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


class _Env:
    def python_exe(self):
        return Path(sys.executable)

    def copilot_root(self):
        return ROOT / "resources" / "copilot"


class _Settings:
    data = {"ai.provider": "example-provider", "ai.model": "example-model",
            "ai.endpoint": "https://example.invalid/api/v3"}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def get_api_key(self):
        return "test-key-not-secret"


def _project(tmp_path: Path):
    root = tmp_path / "proj"
    (root / "versions" / "v1").mkdir(parents=True)
    (root / "versions" / "v1" / "model.zmx").write_bytes(b"FAKE_SEED_ZMX_BYTES\n")
    (root / "versions" / "v1" / "osd.json").write_text(
        json.dumps({"system": {"system": "microscope_objective"}}), encoding="utf-8")
    (root / "project.json").write_text(json.dumps({
        "project_id": "proj", "title": "Test Project",
        "versions": [{"version_id": "v1", "label": "v1", "dir": "versions/v1"}],
        "latest": "v1"}), encoding="utf-8")
    req = {
        "schema": "oda.requirement/2", "version": 10, "mode": "guided",
        "raw_inputs": [{"text": "设计一个测试显微物镜，NA 0.9，工作距离 1 mm"}],
        "system_class": "microscope_objective", "system_type": "显微物镜",
        "parameters": {
            "na": {"value": 0.9, "unit": "", "source": "user_specified",
                   "confirmed": True, "evidence": "test"},
            "working_distance_mm": {"value": 1.0, "unit": "mm",
                                    "source": "user_specified",
                                    "confirmed": True, "evidence": "test"},
        },
    }
    (root / "requirement.json").write_text(json.dumps(req), encoding="utf-8")
    return SimpleNamespace(path=str(root), project_id="proj", name="Test Project",
                           kind="显微物镜")


def _service(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "la"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "ra"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    spec = CliSpec(exe=sys.executable,
                   base_args=["-X", "utf8", str(FAKE_CLI)],
                   version="fake-harness-1", entry_sha256="f" * 64)
    svc = HarnessService(_Settings(), _Env(), cli_spec=spec,
                         profile_root=tmp_path / "profiles")
    return svc


def _wait(svc, project, task_id, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        QApplication.instance().processEvents()
        st = svc.state(project, task_id)["state"]
        if st.get("status") in ("SUCCEEDED", "FAILED", "STOPPED", "INTERRUPTED"):
            return st
        time.sleep(0.03)
    return svc.state(project, task_id)["state"]


def test_prompt_builder_is_harness_centric_and_keeps_contract(tmp_path):
    project = _project(tmp_path)
    env = {"python_exe": "C:/python.exe", "tools_dir": "C:/tools",
           "resources_copilot": "C:/copilot", "knowledge_root": "C:/kb"}
    seed_info = {"seed_zmx": "input/seed/model.zmx", "seed_sha256": "a" * 64}
    prompt = HP.build_initial_prompt(
        project_name=project.name, project_id=project.project_id,
        project_path=project.path, workspace=str(tmp_path / "ws"),
        user_request="优化这个显微物镜的 MTF 与工作距离",
        contract={
            "version": 10, "parameters": {
                "na": {"value": 0.9, "unit": "", "source": "user_specified",
                       "confirmed": True},
                "working_distance_mm": {"value": 1.0, "unit": "mm",
                                        "source": "user_specified",
                                        "confirmed": True},
            },
            "hard_constraints": [], "confirmed_constraints": [],
        }, environment=env, seed_info=seed_info)
    assert "优化这个显微物镜的 MTF 与工作距离" in prompt
    assert "na: 0.9" in prompt and "working_distance_mm: 1.0 mm" in prompt
    assert "oda.harness_result/1" in prompt and "final_design.zmx" in prompt
    assert "Shell/Bash" in prompt and "ZOS-API" in prompt
    assert "candidate_plan" not in prompt
    assert "merit_profile" not in prompt
    assert "C:/python.exe" in prompt and "C:/kb" in prompt
    follow = HP.build_followup_prompt(instruction="继续优化工作距离",
                                      workspace=str(tmp_path / "ws"))
    assert "继续优化工作距离" in follow and "harness_result.json" in follow


def test_harness_start_resume_artifacts_and_asset_protection(tmp_path, monkeypatch, qapp):
    project = _project(tmp_path)
    svc = _service(tmp_path, monkeypatch)
    try:
        res = svc.start_task(project, "自主优化当前测试显微物镜并输出最终 ZMX", "test")
        assert res["ok"], res
        tid = res["task_id"]
        st = _wait(svc, project, tid)
        assert st["status"] == "SUCCEEDED", st.get("error")
        assert st["session_id"] == "sess_fake_harness_001"
        assert len(st["turns"]) == 1
        task_dir = Path(st["task_dir"])
        ws = Path(st["workspace"])
        # workspace inputs and read-only seed
        assert (ws / "input" / "requirement.json").exists()
        assert (ws / "input" / "TOOLKIT.md").exists()
        assert (ws / "input" / "environment.json").exists()
        seed = ws / "input" / "seed" / "model.zmx"
        assert seed.exists()
        assert not (seed.stat().st_mode & 0o200), "seed copy must be read-only"
        # fake CLI ran with full native tools, no fixed plan/worker restrictions
        disp = json.loads((task_dir / "logs" / "dispatch_turn_1.json").read_text(
            encoding="utf-8"))
        flat = " ".join(disp["argv_public"])
        assert "--mode yolo" in flat
        assert "--disallowed-tools" not in flat
        assert disp["prompt_sha256"] == hashlib.sha256(
            (task_dir / "prompts" / "turn_1.md").read_bytes()).hexdigest()
        # results scanned back into ODA state
        assert st["result"]["schema"] == "oda.harness_result/1"
        assert st["result"]["_candidate_sha_matches"] is True
        assert st["artifacts"]["final_zmx"].endswith("final_design.zmx")
        assert st["artifacts"]["zmx"]
        assert st["integrity"]["original_assets_unchanged"] is True
        assert (ws / "output" / "report.md").exists()
        # provider config cleaned after turn, session preserved
        prof_cfg = (tmp_path / "profiles" / "profiles" / st["profile_group"]
                    / "config" / "provider_config.json")
        assert not prof_cfg.exists()
        # follow-up resumes the same session and stays in same workspace
        res2 = svc.send_instruction(project, tid, "继续优化工作距离并更新最终结果")
        assert res2["ok"], res2
        st2 = _wait(svc, project, tid)
        assert st2["status"] == "SUCCEEDED"
        assert len(st2["turns"]) == 2
        assert st2["turns"][1]["kind"] == "followup"
        assert st2["turns"][1]["session_id"] == "sess_fake_harness_001"
        disp2 = json.loads((task_dir / "logs" / "dispatch_turn_2.json").read_text(
            encoding="utf-8"))
        assert "--resume" in disp2["argv_public"]
        assert "sess_fake_harness_001" in disp2["argv_public"]
        assert disp2["cwd"] == str(ws)
    finally:
        svc.shutdown()


def test_harness_stale_running_state_recovers_interrupted(tmp_path, monkeypatch, qapp):
    project = _project(tmp_path)
    svc = _service(tmp_path, monkeypatch)
    try:
        res = svc.start_task(project, "测试中断恢复", "stale")
        assert res["ok"]
        tid = res["task_id"]
        # wait process finishes but simulate persisted RUNNING with dead pid
        _wait(svc, project, tid)
        st = svc.state(project, tid)["state"]
        task_dir = Path(st["task_dir"])
        raw = json.loads((task_dir / "task.json").read_text(encoding="utf-8"))
        raw["status"] = "RUNNING"
        raw["stage"] = "CLI_TURN_1"
        raw["pid"] = 999999
        raw["turns"][-1]["status"] = "RUNNING"
        (task_dir / "task.json").write_text(json.dumps(raw), encoding="utf-8")
        svc._tasks.pop(tid, None)
        monkeypatch.setattr(svc, "_pid_is_cli", lambda pid: False)
        st2 = svc.state(project, tid)["state"]
        assert st2["status"] == "INTERRUPTED"
        assert st2["stage"] == "INTERRUPTED"
        assert "继续任务" in st2["error"]["message"]
    finally:
        svc.shutdown()


def test_optical_ops_vars_excludes_cover_glass_thickness():
    from tools import harness_optical_ops as HO
    osd = {"surfaces": [
        {"index": 0, "type": "Standard", "comment": "OBJECT", "radius": None,
         "is_plane": True, "thickness": 0.0, "material": ""},
        {"index": 1, "type": "Standard", "comment": "CG front", "radius": None,
         "is_plane": True, "thickness": 0.17, "material": "N-BK7"},
        {"index": 2, "type": "Standard", "comment": "cover->L1", "radius": None,
         "is_plane": True, "thickness": 0.09, "material": ""},
        {"index": 3, "type": "Standard", "comment": "L1", "radius": -1.89,
         "is_plane": False, "thickness": 0.85, "material": "K-LAFK58"},
        {"index": 4, "type": "Standard", "comment": "IMAGE", "radius": None,
         "is_plane": True, "thickness": 0.0, "material": ""},
    ]}
    spec = HO.derive_vars(osd)
    ids = [v["id"] for v in spec["variables"]]
    assert spec["cover_glass_surface_excluded"] == 1
    assert "S1_T" not in ids, "cover glass thickness must stay fixed at 0.17 mm"
    assert "S2_T" in ids and "S3_R" in ids


def test_bridge_and_ui_expose_harness_as_primary_entry(tmp_path):
    from app.bridge import DesktopBridge
    bridge_src = Path(ROOT / "app" / "bridge.py").read_text(encoding="utf-8")
    for name in ("startHarnessTask", "getHarnessState", "getLatestHarnessState",
                 "stopHarnessTask", "sendHarnessInstruction",
                 "continueHarnessTask", "openHarnessPath"):
        assert f"def {name}" in bridge_src
    js = (ROOT / "resources" / "ui" / "assets" / "app.js").read_text(
        encoding="utf-8")
    assert "function harnessPanelHTML" in js
    assert "Z Code 自主设计工作台" in js
    assert "startHarnessTask(" in js
    assert "sendHarnessInstruction(" in js
    assert "continueHarnessTask(" in js
    assert "${harnessPanelHTML()}" in js
    assert js.count("${harnessPanelHTML()}") >= 2
    # legacy panel function not mounted as main flow
    iteration_part = js[js.find("function viewIteration"):js.find("function viewIteration") + 9000]
    assert "autoDesignPanelHTML()" not in iteration_part
    # syntax check JS via Node if available
    import shutil
    import subprocess
    node = shutil.which("node")
    if node:
        r = subprocess.run([node, "--check",
                            str(ROOT / "resources" / "ui" / "assets" / "app.js")],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-2000:]
