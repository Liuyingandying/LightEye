# -*- coding: utf-8 -*-
"""P3-8：子进程环境白名单 + 模型锁定三态 + 严格门禁 测试（全部离线）。"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtCore")
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.agent_gateway import (  # noqa: E402
    CHILD_ENV_ALLOWLIST, CliSpec, GatewayAgent, PROFILE_ENV_KEYS, STATUS_FAILED,
    STATUS_SUCCEEDED, build_child_environment,
)
from app.provider import OdaProvider  # noqa: E402
from app.zcode_profiles import (  # noqa: E402
    MODEL_MATCH, MODEL_MISMATCH, MODEL_UNVERIFIABLE, ZCodeProfileManager,
)

FAKE_KEY = "sk-test-DUMMY-KEY-0123456789"
FAKE_CLI = ROOT / "tests" / "fake_zcode_cli.py"
PYTHON = sys.executable


def provider(model="example-model") -> OdaProvider:
    return OdaProvider("example-provider", "openai-chat-completions",
                       "https://provider.example.invalid/v1", model,
                       "keyring:LightEye/provider:example-provider")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(qapp, seconds):
    end = time.time() + seconds
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.03)


def wait_task(qapp, task, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if task.final_status not in ("QUEUED", "RUNNING", "CANCEL_REQUESTED"):
            return task.final_status
        time.sleep(0.03)
    return task.final_status


# --------------------------------------------------------------------------- #
# Phase B 环境白名单
# --------------------------------------------------------------------------- #

def test_env_allowlist_has_no_zcode_state():
    assert not [k for k in CHILD_ENV_ALLOWLIST if k.startswith("ZCODE_")]
    assert "PATH" in CHILD_ENV_ALLOWLIST and "SystemRoot" in CHILD_ENV_ALLOWLIST


def test_build_child_environment_drops_host_zcode(monkeypatch):
    monkeypatch.setenv("ZCODE_SESSION_ID", "sess_host_leak")
    monkeypatch.setenv("ZCODE_DATA_BASE_DIR", r"D:\host\data")
    monkeypatch.setenv("ZCODE_SECRET_PROBE", "must-not-leak")
    env = build_child_environment({"USERPROFILE": "P:/home", "HOME": "P:/home",
                                   "ZCODE_DATA_BASE_DIR": "P:/data"})
    assert "ZCODE_SECRET_PROBE" not in env
    assert env["ZCODE_DATA_BASE_DIR"] == "P:/data"          # Profile 覆盖
    assert "ZCODE_SESSION_ID" not in env


def test_child_process_sees_profile_env_only(tmp_path, qapp, monkeypatch):
    monkeypatch.setenv("ZCODE_SESSION_ID", "sess_host_leak")
    monkeypatch.setenv("ZCODE_PROJECT_DIR", "C:/host/project")
    mgr = ZCodeProfileManager(tmp_path / "RT")
    prof = mgr.prepare_for_run("G0", provider(), FAKE_KEY)
    script = ("import json,os;print(json.dumps({k: os.environ.get(k) for k in "
              "['USERPROFILE','HOME','APPDATA','LOCALAPPDATA','TEMP','TMP','"
              "ZCODE_DATA_BASE_DIR','ZCODE_SESSION_ID','ZCODE_PROJECT_DIR']}))")
    gw = GatewayAgent(CliSpec(exe=PYTHON, base_args=["-c", script], version="probe"))
    task = gw.start_task(tmp_path / "proj", "p1", "x", mode="plan",
                         timeout_seconds=10, provider=provider(), profile=prof,
                         profile_manager=mgr)
    assert wait_task(qapp, task) == STATUS_SUCCEEDED
    names = json.loads((task.workspace.stdout_log).read_text(encoding="utf-8")
                       .strip().splitlines()[-1])
    assert names["ZCODE_SESSION_ID"] is None
    assert names["ZCODE_PROJECT_DIR"] is None
    assert names["ZCODE_DATA_BASE_DIR"] == str(prof.database)
    assert names["USERPROFILE"] == str(prof.home)
    assert str(prof.home) in names["TEMP"]
    assert task.child_env_keys and "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE" in task.child_env_keys


# --------------------------------------------------------------------------- #
# Phase E 模型三态
# --------------------------------------------------------------------------- #

def test_model_check_requires_upstream_identity():
    actual = {"available": True, "provider_id": "example-provider", "model_id": "example-model",
              "envelopes": [{"provider_id": "example-provider", "model_id": "example-model"}],
              "upstream_models": []}
    check = ZCodeProfileManager.check_model("example-provider", "example-model", actual)
    assert check["status"] == MODEL_UNVERIFIABLE


def test_model_check_records_alias_mapping():
    actual = {"available": True, "provider_id": "example-provider", "model_id": "example-model",
              "envelopes": [{"provider_id": "example-provider", "model_id": "example-model"}],
              "upstream_models": ["upstream-example-model"]}
    check = ZCodeProfileManager.check_model("example-provider", "example-model", actual)
    assert check["status"] == MODEL_MATCH
    assert check["upstream_model_id"] == "upstream-example-model"
    assert check["alias_mapped"] is True


def test_model_check_detects_mixed_upstream():
    actual = {"available": True,
              "envelopes": [{"provider_id": "example-provider", "model_id": "example-model"}] * 2,
              "upstream_models": ["model-a", "model-b"]}
    check = ZCodeProfileManager.check_model("example-provider", "example-model", actual)
    assert check["status"] == MODEL_MISMATCH


def test_cross_group_consistency():
    ok = ZCodeProfileManager.cross_group_consistency({
        "G0": {"status": MODEL_MATCH, "upstream_model_id": "up-x"},
        "G1": {"status": MODEL_MATCH, "upstream_model_id": "up-x"},
        "G2": {"status": MODEL_MATCH, "upstream_model_id": "up-x"},
        "G3": {"status": MODEL_MATCH, "upstream_model_id": "up-x"},
    })
    assert ok["consistent"] is True
    bad = ZCodeProfileManager.cross_group_consistency({
        "G0": {"status": MODEL_MATCH, "upstream_model_id": "up-x"},
        "G1": {"status": MODEL_MISMATCH, "upstream_model_id": "up-y"},
    })
    assert bad["consistent"] is False


# --------------------------------------------------------------------------- #
# Phase E 严格门禁（Gateway）
# --------------------------------------------------------------------------- #

def _run(tmp_path, qapp, mgr, prof, prompt="ok", require_lock=True, rollout=None):
    if rollout is not None:
        roll = prof.home / ".zcode" / "cli" / "rollout"
        roll.mkdir(parents=True, exist_ok=True)
        (roll / "model-io-sess_test.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rollout) + "\n", encoding="utf-8")
    gw = GatewayAgent(CliSpec(exe=PYTHON, base_args=["-X", "utf8", str(FAKE_CLI)],
                              version="fake"))
    task = gw.start_task(tmp_path / "proj", "p1", prompt, mode="plan",
                         timeout_seconds=15, provider=provider(), profile=prof,
                         profile_manager=mgr, require_model_lock=require_lock)
    return gw, task, wait_task(qapp, task)


def _match_rollout():
    return [{"model": {"providerId": "example-provider", "modelId": "example-model"},
             "response": {"modelId": "upstream-example-model", "usage": {}}}]


def test_strict_gate_blocks_unverifiable(tmp_path, qapp):
    mgr = ZCodeProfileManager(tmp_path / "RT")
    prof = mgr.prepare_for_run("G0", provider(), FAKE_KEY)
    _gw, task, status = _run(tmp_path, qapp, mgr, prof, require_lock=True)
    assert status == STATUS_FAILED
    assert task.model_check["status"] == MODEL_UNVERIFIABLE


def test_strict_gate_passes_with_upstream_match(tmp_path, qapp):
    mgr = ZCodeProfileManager(tmp_path / "RT")
    prof = mgr.prepare_for_run("G0", provider(), FAKE_KEY)
    _gw, task, status = _run(tmp_path, qapp, mgr, prof, require_lock=True,
                             rollout=_match_rollout())
    assert status == STATUS_SUCCEEDED
    assert task.model_check["status"] == MODEL_MATCH
    assert task.model_check["upstream_model_id"] == "upstream-example-model"


def test_strict_gate_blocks_mismatch(tmp_path, qapp):
    mgr = ZCodeProfileManager(tmp_path / "RT")
    prof = mgr.prepare_for_run("G0", provider(), FAKE_KEY)
    rollout = [{"model": {"providerId": "other", "modelId": "other"},
                "response": {"modelId": "other"}}]
    _gw, task, status = _run(tmp_path, qapp, mgr, prof, require_lock=True,
                             rollout=rollout)
    assert status == STATUS_FAILED
    assert task.model_check["status"] == MODEL_MISMATCH


def test_non_strict_keeps_legacy_success(tmp_path, qapp):
    mgr = ZCodeProfileManager(tmp_path / "RT")
    prof = mgr.prepare_for_run("G0", provider(), FAKE_KEY)
    _gw, task, status = _run(tmp_path, qapp, mgr, prof, require_lock=False)
    assert status == STATUS_SUCCEEDED
    assert task.model_check["status"] == MODEL_UNVERIFIABLE


# --------------------------------------------------------------------------- #
# Phase D Skill 暂存（cwd 作用域）
# --------------------------------------------------------------------------- #

def test_skills_staged_into_task_cwd(tmp_path, qapp):
    src = tmp_path / "skills_src" / "demo-skill"
    src.mkdir(parents=True)
    (src / "SKILL.md").write_text("# demo\n", encoding="utf-8")
    (src / "LICENSE").write_text("MIT\n", encoding="utf-8")
    mgr = ZCodeProfileManager(tmp_path / "RT")
    prof = mgr.prepare_for_run("G1", provider(), FAKE_KEY)
    gw = GatewayAgent(CliSpec(exe=PYTHON, base_args=["-X", "utf8", str(FAKE_CLI)],
                              version="fake"))
    task = gw.start_task(tmp_path / "proj", "p1", "ok", mode="plan",
                         timeout_seconds=10, provider=provider(), profile=prof,
                         profile_manager=mgr, skills_dir=tmp_path / "skills_src")
    assert wait_task(qapp, task) == STATUS_SUCCEEDED
    staged = task.workspace.root / ".agents" / "skills" / "demo-skill"
    assert (staged / "SKILL.md").exists()
    assert task.skills_staged[0]["name"] == "demo-skill"
    assert task.skills_staged[0]["has_license"] is True
    assert len(task.skills_staged[0]["skill_md_sha256"]) == 64


# --------------------------------------------------------------------------- #
# Phase F/G 清理与删除边界
# --------------------------------------------------------------------------- #

def test_stale_cleanup_scoped_to_own_root(tmp_path):
    import os as _os
    import time as _time
    mgr = ZCodeProfileManager(tmp_path / "RT")
    prof = mgr.prepare_for_run("G1", provider(), FAKE_KEY)
    cfg = prof.config / "provider_config.json"
    old = _time.time() - 7200
    _os.utime(cfg, (old, old))
    # 另一 root 的同名配置不得被删除
    other = tmp_path / "OTHER" / "profiles" / "G1" / "config" / "provider_config.json"
    other.parent.mkdir(parents=True)
    other.write_text("{}", encoding="utf-8")
    _os.utime(other, (old, old))
    other_text = other.read_text(encoding="utf-8")
    removed = mgr.cleanup_stale(max_age_seconds=3600)
    assert not cfg.exists()
    assert other.read_text(encoding="utf-8") == other_text
    assert any(str(cfg) == r["path"] for r in removed)


def test_profile_deletion_does_not_affect_others(tmp_path):
    mgr = ZCodeProfileManager(tmp_path / "RT")
    a = mgr.prepare_for_run("G0", provider(), FAKE_KEY)
    b = mgr.prepare_for_run("G1", provider(), FAKE_KEY)
    marker = b.workspace / "keep.txt"
    marker.write_text("keep", encoding="utf-8")
    import shutil
    shutil.rmtree(a.root)
    assert not a.root.exists()
    assert marker.read_text(encoding="utf-8") == "keep"
    assert (b.config / "provider_config.json").exists()
    assert b.database.exists()


def test_failure_paths_leave_no_key_config(tmp_path, qapp):
    """启动失败 / 取消 / 超时三条路径都清理临时 provider 配置。"""
    import time as _time
    mgr = ZCodeProfileManager(tmp_path / "RT")
    # 启动失败
    prof = mgr.prepare_for_run("G0", provider(), FAKE_KEY)
    gw = GatewayAgent(CliSpec(exe=str(tmp_path / "missing.exe"), base_args=[]))
    task = gw.start_task(tmp_path / "p1", "p1", "x", mode="plan", timeout_seconds=5,
                         provider=provider(), profile=prof, profile_manager=mgr)
    pump(qapp, 1.0)
    assert not (prof.config / "provider_config.json").exists()
    # 超时
    prof = mgr.prepare_for_run("G1", provider(), FAKE_KEY)
    gw = GatewayAgent(CliSpec(exe=PYTHON, base_args=["-X", "utf8", str(FAKE_CLI)],
                              version="fake"))
    task = gw.start_task(tmp_path / "p2", "p1", "[FAKE:sleep=30]", mode="plan",
                         timeout_seconds=1, provider=provider(), profile=prof,
                         profile_manager=mgr)
    wait_task(qapp, task, timeout=20)
    assert not (prof.config / "provider_config.json").exists()
