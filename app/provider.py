# -*- coding: utf-8 -*-
"""ODA Provider 统一数据模型（P3-6 Phase B）。

唯一真相源：ODA settings（`ai.provider / ai.model / ai.endpoint`）+ 现有安全存储
（`SettingsStore.get_api_key()`：keyring → DPAPI → 拒绝）。

本模块不引入第二套密钥存储，也不在数据模型中携带密钥——`credential_ref` 只是引用。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# API formats accepted by Z Code CLI personal provider configs (from the
# installed builtin catalog api.type enum).
SUPPORTED_PROTOCOLS = (
    "openai-chat-completions",
    "openai-responses",
    "anthropic-messages",
    "google-generative-ai",
    "google-interactions",
)
EXTENSION_PROTOCOLS = ()


@dataclass(frozen=True)
class OdaProvider:
    provider_id: str
    protocol: str
    base_url: str
    model_id: str
    credential_ref: str

    def to_json(self) -> dict:
        """逻辑结构（不含密钥；可安全写入 manifest/task.json）。"""
        return {
            "provider_id": self.provider_id,
            "protocol": self.protocol,
            "base_url": self.base_url,
            "model_id": self.model_id,
            "credential_ref": self.credential_ref,
        }

    def validate(self) -> list[str]:
        problems = []
        if not self.provider_id or not re.match(r"^[A-Za-z][A-Za-z0-9_\-\.]{1,63}$", self.provider_id):
            problems.append("provider_id 非法（需字母开头，2–64 位字母数字_-.)")
        if self.protocol not in SUPPORTED_PROTOCOLS:
            if self.protocol in EXTENSION_PROTOCOLS:
                problems.append(f"协议 {self.protocol} 仅为扩展接口，尚未完成真实适配")
            else:
                problems.append(f"不支持的协议：{self.protocol!r}")
        if not self.base_url.startswith(("http://", "https://")):
            problems.append("base_url 必须是 http(s) URL")
        if not self.model_id.strip():
            problems.append("model_id 不能为空")
        if not self.credential_ref.startswith(("keyring:", "dpapi:")):
            problems.append("credential_ref 必须指向 LightEye 安全存储（keyring:/dpapi:）")
        return problems


def credential_ref_for(settings) -> str:
    """当前 ODA 凭据引用（实际读取时走 SettingsStore.get_api_key）。

    P3-7 修正：优先按**实际存在**的存储判定（keyring 条目可读 → keyring），
    避免凭据存于 keyring 而 task.json 写成 dpapi。
    """
    from . import config
    getter = getattr(settings, "_keyring_get", None)
    if callable(getter):
        try:
            if getter():
                return f"keyring:{config.APP_ID}/ai_api_key"
        except Exception:
            pass
    return f"dpapi:{config.APP_ID}/ai_api_key"


def provider_from_settings(settings) -> OdaProvider | None:
    """从 ODA settings 读取 Provider；未配置返回 None（不伪造）。"""
    provider = str(settings.get("ai.provider", "none") or "none")
    endpoint = str(settings.get("ai.endpoint", "") or "").strip().rstrip("/")
    model = str(settings.get("ai.model", "") or "").strip()
    if provider in ("", "none") or not endpoint or not model:
        return None
    return OdaProvider(
        provider_id=provider,
        protocol="openai-chat-completions",
        base_url=endpoint,
        model_id=model,
        credential_ref=credential_ref_for(settings),
    )


def resolve_api_key(settings) -> str | None:
    """通过 ODA 现有安全接口取密钥（不缓存、不落盘、不打印）。"""
    try:
        return settings.get_api_key()
    except Exception:
        return None
