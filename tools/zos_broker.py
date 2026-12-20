# -*- coding: utf-8 -*-
"""ODA persistent Zemax/ZOS-API ingest broker.

Keeps ONE standalone OpticStudio/ZOS-API session alive for the ODA session and
serves multiple ingest requests over 127.0.0.1 (token protected).  This avoids
spawning a fresh OpticStudio process and triggering repeated Ansys licensing
checks for every analysis/evaluation.  The broker is started lazily only when
a real Zemax operation is requested; it does not check out a licence at ODA
startup.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COPILOT = ROOT / "resources" / "copilot"
if str(COPILOT) not in sys.path:
    sys.path.insert(0, str(COPILOT))

_lock = threading.Lock()
_state = {"started_at": time.time(), "requests": 0, "last_error": ""}


def _pipeline():
    from core import pipeline
    return pipeline


def _zos():
    from core import zos_session
    return zos_session


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _json(self, code: int, obj: dict):
        body = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorised(self) -> bool:
        token = self.headers.get("X-ODA-Token", "")
        return secrets.compare_digest(token, self.server.oda_token)

    def do_GET(self):
        if self.path.rstrip("/") not in ("/health", ""):
            self._json(404, {"ok": False, "error": "not found"})
            return
        try:
            z = _zos()
            connected = bool(z.is_connected())
            license_status = ""
            try:
                if connected:
                    license_status = str(z.get_app().LicenseStatus)
            except Exception:
                pass
        except Exception:
            connected = False
            license_status = ""
        self._json(200, {
            "ok": True, "engine": "zemax", "pid": os.getpid(),
            "connected": connected, "license_status": license_status,
            "requests": _state["requests"], "started_at": _state["started_at"],
            "last_error": _state["last_error"],
        })

    def do_POST(self):
        path = self.path.rstrip("/")
        if path == "/shutdown":
            if not self._authorised():
                self._json(403, {"ok": False, "error": "forbidden"})
                return
            self._json(200, {"ok": True, "stopping": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        if path not in ("/ingest", "/backfill"):
            self._json(404, {"ok": False, "error": "not found"})
            return
        if not self._authorised():
            self._json(403, {"ok": False, "error": "forbidden"})
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
        except Exception as exc:  # noqa: BLE001
            self._json(400, {"ok": False, "error": f"bad json: {exc}"})
            return
        need = "version_dir" if path == "/backfill" else "zmx_path"
        if not isinstance(req, dict) or not req.get(need):
            self._json(400, {"ok": False, "error": f"{need} required"})
            return
        if not _lock.acquire(timeout=300):
            self._json(503, {"ok": False, "error": "broker busy"})
            return
        try:
            _state["requests"] += 1
            pipeline = _pipeline()
            if path == "/backfill":
                r = pipeline.backfill_version(
                    str(req["version_dir"]),
                    mtf_max=req.get("mtf_max"),
                    mtf_sample=req.get("mtf_sample"),
                )
                result = dict(r)
            else:
                r = pipeline.ingest(
                    str(req["zmx_path"]),
                    project_id=req.get("project_id"),
                    version_label=req.get("version_label"),
                    mtf_max=req.get("mtf_max"),
                    mtf_sample=req.get("mtf_sample"),
                    with_3d=bool(req.get("with_3d", True)),
                    with_layout=bool(req.get("with_layout", True)),
                    projects_dir=req.get("projects_dir"),
                )
                result = {
                    "project_id": r.get("project_id"),
                    "version_id": r.get("version_id"),
                    "dir": r.get("dir"),
                    "metrics": r.get("metrics") or {},
                    "log": (r.get("log") or [])[-80:],
                }
            _state["last_error"] = ""
            self._json(200, {"ok": True, "result": result,
                             "engine": "zemax",
                             "license_status": (str(_zos().get_app().LicenseStatus)
                                                if _zos().is_connected() else "not_checked"),
                             "broker_pid": os.getpid()})
        except Exception as exc:  # noqa: BLE001
            _state["last_error"] = f"{type(exc).__name__}: {exc}"[:400]
            traceback.print_exc()
            self._json(500, {"ok": False, "error": _state["last_error"],
                             "engine": "zemax"})
        finally:
            _lock.release()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state-file", required=True)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=0)
    args = ap.parse_args()
    server = ThreadingHTTPServer((args.host, int(args.port)), Handler)
    token = secrets.token_urlsafe(32)
    server.oda_token = token
    port = int(server.server_address[1])
    state_path = Path(args.state_file)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": "oda.zos_broker/1",
        "host": args.host, "port": port, "token": token,
        "pid": os.getpid(), "started_at": time.time(),
        "engine": "zemax",
    }
    tmp = state_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, state_path)
    print(f"ODA ZOS broker listening on {args.host}:{port} pid={os.getpid()}", flush=True)
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        try:
            server.server_close()
        except Exception:
            pass
        try:
            _zos().close()
        except Exception:
            pass
        try:
            if state_path.exists():
                cur = json.loads(state_path.read_text(encoding="utf-8"))
                if cur.get("pid") == os.getpid():
                    state_path.unlink()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
