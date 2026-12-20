# -*- coding: utf-8 -*-
"""Multi-provider / multi-model AI configuration with secure key storage.

Non-secret provider metadata (name, base URL, API format, model list, enabled
flags, active selection) lives in ``providers.json`` next to settings.json.
API keys live only in Windows Credential Locker (keyring) or a DPAPI-encrypted
fallback file; they are never returned to the UI or written to logs.

The existing single-provider settings (ai.provider/ai.model/ai.endpoint +
keyring ai_api_key) are migrated automatically on first load.
"""
from __future__ import annotations

import json
import logging
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

from . import config

log = logging.getLogger(__name__)

SCHEMA = "oda.providers/1"
SUPPORTED_API_FORMATS = (
    "openai-chat-completions",
    "openai-responses",
    "anthropic-messages",
    "google-generative-ai",
    "google-interactions",
)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _slug(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", str(text or "").strip().lower()).strip("-")
    if not s:
        s = "provider"
    if not s[0].isalpha():
        s = "p-" + s
    return s[:32]


def _valid_url(url: str) -> bool:
    try:
        from urllib.parse import urlparse
        u = urlparse(str(url or "").strip())
        return u.scheme in ("http", "https") and bool(u.netloc)
    except Exception:
        return False


class ProviderStore:
    def __init__(self, settings):
        self.settings = settings
        self.path = None
        p = getattr(settings, "path", None)
        if p:
            self.path = Path(p).parent / "providers.json"
        self._mem: dict | None = None
        self._key_cache: dict[tuple, str | None] = {}
        data = self._load(create_migrate=True)
        if data.get("providers"):
            self._sync_legacy_fields(data)

    # ------------------------------------------------------------------ #
    # persistence
    # ------------------------------------------------------------------ #
    def _empty(self) -> dict:
        return {"schema": SCHEMA, "updated_at": _now(),
                "providers": [], "active": {"provider_id": "", "model_id": ""}}

    def _read_raw(self) -> dict | None:
        if self.path and self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(d, dict) and isinstance(d.get("providers"), list):
                    d.setdefault("schema", SCHEMA)
                    d.setdefault("active", {"provider_id": "", "model_id": ""})
                    if not isinstance(d.get("active"), dict):
                        d["active"] = {"provider_id": "", "model_id": ""}
                    return d
            except Exception:
                pass
        return self._mem

    def _save(self, data: dict) -> None:
        data["schema"] = SCHEMA
        data["updated_at"] = _now()
        self._mem = data
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                           encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception as exc:
            log.warning("failed to save providers.json: %s", type(exc).__name__)

    def _load(self, create_migrate: bool = False) -> dict:
        data = self._read_raw()
        if data is None:
            data = self._empty()
            migrated = False
            if create_migrate:
                migrated = self._migrate_legacy(data)
            if migrated or not self.path:
                self._save(data)
            return data
        if create_migrate and not data.get("providers"):
            if self._migrate_legacy(data):
                self._save(data)
        return data

    def _migrate_legacy(self, data: dict) -> bool:
        """Migrate legacy single-provider settings into providers.json."""
        try:
            provider = str(self.settings.get("ai.provider", "none") or "none").strip()
            model = str(self.settings.get("ai.model", "") or "").strip()
            endpoint = str(self.settings.get("ai.endpoint", "") or "").strip().rstrip("/")
        except Exception:
            return False
        if provider in ("", "none") or not model or not endpoint:
            return False
        pid = _slug(provider)
        key_ok = False
        legacy_key = None
        try:
            legacy_key = self.settings.get_api_key()
        except Exception:
            legacy_key = None
        if legacy_key and hasattr(self.settings, "set_provider_key"):
            try:
                key_ok = bool(self.settings.set_provider_key(pid, legacy_key))
            except Exception:
                key_ok = False
        entry = {
            "id": pid,
            "name": provider,
            "base_url": endpoint,
            "api_format": "openai-chat-completions",
            "enabled": True,
            "models": [{"id": model, "name": model, "enabled": True}],
            "created_at": _now(),
            "updated_at": _now(),
            "legacy_key": True,
        }
        data["providers"] = [entry]
        data["active"] = {"provider_id": pid, "model_id": model}
        data["migrated_from_legacy"] = True
        if key_ok:
            entry["key_saved"] = True
        log.info("migrated legacy AI provider to providers.json: %s/%s", pid, model)
        return True

    # ------------------------------------------------------------------ #
    # key helpers
    # ------------------------------------------------------------------ #
    def _key_cache_stamp(self) -> int:
        try:
            return self.path.stat().st_mtime_ns if self.path and self.path.exists() else 0
        except OSError:
            return 0

    def _get_key(self, provider: dict) -> str | None:
        pid = str(provider.get("id") or "")
        cache_key = (pid, bool(provider.get("legacy_key")), self._key_cache_stamp())
        if cache_key in self._key_cache:
            return self._key_cache[cache_key]
        key = None
        if hasattr(self.settings, "get_provider_key"):
            try:
                k = self.settings.get_provider_key(pid)
                if k:
                    key = k
            except Exception:
                pass
        if not key and provider.get("legacy_key"):
            try:
                key = self.settings.get_api_key()
            except Exception:
                key = None
        self._key_cache[cache_key] = key
        if len(self._key_cache) > 64:
            self._key_cache = {cache_key: key}
        return key

    def has_key(self, provider: dict) -> bool:
        return bool(self._get_key(provider))

    def _set_key(self, pid: str, key: str) -> bool:
        if hasattr(self.settings, "set_provider_key"):
            try:
                return bool(self.settings.set_provider_key(pid, key))
            except Exception:
                return False
        return False

    def _clear_key(self, pid: str) -> None:
        if hasattr(self.settings, "clear_provider_key"):
            try:
                self.settings.clear_provider_key(pid)
            except Exception:
                pass

    # ------------------------------------------------------------------ #
    # sanitized views
    # ------------------------------------------------------------------ #
    def _sanitize(self, provider: dict) -> dict:
        has_key = self.has_key(provider)
        return {
            "id": provider.get("id", ""),
            "name": provider.get("name", ""),
            "base_url": provider.get("base_url", ""),
            "api_format": provider.get("api_format", "openai-chat-completions"),
            "enabled": bool(provider.get("enabled", True)),
            "models": [{"id": m.get("id", ""), "name": m.get("name", m.get("id", "")),
                        "enabled": bool(m.get("enabled", True))}
                       for m in (provider.get("models") or []) if isinstance(m, dict)],
            "has_key": has_key,
            "key_mask": "••••••••" if has_key else "",
            "created_at": provider.get("created_at", ""),
            "updated_at": provider.get("updated_at", ""),
        }

    def _sync_legacy_fields(self, data: dict) -> None:
        """Keep legacy settings keys pointing at the active provider/model so
        older modules and status indicators stay consistent."""
        p, m = self._effective(data)
        try:
            if p:
                self.settings.set("ai.provider", p.get("id", ""))
                self.settings.set("ai.endpoint", p.get("base_url", ""))
                self.settings.set("ai.model", m.get("id", "") if m else "")
                self.settings.set("ai.key_saved", self.has_key(p))
                self.settings.set("ai.last_status",
                                  "configured" if self.has_key(p) and m else "unconfigured")
            else:
                self.settings.set("ai.provider", "none")
                self.settings.set("ai.model", "")
                self.settings.set("ai.endpoint", "")
                self.settings.set("ai.key_saved", False)
                self.settings.set("ai.last_status", "unconfigured")
            if hasattr(self.settings, "save"):
                self.settings.save()
        except Exception:
            pass

    def _effective(self, data: dict) -> tuple[dict | None, dict | None]:
        providers = [p for p in (data.get("providers") or []) if isinstance(p, dict)]
        active = data.get("active") or {}
        ap = next((p for p in providers if p.get("id") == active.get("provider_id")), None)
        if ap is not None and not ap.get("enabled", True):
            ap = None
        if ap is None:
            ap = next((p for p in providers if p.get("enabled", True)), None)
        if ap is None:
            return None, None
        models = [m for m in (ap.get("models") or [])
                  if isinstance(m, dict) and m.get("enabled", True)]
        am = next((m for m in models if m.get("id") == active.get("model_id")
                   and ap.get("id") == active.get("provider_id")), None)
        if am is None:
            am = models[0] if models else None
        return ap, am

    # ------------------------------------------------------------------ #
    # public API
    # ------------------------------------------------------------------ #
    def state(self) -> dict:
        data = self._load()
        providers = [self._sanitize(p) for p in (data.get("providers") or [])
                     if isinstance(p, dict)]
        ap, am = self._effective(data)
        active = ({"provider_id": ap.get("id", ""), "model_id": am.get("id", "")}
                  if ap and am else {"provider_id": "", "model_id": ""})
        return {
            "schema": "oda.providers_state/1",
            "providers": providers,
            "active": active,
            "supported_api_formats": list(SUPPORTED_API_FORMATS),
            "migrated_from_legacy": bool(data.get("migrated_from_legacy")),
            "active_ready": bool(ap and am and self.has_key(ap)),
        }

    def active_config(self) -> dict | None:
        data = self._load()
        ap, am = self._effective(data)
        if not ap or not am:
            return None
        key = self._get_key(ap)
        return {
            "provider_id": ap.get("id", ""),
            "provider_name": ap.get("name", ""),
            "base_url": ap.get("base_url", ""),
            "api_format": ap.get("api_format", "openai-chat-completions"),
            "model_id": am.get("id", ""),
            "model_name": am.get("name", am.get("id", "")),
            "api_key": key or "",
        }

    def set_active(self, provider_id: str, model_id: str) -> dict:
        data = self._load()
        p = next((x for x in data.get("providers") or []
                  if isinstance(x, dict) and x.get("id") == provider_id), None)
        if not p:
            return {"ok": False, "error": "供应商不存在"}
        if not p.get("enabled", True):
            return {"ok": False, "error": "供应商已禁用"}
        m = next((x for x in (p.get("models") or [])
                  if isinstance(x, dict) and x.get("id") == model_id), None)
        if not m:
            return {"ok": False, "error": "模型不存在"}
        if not m.get("enabled", True):
            return {"ok": False, "error": "模型已禁用"}
        data["active"] = {"provider_id": provider_id, "model_id": model_id}
        self._save(data)
        self._sync_legacy_fields(data)
        return {"ok": True, **self.state()}

    def save_provider(self, payload: dict) -> dict:
        payload = dict(payload or {})
        data = self._load()
        pid = str(payload.get("id") or "").strip()
        existing = None
        if pid:
            existing = next((x for x in data.get("providers") or []
                             if isinstance(x, dict) and x.get("id") == pid), None)
            if existing is None:
                return {"ok": False, "error": "要编辑的供应商不存在"}
        name = str(payload.get("name") or "").strip()
        if not name:
            return {"ok": False, "error": "请输入供应商名称"}
        base_url = str(payload.get("base_url") or "").strip().rstrip("/")
        if not _valid_url(base_url):
            return {"ok": False, "error": "Base URL 必须是 http(s) 地址"}
        api_format = str(payload.get("api_format") or "openai-chat-completions").strip()
        if api_format not in SUPPORTED_API_FORMATS:
            return {"ok": False, "error": f"不支持的 API 格式：{api_format}"}
        raw_models = payload.get("models")
        if not isinstance(raw_models, list):
            raw_models = []
        models = []
        seen = set()
        for item in raw_models:
            if isinstance(item, str):
                mid, mname, men = item.strip(), item.strip(), True
            elif isinstance(item, dict):
                mid = str(item.get("id") or "").strip()
                mname = str(item.get("name") or mid).strip() or mid
                men = bool(item.get("enabled", True))
            else:
                continue
            if not mid or mid in seen:
                continue
            seen.add(mid)
            models.append({"id": mid, "name": mname, "enabled": men})
        if not models:
            return {"ok": False, "error": "至少添加一个模型"}
        if not pid:
            base = _slug(name)
            pid = base
            n = 1
            existing_ids = {x.get("id") for x in data.get("providers") or []
                            if isinstance(x, dict)}
            while pid in existing_ids:
                n += 1
                pid = f"{base}-{n}"
            pid = f"{pid}-{uuid.uuid4().hex[:4]}"
        enabled = bool(payload.get("enabled", True))
        api_key = str(payload.get("api_key") or "").strip()
        if api_key:
            if not self._set_key(pid, api_key):
                return {"ok": False, "error": "API Key 安全存储失败"}
        entry = existing or {"id": pid, "created_at": _now()}
        entry.update({
            "name": name, "base_url": base_url, "api_format": api_format,
            "enabled": enabled, "models": models, "updated_at": _now(),
        })
        if existing is None:
            data.setdefault("providers", []).append(entry)
        else:
            existing.update(entry)
        # ensure active is valid
        cur = data.get("active") or {}
        if existing is None and not cur.get("provider_id"):
            data["active"] = {"provider_id": pid,
                              "model_id": (models[0]["id"] if models else "")}
        else:
            cur_pid = cur.get("provider_id")
            cur_mid = cur.get("model_id")
            if cur_pid == pid:
                if not any(m["id"] == cur_mid and m["enabled"] for m in models):
                    good = next((m for m in models if m["enabled"]), None)
                    if good:
                        data["active"] = {"provider_id": pid, "model_id": good["id"]}
        ap, am = self._effective(data)
        if ap and am:
            data["active"] = {"provider_id": ap["id"], "model_id": am["id"]}
        self._save(data)
        self._sync_legacy_fields(data)
        return {"ok": True, "provider_id": pid, **self.state()}

    def delete_provider(self, provider_id: str) -> dict:
        data = self._load()
        before = len(data.get("providers") or [])
        data["providers"] = [p for p in (data.get("providers") or [])
                             if not (isinstance(p, dict) and p.get("id") == provider_id)]
        if len(data["providers"]) == before:
            return {"ok": False, "error": "供应商不存在"}
        self._clear_key(provider_id)
        if (data.get("active") or {}).get("provider_id") == provider_id:
            data["active"] = {"provider_id": "", "model_id": ""}
        ap, am = self._effective(data)
        if ap and am:
            data["active"] = {"provider_id": ap["id"], "model_id": am["id"]}
        self._save(data)
        self._sync_legacy_fields(data)
        return {"ok": True, **self.state()}

    def set_enabled(self, provider_id: str, enabled: bool,
                    model_id: str = "") -> dict:
        data = self._load()
        p = next((x for x in data.get("providers") or []
                  if isinstance(x, dict) and x.get("id") == provider_id), None)
        if not p:
            return {"ok": False, "error": "供应商不存在"}
        if model_id:
            m = next((x for x in (p.get("models") or [])
                      if isinstance(x, dict) and x.get("id") == model_id), None)
            if not m:
                return {"ok": False, "error": "模型不存在"}
            m["enabled"] = bool(enabled)
        else:
            p["enabled"] = bool(enabled)
        p["updated_at"] = _now()
        ap, am = self._effective(data)
        data["active"] = ({"provider_id": ap["id"], "model_id": am["id"]}
                          if ap and am else {"provider_id": "", "model_id": ""})
        self._save(data)
        self._sync_legacy_fields(data)
        return {"ok": True, **self.state()}

    # ------------------------------------------------------------------ #
    # connection test (called from background QThread)
    # ------------------------------------------------------------------ #
    def test_connection(self, payload: dict | None = None) -> dict:
        payload = dict(payload or {})
        data = self._load()
        pid = str(payload.get("provider_id") or "").strip()
        p = next((x for x in data.get("providers") or []
                  if isinstance(x, dict) and x.get("id") == pid), None) if pid else None
        name = str(payload.get("name") or (p or {}).get("name") or "").strip()
        base_url = str(payload.get("base_url") or (p or {}).get("base_url")
                       or "").strip().rstrip("/")
        api_format = str(payload.get("api_format") or (p or {}).get("api_format")
                         or "openai-chat-completions").strip()
        model_id = str(payload.get("model_id") or "").strip()
        if not model_id and p:
            models = payload.get("models") or p.get("models") or []
            for m in models:
                if isinstance(m, dict) and m.get("id") and m.get("enabled", True):
                    model_id = str(m["id"]); break
            if not model_id and models:
                m0 = models[0]
                model_id = str(m0.get("id") or m0) if isinstance(m0, dict) else str(m0)
        key = str(payload.get("api_key") or "").strip()
        if not key and p:
            key = self._get_key(p) or ""
        if not _valid_url(base_url):
            return {"ok": False, "error": "Base URL 无效"}
        if api_format not in SUPPORTED_API_FORMATS:
            return {"ok": False, "error": f"不支持的 API 格式：{api_format}"}
        if not model_id:
            return {"ok": False, "error": "请指定要测试的模型"}
        if not key:
            return {"ok": False, "error": "API Key 未配置"}
        t0 = time.time()
        if api_format == "anthropic-messages":
            url = base_url + "/messages"
            body = {"model": model_id, "max_tokens": 8,
                    "messages": [{"role": "user", "content": "Reply with OK"}]}
            headers = {"x-api-key": key, "anthropic-version": "2023-06-01",
                       "content-type": "application/json"}
        elif api_format == "google-generative-ai":
            url = base_url + "/models/" + urllib.parse.quote(model_id, safe="") + ":generateContent"
            body = {"contents": [{"parts": [{"text": "Reply with OK"}]}],
                    "generationConfig": {"maxOutputTokens": 16}}
            headers = {"x-goog-api-key": key,
                       "content-type": "application/json"}
        elif api_format == "google-interactions":
            url = base_url + "/interactions"
            body = {"model": model_id, "input": "Reply with OK"}
            headers = {"x-goog-api-key": key,
                       "content-type": "application/json"}
        elif api_format == "openai-responses":
            url = base_url + "/responses"
            body = {"model": model_id, "input": "Reply with OK",
                    "max_output_tokens": 16}
            headers = {"Authorization": f"Bearer {key}",
                       "content-type": "application/json"}
        else:
            url = base_url + "/chat/completions"
            body = {"model": model_id, "stream": False,
                    "max_tokens": 8,
                    "messages": [{"role": "user", "content": "Reply with OK"}]}
            headers = {"Authorization": f"Bearer {key}",
                       "content-type": "application/json"}
        headers.setdefault(
            "User-Agent",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")
        headers.setdefault("Accept", "application/json")
        req = urllib.request.Request(
            url, data=json.dumps(body).encode("utf-8"), headers=headers,
            method="POST")

        def _redact(text: str) -> str:
            return str(text or "").replace(key, "••••••••")
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read(64 * 1024).decode("utf-8", "replace")
                status = int(getattr(resp, "status", 200) or 200)
            preview = ""
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    if "choices" in obj and obj["choices"]:
                        preview = str((obj["choices"][0].get("message") or {}).get("content") or "")[:120]
                    elif "content" in obj:
                        c = obj["content"]
                        preview = str(c[0].get("text") if isinstance(c, list) and c else c)[:120]
                    elif "output_text" in obj:
                        preview = str(obj["output_text"])[:120]
                    elif "candidates" in obj and obj["candidates"]:
                        parts = (((obj["candidates"][0] or {}).get("content") or {})
                                 .get("parts") or [])
                        preview = " ".join(str(p.get("text") or "") for p in parts
                                           if isinstance(p, dict))[:120]
                    elif "steps" in obj and isinstance(obj["steps"], list):
                        texts = []
                        for step in obj["steps"]:
                            for c in (step or {}).get("content") or []:
                                if isinstance(c, dict) and c.get("text"):
                                    texts.append(str(c["text"]))
                        preview = " ".join(texts)[:120]
            except Exception:
                preview = raw[:120]
            return {"ok": True, "status_code": status,
                    "latency_ms": int((time.time() - t0) * 1000),
                    "provider": name, "model_id": model_id,
                    "api_format": api_format,
                    "message": "连接成功", "preview": _redact(preview)}
        except urllib.error.HTTPError as exc:
            snippet = ""
            try:
                snippet = exc.read(600).decode("utf-8", "replace")[:300]
            except Exception:
                pass
            return {"ok": False, "status_code": int(exc.code),
                    "latency_ms": int((time.time() - t0) * 1000),
                    "provider": name, "model_id": model_id,
                    "api_format": api_format,
                    "message": f"HTTP {exc.code}", "detail": _redact(snippet)}
        except (urllib.error.URLError, socket.timeout, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            return {"ok": False, "latency_ms": int((time.time() - t0) * 1000),
                    "provider": name, "model_id": model_id,
                    "api_format": api_format,
                    "message": f"连接失败：{str(reason)[:200]}"}
        except Exception as exc:
            return {"ok": False, "latency_ms": int((time.time() - t0) * 1000),
                    "provider": name, "model_id": model_id,
                    "api_format": api_format,
                    "message": f"连接失败：{type(exc).__name__}: {str(exc)[:180]}"}
