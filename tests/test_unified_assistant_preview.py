"""HTTP-level checks for the isolated preview; no browser, Qt, engines, or network.

Run directly: python -I tests/test_unified_assistant_preview.py
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools import unified_assistant_preview as preview  # noqa: E402


class PreviewHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="oda-preview-http-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ui = self.root / "ui"
        (self.ui / "assets").mkdir(parents=True)
        (self.ui / "index.html").write_text(
            '<!doctype html><html><head><title>App</title></head><body>'
            '<script src="qrc:///qtwebchannel/qwebchannel.js"></script>'
            '<script src="assets/app.js"></script></body></html>', encoding="utf-8")
        (self.ui / "assets" / "app.js").write_text("// test UI asset", encoding="utf-8")
        self.state = preview.PreviewState(self.ui, self.root / "data")
        self.server = preview.PreviewHTTPServer(self.state)
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.client = build_opener(ProxyHandler({}))
        self.origin = self.server.origin

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def request(self, path, value=None, method=None, headers=None):
        body = json.dumps(value, ensure_ascii=False).encode("utf-8") if value is not None else None
        request = Request(self.origin + path, data=body, method=method,
                          headers={"Content-Type": "application/json", **(headers or {})})
        try:
            response = self.client.open(request, timeout=4)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read()
            content = json.loads(raw) if "application/json" in response.headers.get("Content-Type", "") else raw.decode("utf-8")
            return response.status, content, response.headers

    def call(self, method, **payload):
        status, result, _ = self.request("/api/contract", {"method": method, "payload": payload})
        self.assertEqual(status, 200, result)
        return result

    def snapshot(self):
        status, state, _ = self.request("/__state")
        self.assertEqual(status, 200)
        return state

    def test_fixture_and_injected_bridge_are_isolated_and_audited(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        state = self.snapshot()
        self.assertEqual(state["contract"]["raw_inputs"][0]["text"], preview.FIXTURE_TEXT)
        modes = [entry["request"]["mode"] for entry in state["audit"] if entry["method"] == "setMode"]
        self.assertEqual(modes, ["assignment", "learning", "expert", "guided"])
        self.assertGreaterEqual(sum(entry["method"] == "nextQuestion" for entry in state["audit"]), 4)
        self.assertEqual(sum(entry["method"] == "answer" for entry in state["audit"]), 2)
        self.assertEqual(state["contract"]["version"], 7)
        for path in self.state.data_dir.rglob("*"):
            self.assertTrue(path.resolve().is_relative_to(self.state.data_dir))
        status, html, headers = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn(preview.FIXTURE_TITLE, html)
        self.assertLess(html.index("window.ODA_PAYLOAD"), html.index('src="assets/app.js"'))
        self.assertIn("__odaAiParseDispatch(ok, payload)", html)
        self.assertIn("new CustomEvent('odaAIParseFinished'", html)
        self.assertIn("fetch(path", html)
        self.assertNotIn('src="qrc:', html)
        self.assertIn("connect-src 'self'", headers["Content-Security-Policy"])
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(self.request("/assets/app.js")[1], "// test UI asset")

    def test_real_parse_manual_answer_and_restart_persist_one_project(self):
        before = self.snapshot()["contract"]
        with patch.object(preview.CS, "dispatch", wraps=preview.CS.dispatch) as dispatch:
            parsed = self.call("parse", text=preview.FIXTURE_TEXT, save=True)
            self.assertEqual(dispatch.call_args.args[0], "parse")
        self.assertTrue(parsed["ok"])
        self.assertTrue(parsed["saved"])
        self.assertTrue(parsed["_saved"])
        self.assertEqual(parsed["contract"]["parameters"]["f_number"]["value"], 2.8)
        self.assertEqual(parsed["contract"]["parameters"]["track_max_mm"]["value"], 90)
        self.assertEqual(parsed["rev"], before["version"] + 1)
        manual = self.call("setCells", cells=[{"key": "efl_mm", "value": 24}], save=True,
                           summary="手动填写测试参数")
        self.assertTrue(manual["saved"])
        self.assertEqual(manual["contract"]["structured"]["efl_mm"]["value"], 24)
        self.assertTrue(manual["contract"]["parameters"]["efl_mm"]["confirmed"])
        answered = self.call("answer", key="field_deg", value=84, save=True, summary="回答测试澄清")
        self.assertTrue(answered["saved"])
        persisted = self.snapshot()
        file = self.state.project_dir / "requirement.json"
        self.assertEqual(json.loads(file.read_text(encoding="utf-8"))["version"], answered["rev"])
        restarted = preview.PreviewState(self.ui, self.state.data_dir)
        self.assertEqual(restarted.contract()["parameters"]["field_deg"]["value"], 84)
        self.assertEqual(restarted.snapshot()["audit"], persisted["audit"])
        self.assertIn('"value": 24', self.request("/")[1])
        self.assertTrue(all(entry["origin"] == "fixture" for entry in self.state.audit[:12]))

    def test_fixed_ai_is_labelled_and_real_apply_ai_persists(self):
        before = self.snapshot()["contract"]["version"]
        status, response, _ = self.request("/api/ai-parse", {"text": preview.FIXTURE_TEXT})
        self.assertEqual(status, 200)
        self.assertTrue(response["ok"])
        ai = response["ai"]
        self.assertEqual(ai["_provider"], preview.FAKE_PROVIDER)
        self.assertEqual(ai["_model"], preview.FAKE_MODEL)
        self.assertTrue(ai["_fixture"])
        self.assertEqual(self.snapshot()["contract"]["version"], before)
        result = self.call("applyAi", ai=ai, save=True, summary="固定 fake AI 解析验收")
        self.assertTrue(result["ok"])
        self.assertTrue(result["saved"])
        self.assertEqual(result["contract"]["provenance"]["parse_source"], "ai")
        self.assertEqual(result["contract"]["provenance"]["parse_model"], preview.FAKE_MODEL)
        self.assertEqual(result["contract"]["parameters"]["sensor_width_mm"]["value"], 36)
        self.state.ai_mode = "rules"
        self.assertEqual(self.state.context_and_payload()[0]["ai"]["state"], "unconfigured")
        self.assertFalse(self.request("/api/ai-parse", {"text": preview.FIXTURE_TEXT})[1]["ok"])

    def test_reads_and_unsaved_contract_calls_do_not_persist_or_reset_history(self):
        before = self.snapshot()
        file = self.state.project_dir / "requirement.json"
        raw = file.read_bytes()
        state_raw = self.state.audit_path.read_bytes()
        self.request("/__state")
        self.request("/")
        self.assertEqual(state_raw, self.state.audit_path.read_bytes())
        question = self.call("nextQuestion", save=False)
        self.assertTrue(question["ok"])
        unsaved = self.call("setCells", cells=[{"key": "efl_mm", "value": 28}], save=False)
        self.assertTrue(unsaved["ok"])
        self.assertNotIn("saved", unsaved)
        self.assertEqual(file.read_bytes(), raw)
        self.assertEqual(self.snapshot()["contract"], before["contract"])
        status, result, _ = self.request("/__state", {}, method="POST")
        self.assertEqual(status, 405)
        self.assertFalse(result["ok"])

    def test_dispatch_errors_and_storage_failures_never_report_saved(self):
        unknown = self.call("doesNotExist", save=True)
        self.assertFalse(unknown["ok"])
        self.assertNotIn("saved", unknown)
        raw = (self.state.project_dir / "requirement.json").read_bytes()
        with patch.object(preview.DC, "save_contract", side_effect=OSError("test write failure")):
            status, result, _ = self.request("/api/contract", {
                "method": "setCells", "payload": {"cells": [{"key": "efl_mm", "value": 24}], "save": True}})
        self.assertEqual(status, 500)
        self.assertFalse(result["ok"])
        self.assertNotIn("saved", result)
        self.assertEqual(raw, (self.state.project_dir / "requirement.json").read_bytes())

    def test_external_origin_host_traversal_and_invalid_json_are_rejected(self):
        raw = (self.state.project_dir / "requirement.json").read_bytes()
        status, result, headers = self.request("/api/contract", {"method": "parse", "payload": {}},
                                               headers={"Origin": "http://other.invalid"})
        self.assertEqual(status, 403)
        self.assertFalse(result["ok"])
        self.assertEqual(headers["Connection"], "close")
        self.assertEqual(self.request("/__state", headers={"Host": "other.invalid"})[0], 403)
        self.assertEqual(self.request("/%2e%2e/%2e%2e/private.txt")[0], 403)
        self.assertEqual(self.request("/workspace/Projects/" + preview.PROJECT_ID + "/requirement.json")[0], 404)
        self.assertEqual(self.request("/api/contract", [1, 2])[0], 400)
        self.assertEqual(raw, (self.state.project_dir / "requirement.json").read_bytes())

    def test_refuses_nonempty_user_directory_and_escapes_script_values(self):
        user_dir = self.root / "user-files"
        user_dir.mkdir()
        existing = user_dir / "requirement.json"
        existing.write_text("user content", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "not owned"):
            preview.PreviewState(self.ui, user_dir)
        self.assertEqual(existing.read_text(encoding="utf-8"), "user content")
        injected = copy.deepcopy(self.state.contract())
        injected["raw_inputs"].append({"text": '</script><script>alert("test")</script>'})
        with patch.object(self.state, "contract", return_value=injected):
            html = self.state.html().decode("utf-8")
        self.assertNotIn('</script><script>alert("test")', html)
        self.assertIn("\\u003c/script\\u003e", html)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    unittest.main(verbosity=2)
