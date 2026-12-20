"""P3-6 tests — Provider Model / ZCode Adapter / Profile Manager / Gateway wiring.

Fake CLI + Fake Provider（无真实 API 调用）。真实联调标注为 LIVE_PROVIDER_PENDING。
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtCore")
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.agent_gateway import (  # noqa: E402
    ArtifactCollector, CliSpec, GatewayAgent, STATUS_CANCELLED, STATUS_FAILED,
    STATUS_SUCCEEDED, STATUS_TIMED_OUT, TaskRecorder,
)
from app.provider import OdaProvider, SUPPORTED_PROTOCOLS  # noqa: E402
from app.zcode_adapter import ZCodeProviderAdapter  # noqa: E402
from app.zcode_profiles import GROUPS, ZCodeProfileManager  # noqa: E402

FAKE_CLI = ROOT / "tests" / "fake_zcode_cli.py"
PYTHON = sys.executable
FAKE_KEY = "sk-test-DUMMY-KEY-0123456789"


def make_provider(model="fake-model-1") -> OdaProvider:
    return OdaProvider(provider_id="oda-test", protocol="openai-chat-completions",
                       base_url="https://example.invalid/v1", model_id=model,
                       credential_ref="keyring:test/ai_api_key")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(qapp, seconds):
    end = time.time() + seconds
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.03)


def wait_task(qapp, task, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if task.final_status not in ("QUEUED", "RUNNING", "CANCEL_REQUESTED"):
            return task.final_status
        time.sleep(0.03)
    return task.final_status


@pytest.fixture()
def spec():
    return CliSpec(exe=PYTHON, base_args=["-X", "utf8", str(FAKE_CLI)],
                   version="fake-1.0", entry_sha256="f" * 64)


@pytest.fixture()
def manager(tmp_path):
    return ZCodeProfileManager(tmp_path / "Runtime" / "Executors" / "ZCode")


# --------------------------------------------------------------------------- #
# 1) Provider 解析 / 2) Model 传递
# --------------------------------------------------------------------------- #

def test_provider_from_settings_parsing():
    class S:
        def get(self, k, d=None):
            return {"ai.provider": "example-provider", "ai.endpoint": "https://provider.example.invalid/v1",
                    "ai.model": "example-model"}.get(k, d)
        _keyring_available = staticmethod(lambda: False)
    from app.provider import provider_from_settings
    p = provider_from_settings(S())
    assert p.provider_id == "example-provider"
    assert p.model_id == "example-model"
    assert p.protocol == "openai-chat-completions"
    assert p.validate() == []


def test_provider_unconfigured_returns_none():
    class S:
        def get(self, k, d=None):
            return d
        _keyring_available = staticmethod(lambda: False)
    from app.provider import provider_from_settings
    assert provider_from_settings(S()) is None


def test_provider_validation_supports_cli_formats_and_rejects_unknown():
    from app.provider import SUPPORTED_PROTOCOLS
    for fmt in ("openai-chat-completions", "openai-responses",
                "anthropic-messages", "google-generative-ai",
                "google-interactions"):
        assert fmt in SUPPORTED_PROTOCOLS
        p = OdaProvider("x1", fmt, "https://a.b", "m", "keyring:k")
        assert p.validate() == [], (fmt, p.validate())
    bad = OdaProvider("x1", "unknown-protocol", "https://a.b", "m", "keyring:k")
    assert any("不支持的协议" in x for x in bad.validate())


# --------------------------------------------------------------------------- #
# 5) 双配置生成 / 6) manualProviderModelRules 完整
# --------------------------------------------------------------------------- #

def test_adapter_generates_both_configs_with_complete_schema(tmp_path, monkeypatch):
    catalog = tmp_path / "zcode-builtin.json"
    catalog.write_text('{"schemaVersion":1,"config":{}}', encoding="utf-8")
    adapter = ZCodeProviderAdapter(make_provider(), FAKE_KEY, builtin_catalog=catalog)
    res = adapter.write(tmp_path / "config")
    assert res.builtin_path.exists() and res.personal_path.exists()
    assert set(res.env) == {"ZCODE_BUILTIN_PROVIDER_CONFIG_FILE",
                            "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE"}
    cfg = json.loads(res.personal_path.read_text(encoding="utf-8"))
    c = cfg["config"]
    rule = c["providerConfigRules"]["providerRules"][0]
    assert rule["providerId"] == "oda-test"
    assert rule["config"]["api"] == {"type": "openai-chat-completions",
                                     "baseUrl": "https://example.invalid/v1"}
    assert rule["config"]["personalModelIds"] == ["fake-model-1"]
    assert c["defaultModelSelection"] == {"providerId": "oda-test",
                                          "modelId": "fake-model-1"}
    # 关键：manualProviderModelRules 必须存在（P3-5 实测）
    assert "manualProviderModelRules" in c["modelConfigRules"]
    assert c["modelConfigRules"]["manualProviderModelRules"] == []


# --------------------------------------------------------------------------- #
# 3/4) 密钥不进入日志、task.json、manifest
# --------------------------------------------------------------------------- #

def test_api_key_never_leaks_to_task_or_manifest(tmp_path, monkeypatch, qapp, spec):
    mgr = ZCodeProfileManager(tmp_path / "RT")
    prof = mgr.prepare_for_run("G0", make_provider(), FAKE_KEY)
    gw = GatewayAgent(cli_spec=spec)
    task = gw.start_task(tmp_path / "proj", "p1", "hello", mode="plan",
                         timeout_seconds=30, provider=make_provider(),
                         profile=prof, profile_manager=mgr)
    assert wait_task(qapp, task) == STATUS_SUCCEEDED
    task_json = (task.workspace.root / "task.json").read_text(encoding="utf-8")
    assert FAKE_KEY not in task_json
    assert "apiKey" not in task_json
    manifest = (mgr.manifests_dir / "profile_G0.json").read_text(encoding="utf-8")
    assert FAKE_KEY not in manifest
    logs = (task.workspace.root / "logs"
            / "stdout.log").read_text(encoding="utf-8", errors="replace") \
        if (task.workspace.root / "logs" / "stdout.log").exists() else ""
    assert FAKE_KEY not in logs


# --------------------------------------------------------------------------- #
# 7/8/9/10) 四组独立环境 + 模型一致
# --------------------------------------------------------------------------- #

def test_four_profiles_isolated_and_model_consistent(tmp_path):
    mgr = ZCodeProfileManager(tmp_path / "RT")
    profiles = {}
    for g in GROUPS:
        p = mgr.prepare_for_run(g, make_provider(), FAKE_KEY)
        profiles[g] = p
    homes = {str(p.home) for p in profiles.values()}
    dbs = {str(p.database) for p in profiles.values()}
    cfgs = {str(p.config) for p in profiles.values()}
    assert len(homes) == len(dbs) == len(cfgs) == 4
    # 四组同一 Provider/Model
    for g, p in profiles.items():
        cfg = json.loads((p.config / "provider_config.json").read_text(encoding="utf-8"))
        assert cfg["config"]["defaultModelSelection"]["modelId"] == "fake-model-1"
        assert cfg["config"]["providerOrder"] == ["oda-test"]
    # 清理全部
    for g in GROUPS:
        r = mgr.cleanup(g)
        assert r["removed"] and not r["exists_after"]


# --------------------------------------------------------------------------- #
# 11) MODEL_MISMATCH 门禁
# --------------------------------------------------------------------------- #

def test_model_mismatch_gate(tmp_path):
    mgr = ZCodeProfileManager(tmp_path / "RT")
    prof = mgr.prepare_for_run("G0", make_provider(), FAKE_KEY)
    roll = prof.home / ".zcode" / "cli" / "rollout"
    roll.mkdir(parents=True, exist_ok=True)
    (roll / "model-io-sess_test.jsonl").write_text(json.dumps({
        "model": {"providerId": "other-provider", "modelId": "other-model"},
        "request": {}, "response": {}}) + "\n", encoding="utf-8")
    actual = mgr.read_model_from_rollout("G0")
    check = mgr.check_model("oda-test", "fake-model-1", actual)
    assert check["status"] == "MODEL_MISMATCH"
    assert check["match"] is False
    # 一致场景
    actual_ok = {"available": True, "provider_id": "oda-test",
                 "model_id": "fake-model-1",
                 "upstream_models": ["fake-model-1"]}
    assert mgr.check_model("oda-test", "fake-model-1", actual_ok)["status"] == "MODEL_MATCH"


# --------------------------------------------------------------------------- #
# 12/13/14/15) 清理路径：启动失败 / 正常 / 取消 / 超时
# --------------------------------------------------------------------------- #

def _run_with_profile(tmp_path, qapp, spec, prompt, timeout=30,
                      mode="plan", cancel_after=None):
    mgr = ZCodeProfileManager(tmp_path / "RT")
    prof = mgr.prepare_for_run("G0", make_provider(), FAKE_KEY)
    gw = GatewayAgent(cli_spec=spec)
    task = gw.start_task(tmp_path / "proj", "p1", prompt, mode=mode,
                         timeout_seconds=timeout, provider=make_provider(),
                         profile=prof, profile_manager=mgr)
    if cancel_after is not None:
        pump(qapp, cancel_after)
        gw.cancel_task(task.task_id)
    status = wait_task(qapp, task, timeout=max(20, timeout + 10))
    return mgr, prof, task, status


def test_cleanup_on_success(tmp_path, qapp, spec):
    mgr, prof, task, status = _run_with_profile(tmp_path, qapp, spec, "ok")
    assert status == STATUS_SUCCEEDED
    assert not (prof.config / "provider_config.json").exists()
    assert task.profile_cleanup.get("removed") is True


def test_cleanup_on_failure(tmp_path, qapp, spec):
    mgr, prof, task, status = _run_with_profile(tmp_path, qapp, spec,
                                                "[FAKE:exit=3] fail")
    assert status == STATUS_FAILED
    assert not (prof.config / "provider_config.json").exists()


def test_cleanup_on_cancel(tmp_path, qapp, spec):
    mgr, prof, task, status = _run_with_profile(tmp_path, qapp, spec,
                                                "[FAKE:sleep=20]", cancel_after=0.6)
    assert status == STATUS_CANCELLED
    assert not (prof.config / "provider_config.json").exists()


def test_cleanup_on_timeout(tmp_path, qapp, spec):
    mgr, prof, task, status = _run_with_profile(tmp_path, qapp, spec,
                                                "[FAKE:sleep=20]", timeout=1)
    assert status == STATUS_TIMED_OUT
    assert not (prof.config / "provider_config.json").exists()


def test_cleanup_on_start_failure(tmp_path, qapp):
    mgr = ZCodeProfileManager(tmp_path / "RT")
    prof = mgr.prepare_for_run("G0", make_provider(), FAKE_KEY)
    gw = GatewayAgent(cli_spec=CliSpec(exe=str(tmp_path / "missing.exe"),
                                       base_args=[], version="x"))
    task = gw.start_task(tmp_path / "proj", "p1", "x", mode="plan",
                         timeout_seconds=5, provider=make_provider(),
                         profile=prof, profile_manager=mgr)
    status = wait_task(qapp, task, timeout=10)
    assert status in (STATUS_FAILED, "FAILED")
    # 启动失败路径同样清理
    pump(qapp, 0.5)
    assert not (prof.config / "provider_config.json").exists()


# --------------------------------------------------------------------------- #
# 16) 陈旧临时配置清理（只在本 root 内）
# --------------------------------------------------------------------------- #

def test_stale_cleanup_only_our_root(tmp_path):
    mgr = ZCodeProfileManager(tmp_path / "RT")
    old = mgr.prepare_for_run("G0", make_provider(), FAKE_KEY)
    fresh = mgr.prepare_for_run("G1", make_provider(), FAKE_KEY)
    # 把 G0 的配置时间改成 2 小时前
    old_cfg = old.config / "provider_config.json"
    past = time.time() - 7200
    os.utime(old_cfg, (past, past))
    removed = mgr.cleanup_stale(max_age_seconds=3600)
    assert any("G0" in r["path"] for r in removed)
    assert not old_cfg.exists()
    assert (fresh.config / "provider_config.json").exists()   # 未超龄保持


# --------------------------------------------------------------------------- #
# 附加：L0 门禁仍生效；环境仅子进程
# --------------------------------------------------------------------------- #

def test_l0_gate_still_enforced_with_provider(tmp_path):
    mgr = ZCodeProfileManager(tmp_path / "RT")
    prof = mgr.prepare_for_run("G0", make_provider(), FAKE_KEY)
    gw = GatewayAgent(cli_spec=CliSpec(exe=PYTHON, base_args=["-c", "pass"]))
    with pytest.raises(ValueError, match="L0"):
        gw.start_task(tmp_path / "proj", "p1", "x", mode="edit",
                      timeout_seconds=5, provider=make_provider(),
                      profile=prof, profile_manager=mgr)


def test_env_only_in_child_process(tmp_path, qapp, spec):
    before = {k: os.environ.get(k) for k in
              ("ZCODE_BUILTIN_PROVIDER_CONFIG_FILE",
               "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE", "HOME", "USERPROFILE")}
    mgr, prof, task, status = _run_with_profile(tmp_path, qapp, spec, "ok")
    assert status == STATUS_SUCCEEDED
    after = {k: os.environ.get(k) for k in before}
    assert before == after
