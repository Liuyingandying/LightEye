# -*- coding: utf-8 -*-
"""Offline tests for multi-provider AI configuration and chat workbench."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent


class _FakeSettings:
    def __init__(self, tmp_path: Path, legacy: dict | None = None):
        self.path = tmp_path / "settings.json"
        self.data = {
            "ai": {"provider": "none", "model": "", "endpoint": "",
                   "key_saved": False},
            "general": {"start_page": "chat"},
        }
        if legacy:
            self.data["ai"].update(legacy)
        self._keys = {}
        self._legacy_key = None

    def get(self, dotted, default=None):
        cur = self.data
        for k in dotted.split("."):
            if not isinstance(cur, dict) or k not in cur:
                return default
            cur = cur[k]
        return cur

    def set(self, dotted, value):
        cur = self.data
        parts = dotted.split(".")
        for k in parts[:-1]:
            cur = cur.setdefault(k, {})
        cur[parts[-1]] = value

    def save(self):
        self.path.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")

    def _keyring_get(self):
        return self._legacy_key

    def get_api_key(self):
        return self._legacy_key

    def set_api_key(self, key):
        self._legacy_key = key
        return True

    def set_provider_key(self, pid, key):
        self._keys[pid] = key
        return True

    def get_provider_key(self, pid):
        return self._keys.get(pid)

    def has_provider_key(self, pid):
        return pid in self._keys

    def clear_provider_key(self, pid):
        self._keys.pop(pid, None)
        return True


def test_migrates_legacy_provider_and_never_writes_secret(tmp_path):
    from app.provider_store import ProviderStore
    s = _FakeSettings(tmp_path, {
        "provider": "example-provider", "model": "example-model",
        "endpoint": "https://ai.example.edu/api/v3", "key_saved": True})
    s._legacy_key = "sk-legacy-secret-value"
    store = ProviderStore(s)
    st = store.state()
    assert st["active"] == {"provider_id": "example-provider", "model_id": "example-model"}
    assert st["providers"][0]["name"] == "example-provider"
    assert st["providers"][0]["has_key"] is True
    assert st["providers"][0]["key_mask"] == "••••••••"
    assert "sk-legacy-secret-value" not in json.dumps(st)
    raw = (tmp_path / "providers.json").read_text(encoding="utf-8")
    assert "sk-legacy-secret-value" not in raw
    cfg = store.active_config()
    assert cfg["api_key"] == "sk-legacy-secret-value"
    assert cfg["api_format"] == "openai-chat-completions"


def test_provider_crud_models_enable_active(tmp_path):
    from app.provider_store import ProviderStore
    s = _FakeSettings(tmp_path)
    store = ProviderStore(s)
    r = store.save_provider({
        "name": "My Gateway", "base_url": "https://api.example.com/v1",
        "api_format": "openai-responses", "api_key": "sk-new-secret",
        "enabled": True,
        "models": [{"id": "m1", "name": "Model One", "enabled": True},
                   {"id": "m2", "name": "Model Two", "enabled": True}]})
    assert r["ok"], r
    pid = r["provider_id"]
    assert "sk-new-secret" not in json.dumps(r)
    assert s.get_provider_key(pid) == "sk-new-secret"
    assert store.active_config()["model_id"] == "m1"
    # add/edit model list + edit provider
    r = store.save_provider({
        "id": pid, "name": "My Gateway v2",
        "base_url": "https://api.example.com/v1",
        "api_format": "anthropic-messages", "enabled": True,
        "models": [{"id": "m1", "enabled": True},
                   {"id": "m2", "enabled": True},
                   {"id": "m3", "enabled": True}]})
    assert r["ok"]
    assert s.get_provider_key(pid) == "sk-new-secret", "blank key must keep old key"
    st = store.state()
    assert st["providers"][0]["name"] == "My Gateway v2"
    assert [m["id"] for m in st["providers"][0]["models"]] == ["m1", "m2", "m3"]
    assert st["providers"][0]["api_format"] == "anthropic-messages"
    # switch active and disable model/provider
    assert store.set_active(pid, "m2")["ok"]
    assert store.state()["active"]["model_id"] == "m2"
    st = store.set_enabled(pid, False, "m2")
    assert st["ok"]
    assert st["active"]["model_id"] != "m2"
    # disable provider -> no active ready
    st = store.set_enabled(pid, False, "")
    assert st["ok"] and st["active_ready"] is False
    assert store.active_config() is None
    # re-enable + delete clears key
    assert store.set_enabled(pid, True, "")["ok"]
    assert store.set_active(pid, "m1")["ok"]
    r = store.delete_provider(pid)
    assert r["ok"] and r["providers"] == []
    assert s.get_provider_key(pid) is None


def test_connection_test_real_http_request(tmp_path):
    from app.provider_store import ProviderStore
    received = {}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("content-length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            received["path"] = self.path
            received["auth"] = self.headers.get("Authorization")
            received["body"] = body
            out = json.dumps({"choices": [{"message": {"content": "OK"}}]}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        s = _FakeSettings(tmp_path)
        store = ProviderStore(s)
        res = store.test_connection({
            "provider_id": "", "name": "Local Test",
            "base_url": f"http://127.0.0.1:{port}/v1",
            "api_format": "openai-chat-completions",
            "api_key": "sk-test-secret", "model_id": "test-model"})
        assert res["ok"] is True, res
        assert res["status_code"] == 200
        assert received["path"] == "/v1/chat/completions"
        assert received["auth"] == "Bearer sk-test-secret"
        assert received["body"]["model"] == "test-model"
        assert "sk-test-secret" not in json.dumps(res)
    finally:
        srv.shutdown()
        srv.server_close()


def test_harness_bridge_and_ui_expose_chat_and_providers():
    b = (ROOT / "app" / "bridge.py").read_text(encoding="utf-8")
    for name in ("getProviders", "saveProvider", "deleteProvider",
                 "setProviderEnabled", "setActiveModel", "testProvider",
                 "listHarnessTasks"):
        assert f"def {name}" in b
    js = (ROOT / "resources" / "ui" / "assets" / "app.js").read_text(encoding="utf-8")
    for token in ("function viewChat", "function openProviderManager",
                  "function openChatHistory", "startHarnessTask(",
                  "sendHarnessInstruction(", "setActiveModel(", "testProvider("):
        assert token in js
    assert "function chatResetConversation" in js
    assert 'page: "chat"' in js
    assert "chat: { num:" in js
    html = (ROOT / "resources" / "ui" / "index.html").read_text(encoding="utf-8")
    assert 'data-page="chat"' in html and 'href="#/chat"' in html
    from app.config import APP_VERSION
    assert f'id="rail-version">v{APP_VERSION}</span>' in html
    # old auto-workflow cards must not be in the chat panel
    chat_part = js[js.find("function viewChat"):js.find("function chatResetConversation")]
    for legacy in ("contractGateHTML", "candidateManagerHTML", "supervisorPanelHTML",
                   "autoDesignPanelHTML"):
        assert legacy not in chat_part
