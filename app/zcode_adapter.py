# -*- coding: utf-8 -*-
"""ZCode Provider Adapter（P3-6 Phase C）。

把 ODA Provider（provider/model/base_url/key）转换为 Z Code CLI 0.17.1 的配置：

* builtin catalog：从本机安装复制（公开模型目录，无密钥）；
* personal provider config：完整 schema（**含 manualProviderModelRules**，
  P3-5 实测：缺该键会被静默忽略 → "Select a model"），含 API Key；
* env：`ZCODE_BUILTIN_PROVIDER_CONFIG_FILE` 与
  `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE` **成对**提供（P3-5 实测硬要求）。

安全：API Key 只出现在 personal 配置文件内（ACL 限当前用户、用后清理）；
不打印、不写 manifest、不进命令行、不进 task.json。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .provider import OdaProvider


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# A dynamic provider's controls are authoritative only when the installed CLI
# returns that model's explicit capabilities. Never infer capabilities from a
# provider-specific private configuration.
MODEL_CAPABILITY_PRESETS: dict[str, dict] = {}


@dataclass
class AdapterResult:
    builtin_path: Path
    personal_path: Path
    env: dict[str, str]
    config_sha256: str = ""
    builtin_sha256: str = ""
    warnings: list[str] = field(default_factory=list)


class ZCodeProviderAdapter:
    """生成单次运行所需的 provider 配置（不含任何持久密钥副本）。"""

    BUILTIN_CANDIDATES = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "ZCode"
        / "resources" / "config" / "provider" / "zcode-builtin.json",
        Path(r"C:\Program Files\ZCode\resources\config\provider\zcode-builtin.json"),
    ]

    SUPPORTED_API_FORMATS = (
        "openai-chat-completions", "openai-responses",
        "anthropic-messages", "google-generative-ai", "google-interactions")

    def __init__(self, provider: OdaProvider, api_key: str,
                 builtin_catalog: Path | None = None,
                 model_capabilities: dict | None = None,
                 provider_display_name: str | None = None,
                 api_format: str = "openai-chat-completions"):
        self.provider = provider
        self._api_key = api_key
        self._builtin_catalog = builtin_catalog or self._find_builtin()
        self._model_capabilities = model_capabilities or {}
        self._provider_display_name = provider_display_name
        fmt = str(api_format or "openai-chat-completions").strip()
        self._api_format = fmt if fmt in self.SUPPORTED_API_FORMATS else "openai-chat-completions"

    @classmethod
    def for_preset(cls, provider: OdaProvider, api_key: str,
                   preset: str | None = None, **kwargs) -> "ZCodeProviderAdapter":
        """Construct an adapter from a registered capability profile, if any."""
        caps = MODEL_CAPABILITY_PRESETS.get(preset or "") if preset else None
        return cls(provider, api_key, model_capabilities=caps, **kwargs)

    # ------------------------------------------------------------------ #
    @classmethod
    def _find_builtin(cls) -> Path | None:
        explicit = os.environ.get("LIGHTEYE_ZCODE_BUILTIN", "").strip()
        candidates = ([Path(explicit)] if explicit else []) + cls.BUILTIN_CANDIDATES
        for p in candidates:
            if p and p.is_file():
                return p
        return None

    def validate(self) -> list[str]:
        problems = list(self.provider.validate())
        if not self._api_key:
            problems.append("缺少 API Key（LightEye 安全存储未配置）")
        if self._builtin_catalog is None or not Path(self._builtin_catalog).exists():
            problems.append("找不到 Z Code builtin provider catalog（zcode-builtin.json）")
        return problems

    # ------------------------------------------------------------------ #
    def build_personal_config(self) -> dict:
        """personal provider 配置（完整 schema，P3-5 实测）。"""
        p = self.provider
        properties = {"contextWindow": 1000000}
        properties.update(self._model_capabilities.get("properties") or {})
        option_specs = dict(self._model_capabilities.get("optionSpecs") or {})
        display = self._provider_display_name or f"LightEye · {p.provider_id}"
        return {
            "schemaVersion": 1,
            "config": {
                "providerOrder": [p.provider_id],
                "providerConfigRules": {
                    "providerRules": [{
                        "providerId": p.provider_id,
                        "providerName": display,
                        "config": {
                            "group": "standard-personal",
                            "access": {"type": "api-key", "apiKey": self._api_key},
                            "api": {"type": self._api_format,
                                    "baseUrl": p.base_url},
                            "personalModelIds": [p.model_id],
                            "modelOrder": [p.model_id],
                        },
                    }],
                },
                "modelConfigRules": {
                    "providerModelRules": [{
                        "modelId": p.model_id,
                        "config": {"enabled": True,
                                   "properties": properties,
                                   "optionSpecs": option_specs},
                        "providerId": p.provider_id,
                    }],
                    # P3-5 实测：缺此键时配置被静默忽略
                    "manualProviderModelRules": [],
                },
                "defaultModelSelection": {"providerId": p.provider_id,
                                          "modelId": p.model_id},
            },
        }

    def write(self, config_dir: Path) -> AdapterResult:
        """写入 builtin + personal 配置到指定目录（调用方保证目录属于隔离 profile）。"""
        problems = self.validate()
        if problems:
            raise ValueError("Adapter 校验失败：" + "；".join(problems))
        config_dir = Path(config_dir)
        config_dir.mkdir(parents=True, exist_ok=True)

        builtin = config_dir / "zcode-builtin.json"
        if not builtin.exists() or _sha(builtin) != _sha(Path(self._builtin_catalog)):
            shutil.copy2(self._builtin_catalog, builtin)
        personal = config_dir / "provider_config.json"
        personal.write_text(json.dumps(self.build_personal_config(), ensure_ascii=False,
                                       indent=1), encoding="utf-8")
        acl_ok = self._restrict_acl(personal)
        warnings = [] if acl_ok else ["ACL 限制失败（icacls 返回非零）"]
        return AdapterResult(
            builtin_path=builtin, personal_path=personal,
            env=self.env(builtin, personal),
            config_sha256=_sha(personal), builtin_sha256=_sha(builtin),
            warnings=warnings,
        )

    # ------------------------------------------------------------------ #
    def env(self, builtin: Path, personal: Path) -> dict[str, str]:
        """CLI 所需环境变量（只注入子进程；P3-5 实测必须成对）。"""
        return {
            "ZCODE_BUILTIN_PROVIDER_CONFIG_FILE": str(Path(builtin).resolve()),
            "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE": str(Path(personal).resolve()),
        }

    @staticmethod
    def _restrict_acl(path: Path) -> bool:
        if os.name != "nt":
            return True
        user = os.environ.get("USERNAME", "")
        try:
            r = subprocess.run(["icacls", str(path), "/inheritance:r",
                                "/grant:r", f"{user}:F"],
                               capture_output=True, text=True, timeout=20)
            return r.returncode == 0
        except Exception:
            return False
