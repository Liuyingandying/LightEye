# -*- coding: utf-8 -*-
"""Offline regression tests for the conversation workbench defaults and lazy payload."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent


class _FakeSettings:
    def __init__(self, tmp_path: Path):
        self.path = tmp_path / "settings.json"
        self.data = {"ai": {"provider": "none", "model": "", "endpoint": "",
                            "key_saved": False},
                     "general": {"start_page": "chat"}}
        self.keys = {}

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
        self.path.write_text(json.dumps(self.data, ensure_ascii=False),
                             encoding="utf-8")

    def get_api_key(self):
        return None

    def set_provider_key(self, pid, key):
        self.keys[pid] = key
        return True

    def get_provider_key(self, pid):
        return self.keys.get(pid)

    def has_provider_key(self, pid):
        return pid in self.keys

    def clear_provider_key(self, pid):
        self.keys.pop(pid, None)
        return True


def test_connection_test_covers_all_cli_formats(tmp_path):
    from app.provider_store import ProviderStore, SUPPORTED_API_FORMATS
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("content-length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            seen.append({"path": self.path, "body": body,
                         "auth": self.headers.get("Authorization"),
                         "anthropic": self.headers.get("x-api-key"),
                         "google": self.headers.get("x-goog-api-key")})
            fmt = self.headers.get("x-oda-format", "")
            if self.path.endswith("/messages"):
                out = json.dumps({"content": [{"type": "text", "text": "OK"}]})
            elif self.path.endswith("/responses"):
                out = json.dumps({"output_text": "OK"})
            elif self.path.endswith(":generateContent"):
                out = json.dumps({"candidates": [{"content": {"parts": [{"text": "OK"}]}}]})
            elif self.path.endswith("/interactions"):
                out = json.dumps({"steps": [{"content": [{"text": "OK"}]}]})
            else:
                out = json.dumps({"choices": [{"message": {"content": "OK"}}]})
            data = out.encode("utf-8")
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        store = ProviderStore(_FakeSettings(tmp_path))
        assert set(SUPPORTED_API_FORMATS) == {
            "openai-chat-completions", "openai-responses",
            "anthropic-messages", "google-generative-ai",
            "google-interactions"}
        for fmt in SUPPORTED_API_FORMATS:
            seen.clear()
            res = store.test_connection({
                "name": "Local", "base_url": f"http://127.0.0.1:{port}/v1",
                "api_format": fmt, "api_key": "sk-local-secret",
                "model_id": "test-model"})
            assert res["ok"] is True, (fmt, res)
            assert res["status_code"] == 200
            assert "preview" in res
            assert "sk-local-secret" not in json.dumps(res)
            assert len(seen) == 1
            req = seen[0]
            if fmt != "google-generative-ai":
                assert req["body"].get("model") == "test-model"
                req["body"].get("model") == "test-model"
            if fmt == "anthropic-messages":
                assert req["path"].endswith("/messages")
                assert req["anthropic"] == "sk-local-secret"
            elif fmt == "google-generative-ai":
                assert req["path"].endswith("/models/test-model:generateContent")
                assert req["google"] == "sk-local-secret"
            elif fmt == "google-interactions":
                assert req["path"].endswith("/interactions")
                assert req["google"] == "sk-local-secret"
            elif fmt == "openai-responses":
                assert req["path"].endswith("/responses")
                assert req["auth"] == "Bearer sk-local-secret"
            else:
                assert req["path"].endswith("/chat/completions")
                assert req["auth"] == "Bearer sk-local-secret"
    finally:
        srv.shutdown()
        srv.server_close()


def test_provider_id_is_safe_for_cli_and_validation(tmp_path):
    from app.provider import OdaProvider
    from app.provider_store import ProviderStore
    store = ProviderStore(_FakeSettings(tmp_path))
    r = store.save_provider({
        "name": "2026 自定义网关", "base_url": "https://api.example.com/v1",
        "api_format": "openai-responses", "api_key": "sk-secret",
        "models": [{"id": "m-custom", "name": "Custom", "enabled": True}]})
    assert r["ok"], r
    cfg = store.active_config()
    assert cfg["provider_id"] and cfg["provider_id"][0].isalpha()
    assert cfg["api_format"] == "openai-responses"
    assert cfg["model_id"] == "m-custom"
    p = OdaProvider(cfg["provider_id"], cfg["api_format"], cfg["base_url"],
                    cfg["model_id"], "keyring:test/provider:x")
    assert p.validate() == []


def test_chat_payload_is_lite_and_fast(tmp_path):
    from app.project_data import ProjectDataAdapter
    root = tmp_path / "proj"
    v = root / "versions" / "v1"
    v.mkdir(parents=True)
    (v / "model.zmx").write_text("FAKE", encoding="utf-8")
    (v / "metrics.json").write_text('{"n_surfaces": 3}', encoding="utf-8")
    (root / "requirement.json").write_text(json.dumps({
        "schema": "oda.requirement/2", "version": 1,
        "raw_inputs": [{"text": "test microscope objective"}],
        "system_class": "microscope_objective",
        "parameters": {}}, ensure_ascii=False), encoding="utf-8")
    (root / "project.json").write_text(json.dumps({
        "project_id": "p1", "title": "Test",
        "versions": [{"version_id": "v1", "label": "v1", "dir": "versions/v1"}],
        "latest": "v1"}), encoding="utf-8")
    project = SimpleNamespace(path=root, project_id="p1", name="Test",
                              kind="显微物镜", updated_at="", source_zmx="",
                              sha256="", status="ready", is_ready=True,
                              version_label="v1",
                              versions=[{"version_id": "v1", "label": "v1",
                                         "dir": "versions/v1"}])
    adapter = ProjectDataAdapter(SimpleNamespace(workspace=None))
    lite = adapter.chat_payload_for(project)
    assert lite["lite"] is True
    assert lite["project"]["id"] == "p1"
    assert lite["requirement"]["system_class"] == "microscope_objective"
    assert lite["data"] is None and lite["versions"] == []
    full = adapter.payload_for(project)
    assert not full.get("lite")
    assert "availability" in full and "versions" in full


def test_chat_view_has_no_auto_history_or_old_workflow_cards():
    js = (ROOT / "resources" / "ui" / "assets" / "app.js").read_text(encoding="utf-8")
    start = js.index("function viewChat()")
    end = js.index("function chatResetConversation")
    chat_head = js[start:end]
    assert "contractGateHTML" not in chat_head
    assert "candidateManagerHTML" not in chat_head
    assert "autoDesignPanelHTML" not in chat_head
    bind_start = js.index("function bindChat()")
    bind_end = js.index("window.odaHarnessChanged =", bind_start)
    bind_body = js[bind_start:bind_end]
    # Binding the chat page must not load history or restore an old task.
    assert "listHarnessTasks" not in bind_body
    assert "openChatHistory()" not in bind_body
    assert "getLatestHarnessState" not in bind_body
    # History is only requested from the explicit user action.
    hist_start = js.index("function openChatHistory()")
    hist_body = js[hist_start:hist_start + 800]
    assert "listHarnessTasks" in hist_body


def test_initial_provider_load_waits_for_bridge_and_layout_fits_viewport():
    js = (ROOT / "resources" / "ui" / "assets" / "app.js").read_text(encoding="utf-8")
    djs = (ROOT / "resources" / "ui" / "assets" / "desktop.js").read_text(encoding="utf-8")
    css = (ROOT / "resources" / "ui" / "assets" / "styles.css").read_text(encoding="utf-8")
    assert "oda-desktop-ready" in djs
    assert "oda-desktop-ready" in js
    assert "state.chat.providerRetry" in js
    assert "view-chat" in js and "#view.view-chat" in css
    assert ".chat-head-actions { display: flex; align-items: center; gap: 6px; flex-wrap: nowrap" in css
    # provider connection test must send a realistic UA and redact the key
    ps = (ROOT / "app" / "provider_store.py").read_text(encoding="utf-8")
    assert "User-Agent" in ps and "_redact" in ps
