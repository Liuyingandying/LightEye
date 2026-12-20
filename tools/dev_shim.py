"""Dev shim: serve the real workbench UI in a plain browser against the real
Python contract service.

Purpose (Phase 1 acceptance): exercise the 8 interaction paths of Case A/B in
a browser while the *same* `contract_service.dispatch` code runs that the
QWebChannel bridge calls.  This is NOT a product feature — the shipped app
always uses the QWebChannel bridge; the shim exists so the full stack can be
tested end-to-end without launching WebEngine.

Run:
    python tools/dev_shim.py [--port 8731] [--ws <workspace dir>]

Endpoints:
    GET  /                -> index.html with the shim bridge injected
    GET  /assets/<name>   -> UI assets
    POST /api/contract    -> {"method", "payload"} -> contract_service.dispatch
    POST /api/project     -> {"action": "new"|"open", "name"/"id"}
    GET  /api/state       -> {"project", "requirement"} (payload-like)
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import analysis_bundle as AB  # noqa: E402
from app import contract_service  # noqa: E402
from app import design_contract as DC  # noqa: E402

WS_DIR = ROOT / "_work" / "dev_shim_ws"
UI_DIR = ROOT / "resources" / "ui"


class ShimState:
    def __init__(self, ws_dir: Path):
        self.ws_dir = ws_dir
        self.ws_dir.mkdir(parents=True, exist_ok=True)
        self.projects = {}
        self.current = ""
        self._scan()

    def _scan(self):
        self.projects = {}
        for child in sorted(self.ws_dir.iterdir()):
            if (child / "project.json").exists():
                try:
                    meta = json.loads((child / "project.json").read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    meta = {}
                self.projects[child.name] = {
                    "id": child.name, "name": meta.get("name", child.name),
                    "path": str(child), "kind": meta.get("kind", ""),
                }
        if self.projects and self.current not in self.projects:
            self.current = next(iter(self.projects))

    def new_project(self, name: str) -> dict:
        pid = "shim_" + datetime.now().strftime("%Y%m%d_%H%M%S")
        pdir = self.ws_dir / pid
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "project.json").write_text(json.dumps(
            {"name": name or pid, "created_at": datetime.now().isoformat(timespec="seconds")},
            ensure_ascii=False, indent=2), encoding="utf-8")
        self._scan()
        self.current = pid
        return self.projects[pid]

    def open_project(self, pid: str) -> dict | None:
        self._scan()
        if pid in self.projects:
            self.current = pid
            return self.projects[pid]
        return None

    def current_project(self) -> dict | None:
        self._scan()
        return self.projects.get(self.current)

    def contract_call(self, method: str, payload: dict) -> dict:
        """Mirror MainWindow.contract_service_call: dispatch + persist."""
        result = contract_service.dispatch(method, payload)
        mutating = method in ("parse", "applyAi", "answer", "setMode", "setCells")
        if result.get("ok") and method == "prompt" and payload.get("save"):
            proj = self.current_project()
            record = (result.get("prompt") or {}).get("record") or {}
            if proj and record:
                pdir = Path(proj["path"]) / "prompt_compilations"
                pdir.mkdir(parents=True, exist_ok=True)
                sha8 = str(record.get("prompt_sha256") or "")[:8]
                fname = (f"prompt_{record.get('stage', 'stage')}_{record.get('contract_rev', 0)}"
                         f"rev_{sha8}.json")
                (pdir / fname).write_text(json.dumps(record, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
                result["prompt"]["record"]["persisted_path"] = str(pdir / fname)
        if result.get("ok") and mutating and payload.get("save"):
            proj = self.current_project()
            if not proj:
                return {"ok": False, "error": "没有当前项目（先新建项目）"}
            try:
                saved = DC.save_contract(
                    Path(proj["path"]), result.get("contract") or payload.get("contract") or {},
                    str(payload.get("action") or method), str(payload.get("summary") or ""))
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": f"写入 requirement.json 失败: {exc}"}
            result["contract"] = saved
            result["rev"] = saved.get("version", 0)
        return result


STATE = ShimState(WS_DIR)

SHIM_JS = """
(() => {
  const post = (url, body) => fetch(url, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {})
  }).then((r) => r.json());
  window.odaDesktop = {
    contractCall(method, payloadJson, cb) {
      post('/api/contract', { method, payload: JSON.parse(payloadJson || '{}') })
        .then((d) => cb && cb(JSON.stringify(d)))
        .catch((e) => cb && cb(JSON.stringify({ ok: false, error: String(e) })));
    },
    startZemaxAnalysis() { alert('dev shim 不支持 Zemax 采集'); },
    cancelZemaxAnalysis() { return false; },
    getAcquisitionState() { return '{}'; },
    aiParse(text) {
      setTimeout(() => {
        if (window.__odaAiParseDispatch) window.__odaAiParseDispatch(false, 'AI 未配置（dev shim）');
      }, 60);
    },
    newProject() {
      const name = window.prompt('项目名称（shim）：', 'Shim 项目 ' + new Date().toLocaleTimeString());
      if (!name) return;
      post('/api/project', { action: 'new', name }).then(() => window.location.reload());
    },
    openProject(id) { post('/api/project', { action: 'open', id }).then(() => window.location.reload()); },
    importZmx() { alert('dev shim 不支持 ZMX 导入'); },
    openWorkspace() { alert('dev shim 工作区: ' + location.origin); },
    openSettings() { alert('dev shim 无设置页'); },
    openLogs() { alert('dev shim 无日志页'); },
    openAbout() { alert('LightEye — dev shim'); },
    openDiagnostics() { alert('dev shim 无诊断页'); },
    openTasks() { alert('dev shim 无任务页'); },
    runIngest() { alert('dev shim 不支持 Zemax 采集'); },
    notify() {}, navigate() {}, setDirty() {},
    saveRequirement() {}, saveIterationRecord() {}
  };
  window.__odaShim = true;
})();
"""


def load_state_payload() -> dict:
    proj = STATE.current_project()
    contract = DC.load_contract(proj["path"]) if proj else None
    if contract:
        contract["structured"] = DC.v2_to_structured(contract)
    project_payload = None
    if proj:
        project_payload = {
            "id": proj["id"], "name": proj["name"], "kind": proj.get("kind", ""),
            "meta": "", "status": "ready", "ready": False,
        }
    bundles = AB.load_bundles(proj["path"]) if proj else []
    return {
        "project": project_payload,
        "requirement": contract,
        "analysis_bundles": bundles,
        "availability": {},
        "versions": [],
        "data": None,
        "knowledge_cases": [],
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # quieter
        pass

    def _send(self, code, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            html = (UI_DIR / "index.html").read_text(encoding="utf-8")
            boot = ("<script>window.ODA_CONTEXT = %s;\nwindow.ODA_PAYLOAD = %s;</script>\n"
                    % (json.dumps({"app": {"name": "LightEye (dev shim)", "version": "1.3.0-dev"},
                                   "theme": "light", "workspace": {"name": "dev-shim"},
                                   "ai": {"state": "unconfigured", "provider": "none", "model": ""}},
                                  ensure_ascii=False),
                       json.dumps(load_state_payload(), ensure_ascii=False)))
            html = html.replace('<script src="assets/app.js"',
                                boot + '<script src="/shim.js"></script>\n<script src="assets/app.js"')
            self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
            return
        if self.path == "/shim.js":
            self._send(200, SHIM_JS.encode("utf-8"), "text/javascript; charset=utf-8")
            return
        if self.path == "/api/state":
            self._json(load_state_payload())
            return
        if self.path.startswith("/assets/"):
            name = Path(self.path).name
            f = UI_DIR / "assets" / name
            if f.exists():
                ctype = {"app.js": "text/javascript", "desktop.js": "text/javascript",
                         "data.js": "text/javascript"}.get(name, "text/css" if f.suffix == ".css" else "application/octet-stream")
                self._send(200, f.read_bytes(), f"{ctype}; charset=utf-8" if "text" in ctype else ctype)
            else:
                self._send(404, b"not found", "text/plain")
            return
        self._send(404, b"not found", "text/plain")

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except (ValueError, OSError):
            self._json({"ok": False, "error": "bad json"}, 400)
            return
        if self.path == "/api/contract":
            method = str(body.get("method") or "")
            payload = body.get("payload") or {}
            try:
                self._json(STATE.contract_call(method, payload))
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)
            return
        if self.path == "/api/project":
            action = body.get("action")
            if action == "new":
                self._json({"ok": True, "project": STATE.new_project(str(body.get("name") or ""))})
            elif action == "open":
                p = STATE.open_project(str(body.get("id") or ""))
                self._json({"ok": bool(p), "project": p})
            else:
                self._json({"ok": False, "error": "unknown action"}, 400)
            return
        self._json({"ok": False, "error": "not found"}, 404)


def main():
    global STATE, WS_DIR
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8731)
    ap.add_argument("--ws", default=str(WS_DIR))
    args = ap.parse_args()
    WS_DIR = Path(args.ws)
    STATE = ShimState(WS_DIR)
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"dev shim: http://127.0.0.1:{args.port}  workspace={WS_DIR}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
