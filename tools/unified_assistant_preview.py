#!/usr/bin/env python3
"""Loopback-only, offline UI acceptance harness (no Qt, provider, or Zemax).

Run with ``python -I tools/unified_assistant_preview.py --port 8765``.
``--ui-root ../phase3_core_loop/resources/ui`` previews the older UI against
exactly the same contract service. Use separate ``--data-dir`` directories for
before/after comparisons. An omitted data directory is created with mkdtemp;
an explicit directory must be empty or already owned by this harness. Saved
requirements and audit survive reloads/restarts. ``--ai-mode rules`` selects
the real local rule parser; the default fake AI returns a labelled fixed sample.

POST /api/contract: {"method": "answer", "payload": {"key": "efl_mm",
                     "value": 24, "save": true, "summary": "测试澄清"}}
POST /api/ai-parse: {"text": "..."}; GET /__state: read-only persisted audit.
Only contract_service.dispatch and design_contract persistence are imported;
desktop settings, credentials, installation discovery, and engines are unused.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
import tempfile
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

# Ordinary tool scripts must also work under Python's isolated (-I) mode.
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from app import contract_service as CS  # noqa: E402
from app import design_contract as DC  # noqa: E402
from resources.copilot.core.oda_paths import oda_root  # noqa: E402

FIXTURE_TEXT = "设计一个 F/2.8、全画幅、总长小于 90 mm 的广角物镜"
FIXTURE_TITLE = "离线验收测试样例 · F/2.8 全画幅广角（非真实项目）"
PROJECT_ID = "unified-assistant-fixture"
FAKE_PROVIDER = "FAKE OFFLINE · fixed requirement fixture (no model)"
FAKE_MODEL = "fake-wide-angle-fixture-v1"
OWNER_SCHEMA = "oda.unified-assistant-preview/1"
MUTATIONS = frozenset(("parse", "applyAi", "answer", "setMode", "setCells",
                       "resumeQuestions", "save"))
MAX_BODY = 2 * 1024 * 1024


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _script_json(value: object) -> str:
    return (_json(value).replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("&", "\\u0026").replace("\u2028", "\\u2028")
            .replace("\u2029", "\\u2029"))


BRIDGE_SCRIPT = r"""
(() => {
  const post = async (path, body) => {
    const response = await fetch(path, {
      method: 'POST', mode: 'same-origin', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `HTTP ${response.status}`);
    return result;
  };
  const failure = error => ({ok: false, error: String(error)});
  window.odaAIParseFinished = (ok, payload) => {
    window.dispatchEvent(new CustomEvent('odaAIParseFinished', {
      detail: {ok, payload, provider: window.ODA_CONTEXT.ai.provider}
    }));
    // Both shipped app.js versions consume this desktop.js signal dispatcher.
    if (typeof window.__odaAiParseDispatch === 'function') {
      window.__odaAiParseDispatch(ok, payload);
    }
  };
  const disabled = (...args) => {
    const result = {ok: false, error: '离线测试样例：此桌面/引擎操作未启用'};
    if (typeof args[args.length - 1] === 'function') args[args.length - 1](JSON.stringify(result));
    if (window.odaToast) window.odaToast(result.error);
    return false;
  };
  window.odaDesktop = {
    contractCall(method, payloadJSON, callback) {
      let payload;
      try { payload = JSON.parse(payloadJSON || '{}'); }
      catch (error) { if (callback) callback(JSON.stringify(failure(error))); return; }
      const pending = post('/api/contract', {method, payload}).catch(failure);
      pending.then(result => { if (callback) callback(JSON.stringify(result)); });
      return pending;
    },
    aiParse(text) {
      return post('/api/ai-parse', {text}).then(result => {
        window.odaAIParseFinished(result.ok, result.ok ? JSON.stringify(result.ai) : result.error);
      }).catch(error => window.odaAIParseFinished(false, String(error)));
    },
    getContext(callback) { const raw = JSON.stringify(window.ODA_CONTEXT); if (callback) callback(raw); return raw; },
    openProject(id) { if (id === window.ODA_CONTEXT.project.id) location.hash = '#/assistant'; else disabled(); },
    openWorkspace: disabled, newProject: disabled, importZmx: disabled,
    runIngest: disabled, openSettings: disabled, openLogs: disabled, openAbout: disabled,
    startZemaxAnalysis: disabled, startAutoDesign: disabled,
    saveIterationRecord: disabled
  };
  document.addEventListener('DOMContentLoaded', () => { window.odaDesktopReady = true; });
})();
"""


class PreviewState:
    def __init__(self, ui_root: Path, data_dir: Path | None = None,
                 ai_mode: str = "fake"):
        self.ui_root = Path(ui_root).resolve()
        if not (self.ui_root / "index.html").is_file():
            raise ValueError(f"UI root has no index.html: {self.ui_root}")
        if ai_mode not in ("fake", "rules"):
            raise ValueError("ai_mode must be fake or rules")
        self.ai_mode = ai_mode
        if data_dir is None:
            temp_root = oda_root() / "Build" / "Temp"
            temp_root.mkdir(parents=True, exist_ok=True)
            data_dir = tempfile.mkdtemp(prefix="oda-unified-preview-", dir=temp_root)
        root = Path(data_dir)
        if root.is_symlink():
            raise ValueError("data-dir must not be a symlink")
        self.data_dir = root.resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        marker = self.safe_path(".unified-assistant-preview.json")
        fresh = not any(self.data_dir.iterdir())
        if not fresh:
            if not marker.is_file() or json.loads(marker.read_text(encoding="utf-8")) != {
                    "schema": OWNER_SCHEMA, "project_id": PROJECT_ID}:
                raise ValueError("Refusing non-empty data-dir not owned by this preview")
        self.workspace_dir = self.safe_path("workspace")
        self.project_dir = self.safe_path("workspace", "Projects", PROJECT_ID)
        self.audit_path = self.safe_path("audit.jsonl")
        self._check_store_paths()
        if fresh:
            marker.write_text(_json({"schema": OWNER_SCHEMA, "project_id": PROJECT_ID}),
                              encoding="utf-8")
            self.project_dir.mkdir(parents=True, exist_ok=True)
        self.audit = [json.loads(line) for line in self.audit_path.read_text(
            encoding="utf-8").splitlines() if line] if self.audit_path.exists() else []
        if fresh:
            self._seed_fixture()
        elif DC.load_contract(self.project_dir) is None:
            raise ValueError("Owned preview has no valid saved requirement; use a new data-dir")

    def safe_path(self, *parts: str) -> Path:
        path = self.data_dir.joinpath(*parts)
        if not path.resolve().is_relative_to(self.data_dir):
            raise ValueError("Preview data path escapes data-dir")
        return path

    def _check_store_paths(self) -> None:
        for name in ("requirement.json", "requirement.json.tmp", "requirement.v1.bak.json"):
            self.safe_path("workspace", "Projects", PROJECT_ID, name)
        self.safe_path("audit.jsonl")

    def contract(self) -> dict:
        self._check_store_paths()
        return DC.load_contract(self.project_dir) or DC.empty_contract()

    def _record(self, method: str, request: dict, before: dict,
                result: dict, origin: str) -> None:
        after = self.contract()
        entry = {
            "seq": len(self.audit) + 1,
            "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "origin": origin, "method": method,
            "request": {k: v for k, v in request.items() if k != "contract"},
            "ok": bool(result.get("ok")), "saved": bool(result.get("_saved")),
            "rev_before": before["version"], "rev_after": after["version"],
            "mode_before": before["mode"], "mode_after": after["mode"],
            "contract_sha256": DC.contract_sha256(after),
        }
        for key in ("question", "error", "notes", "messages"):
            if key in result:
                entry[key] = result[key]
        self._check_store_paths()
        with self.audit_path.open("a", encoding="utf-8") as stream:
            stream.write(_json(entry) + "\n")
        self.audit.append(entry)

    def call_contract(self, method: str, payload: dict, origin: str = "ui") -> dict:
        before = self.contract()
        request = copy.deepcopy(payload)
        request.setdefault("contract", before)
        result = CS.dispatch(method, request)
        if result.get("ok") and method in MUTATIONS and request.get("save"):
            self._check_store_paths()
            saved = DC.save_contract(
                self.project_dir, result.get("contract") or request["contract"],
                str(request.get("action") or method),
                str(request.get("summary") or f"离线测试样例：{method}"))
            result.update(contract=saved, rev=saved["version"], _saved=True, saved=True,
                          saved_message=f"测试项目契约已保存 · REV {saved['version']}")
        if result.get("ok") and method == "prompt" and request.get("save"):
            record = (result.get("prompt") or {}).get("record")
            if record:
                digest = hashlib.sha256(_json(record).encode("utf-8")).hexdigest()[:16]
                folder = self.safe_path("workspace", "Projects", PROJECT_ID, "prompt_compilations")
                folder.mkdir(exist_ok=True)
                target = self.safe_path("workspace", "Projects", PROJECT_ID,
                                        "prompt_compilations", f"prompt_{digest}.json")
                target.write_text(_json(record), encoding="utf-8")
                record["persisted_path"] = str(target)
        if isinstance(result.get("contract"), dict):
            result["contract"]["structured"] = DC.v2_to_structured(result["contract"])
        self._record(method, request, before, result, origin)
        return result

    def _seed_fixture(self) -> None:
        def call(method: str, **payload: object) -> dict:
            result = self.call_contract(method, payload, origin="fixture")
            if not result.get("ok"):
                raise RuntimeError(f"Fixture {method} failed: {result.get('error')}")
            return result

        call("parse", text=FIXTURE_TEXT, save=True, summary="测试样例：初始需求规则解析")
        for mode in ("assignment", "learning", "expert", "guided"):
            call("setMode", mode=mode, save=True,
                 summary=f"测试样例历史：setMode → {mode}")
        for _ in range(2):
            question = call("nextQuestion", save=False).get("question")
            # Repeated read calls are intentional audit evidence, not invented chat.
            call("nextQuestion", save=False)
            if question:
                call("answer", key=question["key"], value="", **{"as": "skip"}, save=True,
                     summary="测试样例历史：重复澄清暂缓，保留待确认（用于界面验收）")
        call("nextQuestion", save=False)

    def ai_parse(self, text: str) -> dict:
        before = self.contract()
        if self.ai_mode != "fake":
            result = {"ok": False, "error": "规则模式未启用 fake AI"}
        elif not str(text).strip():
            result = {"ok": False, "error": "输入为空"}
        else:
            result = {"ok": True, "ai": {
                "system_type": "照相物镜", "f_number": 2.8, "track_max_mm": 90.0,
                "sensor": "全画幅（36 × 24 mm）", "sensor_width_mm": 36.0,
                "sensor_height_mm": 24.0,
                "hard_constraints": ["总长小于 90 mm"],
                "assumptions": ["离线固定样例：全画幅按 36 × 24 mm 解释，待用户复核"],
                "pending": ["广角焦距与视场尚未给出，需要用户澄清"],
                "_raw_text": str(text), "_model": FAKE_MODEL, "_provider": FAKE_PROVIDER,
                "_fixture": True,
            }}
        self._record("aiParse", {"text": str(text), "provider": FAKE_PROVIDER},
                     before, result, "ui")
        return result

    def context_and_payload(self) -> tuple[dict, dict]:
        contract = self.contract()
        availability = {key: False for key in (
            "prescription", "osd", "mtf", "spot", "wavefront", "field_curvature",
            "distortion", "ray_fan", "layout3d", "encircled_energy", "metrics", "ri")}
        project = {
            "id": PROJECT_ID, "name": FIXTURE_TITLE, "kind": "离线界面验收样例",
            "status": "empty", "path": str(self.project_dir), "ready": False,
            "version_label": "", "version_id": "", "meta": "TEST FIXTURE · OFFLINE",
            "workspace_name": "离线验收临时工作区", "workspace_path": str(self.workspace_dir),
        }
        context = {
            "app": {"name": "Offline UI Acceptance Preview", "version": "test-fixture"},
            "theme": "light", "start_page": "assistant",
            "workspace": {"name": "离线验收临时工作区", "path": str(self.workspace_dir)},
            "project": project, "recent_projects": [project], "availability": availability,
            "copilot": {"available": True, "offline": True},
            "ai": {"state": "configured" if self.ai_mode == "fake" else "unconfigured",
                   "provider": FAKE_PROVIDER if self.ai_mode == "fake" else "none",
                   "model": FAKE_MODEL if self.ai_mode == "fake" else "", "endpoint": "",
                   "fixture": True, "note": "固定样例；不联网、不运行模型或 Zemax"},
        }
        payload = {
            "schema": "oda.project-data/1", "project": project,
            "availability": availability, "data": None, "versions": [],
            "requirement": contract, "contract_state": CS.contract_health(contract),
            "knowledge_cases": [], "knowledge_library": [], "candidates_v2": [],
            "best_candidate": None, "legacy_candidate_audit": {},
            "supervisor_state": {"runs": [], "candidates": []},
            "evaluations": [], "analysis_bundles": [],
        }
        return context, payload

    def snapshot(self) -> dict:
        context, payload = self.context_and_payload()
        return {
            "schema": OWNER_SCHEMA, "title": FIXTURE_TITLE, "fixture_text": FIXTURE_TEXT,
            "ai_mode": self.ai_mode, "fake_provider": FAKE_PROVIDER,
            "ui_root": str(self.ui_root), "data_dir": str(self.data_dir),
            "workspace_dir": str(self.workspace_dir), "project_dir": str(self.project_dir),
            "contract": payload["requirement"], "audit": copy.deepcopy(self.audit),
            "context": context,
        }

    def html(self) -> bytes:
        context, payload = self.context_and_payload()
        injection = ('<script id="oda-offline-preview">\nwindow.ODA_PAYLOAD = '
                     + _script_json(payload) + ';\nwindow.ODA_CONTEXT = '
                     + _script_json(context) + ';\n' + BRIDGE_SCRIPT + '\n</script>')
        html = (self.ui_root / "index.html").read_text(encoding="utf-8")
        html = re.sub(r'<script\b[^>]*\bsrc=[\"\']qrc:[^\"\']*[\"\'][^>]*>\s*</script>',
                      "", html, flags=re.IGNORECASE)
        html = re.sub(r"<title>.*?</title>", "<title>" + FIXTURE_TITLE + "</title>",
                      html, count=1, flags=re.IGNORECASE | re.DOTALL)
        html = re.sub(r"<head\b[^>]*>", lambda match: match.group() + injection,
                      html, count=1, flags=re.IGNORECASE)
        return html.encode("utf-8")


class PreviewHTTPServer(HTTPServer):
    def __init__(self, state: PreviewState, port: int = 0):
        self.preview = state
        super().__init__(("127.0.0.1", port), PreviewHandler)
        self.origin = f"http://127.0.0.1:{self.server_port}"


class PreviewHandler(BaseHTTPRequestHandler):
    server: PreviewHTTPServer

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, fmt: str, *args: object) -> None:
        pass

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; "
                         "script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                         "connect-src 'self'; img-src 'self' data: blob:; font-src 'self' data:; "
                         "object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _reply(self, status: int, value: dict) -> None:
        self._send(status, _json(value).encode("utf-8"), "application/json; charset=utf-8")

    def _same_origin(self) -> bool:
        if self.headers.get("Host") != urlsplit(self.server.origin).netloc:
            self._reply(403, {"ok": False, "error": "Loopback Host required"})
            return False
        origin = self.headers.get("Origin")
        if ((origin is not None and origin != self.server.origin)
                or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            self._reply(403, {"ok": False, "error": "Same-origin requests only"})
            return False
        return True

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        if not self._same_origin():
            return
        path = unquote(urlsplit(self.path).path)
        if path == "/__state":
            self._reply(200, self.server.preview.snapshot())
            return
        if path.startswith("/api/"):
            self._reply(405, {"ok": False, "error": "POST required"})
            return
        if path in ("/", "/index.html"):
            self._send(200, self.server.preview.html(), "text/html; charset=utf-8")
            return
        if "\\" in path or ":" in path or "\x00" in path:
            self._reply(403, {"ok": False, "error": "Invalid asset path"})
            return
        root = self.server.preview.ui_root
        target = (root / path.lstrip("/")).resolve()
        if not target.is_relative_to(root):
            self._reply(403, {"ok": False, "error": "Asset path escapes ui-root"})
            return
        if not target.is_file():
            self._reply(404, {"ok": False, "error": "Asset not found"})
            return
        types = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
                 ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg",
                 ".jpeg": "image/jpeg", ".woff": "font/woff", ".woff2": "font/woff2",
                 ".json": "application/json; charset=utf-8", ".ico": "image/x-icon"}
        self._send(200, target.read_bytes(), types.get(target.suffix.lower(), "application/octet-stream"))

    def do_POST(self) -> None:
        # Drain a bounded request body before any early rejection. Closing a
        # socket with unread POST bytes can discard the response on Windows.
        try:
            length = int(self.headers.get("Content-Length", "-1"))
            if not 0 <= length <= MAX_BODY:
                self._reply(413, {"ok": False, "error": "Invalid or oversized request body"})
                return
            body = self.rfile.read(length)
        except ValueError:
            self._reply(400, {"ok": False, "error": "Invalid Content-Length"})
            return
        except OSError:
            self.close_connection = True
            return
        if len(body) != length:
            self._reply(400, {"ok": False, "error": "Incomplete request body"})
            return
        if not self._same_origin():
            return
        path = urlsplit(self.path).path
        if path == "/__state":
            self._reply(405, {"ok": False, "error": "State endpoint is read-only"})
            return
        if path not in ("/api/contract", "/api/ai-parse"):
            self._reply(404, {"ok": False, "error": "Unknown endpoint"})
            return
        if self.headers.get_content_type() != "application/json":
            self._reply(415, {"ok": False, "error": "application/json required"})
            return
        try:
            request = json.loads(body.decode("utf-8"))
            if not isinstance(request, dict):
                raise ValueError("JSON object required")
            if path == "/api/contract":
                method, payload = request.get("method"), request.get("payload", {})
                if not isinstance(method, str) or not isinstance(payload, dict):
                    raise ValueError("Expected string method and object payload")
                result = self.server.preview.call_contract(method, payload)
            else:
                if not isinstance(request.get("text"), str):
                    raise ValueError("Expected string text")
                result = self.server.preview.ai_parse(request["text"])
            self._reply(200, result)
        except (ValueError, UnicodeError) as exc:
            self._reply(400, {"ok": False, "error": str(exc)})
        except OSError as exc:
            self._reply(500, {"ok": False, "error": f"Preview storage failed: {exc}"})


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ui-root", type=Path, default=REPO_ROOT / "resources" / "ui")
    parser.add_argument("--data-dir", type=Path, help="Empty or harness-owned directory; default: new temp dir")
    parser.add_argument("--port", type=int, default=0, help="Loopback port; 0 chooses a free port")
    parser.add_argument("--ai-mode", choices=("fake", "rules"), default="fake")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("port must be between 0 and 65535")
    try:
        state = PreviewState(args.ui_root, args.data_dir, args.ai_mode)
        server = PreviewHTTPServer(state, args.port)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    print(json.dumps({
        "url": server.origin + "/#/assistant", "home_url": server.origin + "/#/home",
        "state_url": server.origin + "/__state", "ui_root": str(state.ui_root),
        "data_dir": str(state.data_dir), "ai_mode": state.ai_mode,
        "provider": FAKE_PROVIDER if state.ai_mode == "fake" else "local rules (no model)",
    }, ensure_ascii=True), flush=True)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
