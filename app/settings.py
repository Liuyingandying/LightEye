"""Persistent application settings with secure API-key storage."""
from __future__ import annotations

import base64
import copy
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

from . import config

log = logging.getLogger(__name__)

DEFAULTS: dict[str, Any] = {
    "general": {
        "start_page": "chat",
        "language": "zh_CN",
        "theme": "light",          # light | dark | system
        "startup_behavior": "restore",  # restore | default | workspace
        "remember_window": True,
    },
    "workspace": {
        "current": str(config.DEFAULT_WORKSPACE),
        "default_parent": str(config.WORKSPACES_DIR),
        "recent": [],
        "cache_dir": str(config.CACHE_DIR),
    },
    "copilot": {
        "root": "",
    },
    "zemax": {
        "path": "",
        # Never default to sys.executable: in a frozen build that is the GUI
        # EXE, not a Python interpreter. Empty = resolve at use time.
        "python": "",
        "connection_mode": "extension",
        "last_check": None,
    },
    "ai": {
        "provider": "none",       # none | openai | anthropic | ollama
        "model": "",
        "endpoint": "",
        "key_saved": False,
        "last_test": None,
        "last_status": "unconfigured",
    },
    "data": {
        "log_dir": str(config.LOG_DIR),
        "cache_dir": str(config.CACHE_DIR),
    },
    "window": {
        "geometry": "",
        "state": "",
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class SettingsStore:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or config.SETTINGS_FILE)
        self.data: dict[str, Any] = copy.deepcopy(DEFAULTS)
        self.load()

    # ------------------------------------------------------------------ #
    def load(self) -> None:
        config.ensure_dirs()
        if not self.path.exists():
            self.save()
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.data = _deep_merge(DEFAULTS, raw if isinstance(raw, dict) else {})
        except Exception as exc:
            log.exception("Failed to read settings: %s", exc)
            # Keep the broken file for diagnosis; do not silently destroy it.
            try:
                self.path.with_suffix(".broken.json").write_text(
                    self.path.read_text(encoding="utf-8", errors="replace"), encoding="utf-8"
                )
            except Exception:
                pass
            self.data = copy.deepcopy(DEFAULTS)
            self.save()
        # Normalize on read. Bootstrap persists these fields during its normal
        # settings save, so inspecting an existing workspace stays read-only.
        config.migrate_path_fields(self.get("workspace"), "current", "default_parent",
                                   "cache_dir", "ingest_dir")
        config.migrate_path_fields(self.get("data"), "log_dir", "cache_dir")
        config.migrate_path_fields(self.get("copilot"), "root")
        recent = self.get("workspace.recent")
        if isinstance(recent, list):
            self.set("workspace.recent", [
                str(p) for p in dict.fromkeys(config.migrated_path(x) for x in recent
                                              if isinstance(x, str) and x)
            ])

    def save(self) -> None:
        config.ensure_dirs()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    # ------------------------------------------------------------------ #
    def get(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.data
        for key in dotted.split("."):
            if not isinstance(cur, dict) or key not in cur:
                return default
            cur = cur[key]
        return cur

    def set(self, dotted: str, value: Any) -> None:
        cur = self.data
        parts = dotted.split(".")
        for key in parts[:-1]:
            cur = cur.setdefault(key, {})
        cur[parts[-1]] = value

    def update(self, values: dict[str, Any]) -> None:
        self.data = _deep_merge(self.data, values)
        self.save()

    def add_recent_workspace(self, path: str | Path) -> None:
        p = str(Path(path))
        recent = [x for x in self.get("workspace.recent", []) if x and Path(x).exists()]
        recent = [x for x in recent if x.lower() != p.lower()]
        recent.insert(0, p)
        self.set("workspace.recent", recent[:8])
        self.save()

    def remove_recent_workspace(self, path: str | Path) -> None:
        p = str(Path(path))
        recent = [x for x in self.get("workspace.recent", []) if x.lower() != p.lower()]
        self.set("workspace.recent", recent)
        self.save()

    def reset(self, keep_workspace: bool = True) -> None:
        current = self.get("workspace.current") if keep_workspace else str(config.DEFAULT_WORKSPACE)
        self.data = copy.deepcopy(DEFAULTS)
        if keep_workspace:
            self.set("workspace.current", current)
        self.save()

    # ------------------------------------------------------------------ #
    # Secure API key: keyring (Windows Credential Locker) -> DPAPI -> refuse.
    # The key is never written to settings.json or logs.
    # ------------------------------------------------------------------ #
    def set_api_key(self, key: str) -> bool:
        key = (key or "").strip()
        if not key:
            return self.clear_api_key()
        if self._keyring_set(key):
            self.set("ai.key_saved", True)
            self.save()
            return True
        if self._dpapi_set(key):
            self.set("ai.key_saved", True)
            self.save()
            return True
        return False

    def get_api_key(self) -> str | None:
        if not self.get("ai.key_saved", False):
            return None
        key = self._keyring_get()
        if key:
            return key
        return self._dpapi_get()

    def clear_api_key(self) -> bool:
        self._keyring_clear()
        try:
            if config.SECURE_FILE.exists():
                config.SECURE_FILE.unlink()
        except Exception:
            log.exception("Failed to remove secure key file")
        self.set("ai.key_saved", False)
        self.save()
        return True

    def _keyring_set(self, key: str) -> bool:
        try:
            import keyring
            keyring.set_password(config.APP_ID, "ai_api_key", key)
            return True
        except Exception as exc:
            log.warning("keyring unavailable; falling back to DPAPI: %s", exc)
            return False

    def _keyring_get(self) -> str | None:
        try:
            import keyring
            return keyring.get_password(config.APP_ID, "ai_api_key")
        except Exception:
            return None

    def _keyring_clear(self) -> None:
        try:
            import keyring
            keyring.delete_password(config.APP_ID, "ai_api_key")
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    # Per-provider secret storage (multi-provider AI configuration)
    # ------------------------------------------------------------------ #
    def _provider_secure_file(self) -> Path:
        base = self.path.parent if getattr(self, "path", None) else config.APP_DATA_DIR
        return base / "providers_secure.dat"

    def set_provider_key(self, provider_id: str, key: str) -> bool:
        pid = str(provider_id or "").strip()
        key = (key or "").strip()
        if not pid:
            return False
        if not key:
            return self.clear_provider_key(pid)
        try:
            import keyring
            keyring.set_password(config.APP_ID, f"provider:{pid}", key)
            return True
        except Exception as exc:
            log.warning("keyring unavailable for provider key; falling back to DPAPI: %s", exc)
        try:
            import win32crypt
            blob = win32crypt.CryptProtectData(
                key.encode("utf-8"), f"OpticalDesignAssistant provider {pid}",
                None, None, None, 0)
            f = self._provider_secure_file()
            f.parent.mkdir(parents=True, exist_ok=True)
            data = {}
            if f.exists():
                try:
                    data = json.loads(f.read_text(encoding="utf-8"))
                except Exception:
                    data = {}
            data[pid] = base64.b64encode(blob).decode("ascii")
            tmp = f.with_suffix(f.suffix + ".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, f)
            return True
        except Exception as exc:
            log.error("provider key storage failed: %s", type(exc).__name__)
            return False

    def get_provider_key(self, provider_id: str) -> str | None:
        pid = str(provider_id or "").strip()
        if not pid:
            return None
        try:
            import keyring
            v = keyring.get_password(config.APP_ID, f"provider:{pid}")
            if v:
                return v
        except Exception:
            pass
        try:
            import win32crypt
            f = self._provider_secure_file()
            if not f.exists():
                return None
            data = json.loads(f.read_text(encoding="utf-8"))
            blob = base64.b64decode(data.get(pid) or "")
            if not blob:
                return None
            _desc, plain = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
            return plain.decode("utf-8")
        except Exception:
            return None

    def has_provider_key(self, provider_id: str) -> bool:
        return bool(self.get_provider_key(provider_id))

    def clear_provider_key(self, provider_id: str) -> bool:
        pid = str(provider_id or "").strip()
        if not pid:
            return False
        try:
            import keyring
            keyring.delete_password(config.APP_ID, f"provider:{pid}")
        except Exception:
            pass
        try:
            import win32crypt
            f = self._provider_secure_file()
            if f.exists():
                data = json.loads(f.read_text(encoding="utf-8"))
                if pid in data:
                    data.pop(pid, None)
                    f.write_text(json.dumps(data), encoding="utf-8")
        except Exception:
            pass
        return True

    def _dpapi_set(self, key: str) -> bool:
        try:
            import win32crypt
            blob = win32crypt.CryptProtectData(
                key.encode("utf-8"), "OpticalDesignAssistant AI key", None, None, None, 0
            )
            config.APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
            config.SECURE_FILE.write_text(base64.b64encode(blob).decode("ascii"), encoding="ascii")
            return True
        except Exception as exc:
            log.error("DPAPI key storage failed: %s", exc)
            return False

    def _dpapi_get(self) -> str | None:
        try:
            import win32crypt
            if not config.SECURE_FILE.exists():
                return None
            blob = base64.b64decode(config.SECURE_FILE.read_text(encoding="ascii"))
            _desc, data = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
            return data.decode("utf-8")
        except Exception as exc:
            log.error("DPAPI key read failed: %s", exc)
            return None

    # ------------------------------------------------------------------ #
    def redacted(self) -> dict[str, Any]:
        out = copy.deepcopy(self.data)
        out.get("ai", {}).pop("api_key", None)
        return out
