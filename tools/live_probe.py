# -*- coding: utf-8 -*-
"""P3-7 Phase E/F：Adapter 生成 P37_live_probe → 1 次真实 Z Code CLI 调用（L0 plan）。

纪律：
* 密钥只经 SettingsStore.get_api_key() 进入适配器；不打印、不写证据；
* 只启动 1 次 CLI（task_id 固定、目录已存在即中止，绝不覆盖/重试）；
* L0 只读：mode=plan + 固定拒绝清单（Gateway 强制执行）；
* 事后核验：rollout provider/model、临时配置清理、日志/任务文件不含密钥。
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import app.config as cfg  # noqa: E402
from app.agent_gateway import (  # noqa: E402
    GatewayAgent, CliResolver, LEVEL_L0_READ_ONLY, STATUS_SUCCEEDED,
    STATUS_FAILED,
)
from app.provider import provider_from_settings, resolve_api_key  # noqa: E402
from app.settings import SettingsStore  # noqa: E402
from app.zcode_profiles import ZCodeProfileManager  # noqa: E402

PROMPT = "请只回复：\nODA_P37_LIVE_OK\n\n不要执行工具调用。\n不要读取其他文件。\n不要修改任何文件。"
GROUP = "P37_live_probe"
TASK_ID = "p37_live_probe_01"
OUT = ROOT / "docs" / "evidence" / "P37"
PROJECT_DIR = ROOT / "_work" / "p37_project" / "project"
PROFILE_ROOT = ROOT / "_work" / "p37_profiles"
TIMEOUT_S = 300


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def redact_scan(text: str, secret: str) -> bool:
    return bool(secret) and secret in text


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    run_dir = PROJECT_DIR / "AgentRuns" / TASK_ID
    if run_dir.exists():
        print(f"BLOCKED: {run_dir} 已存在 —— 首次真实调用只允许 1 次，拒绝覆盖")
        return 2

    settings = SettingsStore(Path(cfg.SETTINGS_FILE))
    provider = provider_from_settings(settings)
    if provider is None:
        print("BLOCKED: ODA Provider 未配置")
        return 3
    api_key = resolve_api_key(settings)
    if not api_key:
        print("BLOCKED: ODA 安全存储无密钥")
        return 4

    # ---- Phase E：Profile + 双配置 ----
    manager = ZCodeProfileManager(PROFILE_ROOT)
    profile = manager.prepare_for_run(
        GROUP, provider, api_key, provider_display_name=provider.provider_id)
    adapter_cfg = profile.adapter.build_personal_config()
    rule = adapter_cfg["config"]["providerConfigRules"]["providerRules"][0]
    model_rule = adapter_cfg["config"]["modelConfigRules"]["providerModelRules"][0]
    personal_path = Path(profile.personal_config)
    personal_text = personal_path.read_text(encoding="utf-8")
    phase_e = {
        "schema": "oda.p37.adapter/1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "group": GROUP,
        "profile": profile.to_json(),
        "personal_config_exists": personal_path.exists(),
        "personal_config_contains_key": redact_scan(personal_text, api_key),
        "personal_config_sha256": sha(personal_text),
        "provider_rule": {
            "configured": bool(rule.get("providerId")),
            "protocol": rule["config"]["api"]["type"],
            "group": rule["config"]["group"],
            "access_type": rule["config"]["access"]["type"],
            "apiKey_present": bool(rule["config"]["access"].get("apiKey")),
        },
        "model_rule": {
            "configured": bool(model_rule.get("modelId") and model_rule.get("providerId")),
            "properties": model_rule["config"]["properties"],
            "optionSpecs": model_rule["config"]["optionSpecs"],
        },
        "default_model_selected": bool(adapter_cfg["config"]["defaultModelSelection"]),
        "manualProviderModelRules_present":
            "manualProviderModelRules" in adapter_cfg["config"]["modelConfigRules"],
        "env_pair": sorted(profile.env or {}),
        "capabilities": "not inferred; configure only from observed CLI metadata",
        "manifest": str(PROFILE_ROOT / "manifests" / f"profile_{GROUP}.json"),
    }
    (OUT / "adapter_evidence.json").write_text(
        json.dumps(phase_e, ensure_ascii=False, indent=1), encoding="utf-8")
    print("Phase E OK: profile =", profile.root)
    print("  key in generated config (expected True, value never logged):",
          phase_e["personal_config_contains_key"])

    # ---- Phase F：唯一一次真实调用 ----
    app = QApplication.instance() or QApplication([])
    spec = CliResolver.resolve(settings.data)
    if not spec:
        print("BLOCKED: CLI 不可用")
        manager.cleanup(GROUP)
        return 5
    gw = GatewayAgent(spec)
    started = datetime.now()
    task = gw.start_task(
        PROJECT_DIR, "P37_LiveProbe", PROMPT,
        mode="plan", timeout_seconds=TIMEOUT_S,
        level=LEVEL_L0_READ_ONLY, task_id=TASK_ID,
        provider=provider, profile=profile, profile_manager=manager,
    )
    loop = QEventLoop()
    task_done = {"id": None}

    def on_finished(task_id: str):
        task_done["id"] = task_id
        loop.quit()

    gw.taskFinished.connect(on_finished)
    QTimer.singleShot((TIMEOUT_S + 60) * 1000, loop.quit)
    loop.exec()
    elapsed = (datetime.now() - started).total_seconds()

    task_json_path = run_dir / "task.json"
    task_json = json.loads(task_json_path.read_text(encoding="utf-8")) \
        if task_json_path.exists() else {}
    stdout = (run_dir / "logs" / "stdout.log").read_text(
        encoding="utf-8", errors="replace") if (run_dir / "logs" / "stdout.log").exists() else ""
    stderr = (run_dir / "logs" / "stderr.log").read_text(
        encoding="utf-8", errors="replace") if (run_dir / "logs" / "stderr.log").exists() else ""

    # rollout 回读（隔离 home）
    rollout_dir = profile.home / ".zcode" / "cli" / "rollout"
    rollout_files = sorted(rollout_dir.glob("model-io-*.jsonl"),
                           key=lambda p: p.stat().st_mtime) if rollout_dir.exists() else []
    rollout_models = []
    for f in rollout_files:
        try:
            first = json.loads(f.read_text(encoding="utf-8", errors="replace").splitlines()[0])
        except (OSError, ValueError, IndexError):
            continue
        rollout_models.append({"file": f.name,
                               "model_record_present": bool(first.get("model"))})

    cleanup = task_json.get("profile_cleanup") or {}
    session_db = list((profile.home / ".zcode" / "cli" / "db").glob("*.sqlite")) \
        if (profile.home / ".zcode" / "cli" / "db").exists() else []
    phase_f = {
        "schema": "oda.p37.live_call/1",
        "executed_at": started.astimezone().isoformat(timespec="seconds"),
        "elapsed_seconds": round(elapsed, 1),
        "prompt": PROMPT,
        "prompt_sha256": sha(PROMPT),
        "task_id": TASK_ID,
        "final_status": task_json.get("final_status"),
        "exit_code": task_json.get("exit_code"),
        "execution_mode": task_json.get("execution_mode"),
        "execution_level": task_json.get("execution_level"),
        "disallowed_tools": task_json.get("disallowed_tools"),
        "provider_configured": bool(task_json.get("provider")),
        "profile_group": task_json.get("profile_group"),
        "profile_home": task_json.get("profile_home"),
        "model_check": {
            "status": (task_json.get("model_check") or {}).get("status"),
            "verified": (task_json.get("model_check") or {}).get("status") == "MODEL_MATCH",
        },
        "profile_cleanup": cleanup,
        "token_usage": task_json.get("token_usage"),
        "summary": task_json.get("summary"),
        "stdout": stdout,
        "stderr_tail": stderr[-4000:],
        "stdout_sha256": sha(stdout),
        "response_exact_ok": "ODA_P37_LIVE_OK" in stdout,
        "rollout": {"session_count": len(rollout_files), "models": rollout_models},
        "isolated_session_db": [p.name for p in session_db],
        "key_leak_scan": {
            "task_json": redact_scan(task_json_path.read_text(encoding="utf-8")
                                     if task_json_path.exists() else "", api_key),
            "stdout": redact_scan(stdout, api_key),
            "stderr": redact_scan(stderr, api_key),
            "manifest": redact_scan(
                (PROFILE_ROOT / "manifests" / f"profile_{GROUP}.json").read_text(
                    encoding="utf-8"), api_key),
        },
        "temp_config_exists_after": personal_path.exists(),
        "task_json_path": str(task_json_path),
        "stdout_path": str(run_dir / "logs" / "stdout.log"),
        "stderr_path": str(run_dir / "logs" / "stderr.log"),
    }
    (OUT / "live_call_evidence.json").write_text(
        json.dumps(phase_f, ensure_ascii=False, indent=1), encoding="utf-8")

    print("Phase F done:", task_json.get("final_status"), "exit=", task_json.get("exit_code"),
          "elapsed=", round(elapsed, 1))
    print("  model_check:", task_json.get("model_check"))
    print("  temp config exists after:", personal_path.exists())
    print("  key leak scan:", phase_f["key_leak_scan"])
    return 0 if task_json.get("final_status") in (STATUS_SUCCEEDED, STATUS_FAILED) else 1


if __name__ == "__main__":
    sys.exit(main())
