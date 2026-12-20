# -*- coding: utf-8 -*-
"""Native Z Code app-server protocol client (NDJSON over stdio).

Z Code CLI 0.18.x exposes a resident ``zcode app-server --stdio`` protocol
used by the official desktop app.  ODA uses it directly so a design task is a
real persisted Z Code session rather than a one-shot ``-p`` process:

* ``session/create`` / ``session/resume`` open the persisted session;
* ``session/send`` starts a turn in the background and returns immediately;
* ``session/subscribe`` streams real turn/tool/model events;
* ``session/stop`` aborts the active model request / running tool natively
  (handled by the CLI outside its normal request queue);
* ``session/close`` releases the session when the task is finished.

Only local stdio is used.  Provider keys stay in the isolated profile config
and are never written to logs or sent through the protocol.
"""
from __future__ import annotations

import json
import time

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal


class ZCodeAppServer(QObject):
    """Thin, testable NDJSON client around one ``app-server --stdio`` process."""

    started = Signal()
    eventReceived = Signal(dict)          # session/event params
    lifecycleChanged = Signal(dict)       # session/lifecycle/changed params
    stderrLine = Signal(str)
    exited = Signal(int)
    protocolError = Signal(str)

    def __init__(self, spec, workspace, env_vars, log_path=None, parent=None):
        super().__init__(parent)
        self.spec = spec
        self.workspace = str(workspace)
        self.env_vars = dict(env_vars or {})
        self.log_path = str(log_path) if log_path else ""
        self._proc: QProcess | None = None
        self._buffer = b""
        self._next_id = 1
        self._pending: dict[str, dict] = {}
        self._closing = False

    # ------------------------------------------------------------------ #
    # lifecycle
    # ------------------------------------------------------------------ #
    def start(self) -> bool:
        if self._proc is not None:
            return True
        proc = QProcess(self)
        proc.setProgram(str(self.spec.exe))
        args = [*getattr(self.spec, "base_args", []), "app-server", "--stdio"]
        # Prefer the workspace as cwd; --cwd also makes the workspace explicit
        # for older builds that infer it from argv.
        if "--cwd" not in args:
            args += ["--cwd", self.workspace]
        proc.setArguments(args)
        proc.setWorkingDirectory(self.workspace)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        qenv = QProcessEnvironment()
        for k, v in self.env_vars.items():
            qenv.insert(str(k), str(v))
        proc.setProcessEnvironment(qenv)
        proc.started.connect(self._on_started)
        proc.readyReadStandardOutput.connect(self._on_stdout)
        proc.readyReadStandardError.connect(self._on_stderr)
        proc.finished.connect(self._on_finished)
        proc.errorOccurred.connect(self._on_error)
        self._proc = proc
        proc.start()
        return True

    def _on_started(self):
        try:
            self.started.emit()
        except Exception:
            pass

    def _on_error(self, err):
        if not self._closing:
            try:
                self.protocolError.emit(f"app-server error: {err}")
            except Exception:
                pass

    def _on_finished(self, code, _status):
        code = int(code or 0)
        if not self._closing:
            self._fail_pending(f"app-server exited ({code})")
            try:
                self.exited.emit(code)
            except Exception:
                pass

    def shutdown(self, tree_killer=None) -> None:
        """Stop the app-server process tree.  Safe to call more than once."""
        self._closing = True
        self._fail_pending("app-server closed")
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        pid = 0
        try:
            pid = int(proc.processId() or 0)
        except Exception:
            pid = 0
        if pid and tree_killer is not None:
            try:
                tree_killer(pid)
            except Exception:
                pass
        try:
            proc.kill()
            proc.waitForFinished(2000)
        except Exception:
            pass
        try:
            proc.deleteLater()
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    # protocol I/O
    # ------------------------------------------------------------------ #
    @property
    def pid(self) -> int:
        try:
            return int(self._proc.processId() or 0) if self._proc else 0
        except Exception:
            return 0

    @property
    def is_running(self) -> bool:
        return bool(self._proc and self._proc.state() != QProcess.ProcessState.NotRunning)

    def send(self, message: dict) -> bool:
        proc = self._proc
        if proc is None or proc.state() == QProcess.ProcessState.NotRunning:
            return False
        try:
            data = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
            proc.write(data)
            return True
        except Exception:
            return False

    def request(self, method: str, params: dict | None, callback=None,
                timeout_ms: int = 30000) -> str:
        rid = self._next_id
        self._next_id += 1
        key = str(rid)
        timer = QTimer(self)
        timer.setSingleShot(True)

        def _timeout():
            ent = self._pending.pop(key, None)
            if ent and ent.get("cb"):
                try:
                    ent["cb"](None, "timeout")
                except Exception:
                    pass

        timer.timeout.connect(_timeout)
        timer.start(max(1, int(timeout_ms)))
        self._pending[key] = {"cb": callback, "method": method, "timer": timer}
        ok = self.send({"id": rid, "method": method, "params": params or {}})
        if not ok:
            ent = self._pending.pop(key, None)
            try:
                timer.stop()
            except Exception:
                pass
            if callback:
                try:
                    callback(None, "app-server not running")
                except Exception:
                    pass
            return key
        return key

    def _fail_pending(self, reason: str) -> None:
        pending = list(self._pending.items())
        self._pending.clear()
        for _, ent in pending:
            try:
                ent["timer"].stop()
            except Exception:
                pass
            cb = ent.get("cb")
            if cb:
                try:
                    cb(None, reason)
                except Exception:
                    pass

    def _on_stdout(self):
        proc = self._proc
        if proc is None:
            return
        try:
            chunk = bytes(proc.readAllStandardOutput())
        except Exception:
            return
        if not chunk:
            return
        self._buffer += chunk
        while b"\n" in self._buffer:
            raw, self._buffer = self._buffer.split(b"\n", 1)
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            self._write_log(line)
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            self._dispatch(msg)

    def _write_log(self, line: str) -> None:
        if not self.log_path:
            return
        try:
            with open(self.log_path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(line + "\n")
        except OSError:
            pass

    def _dispatch(self, msg: dict) -> None:
        has_method = "method" in msg
        if "id" in msg and not has_method and ("result" in msg or "error" in msg):
            key = str(msg.get("id"))
            ent = self._pending.pop(key, None)
            if not ent:
                return
            try:
                ent["timer"].stop()
            except Exception:
                pass
            err = ""
            result = msg.get("result")
            if "error" in msg:
                e = msg.get("error") or {}
                err = str(e.get("message") or e.get("code") or "protocol error")
            cb = ent.get("cb")
            if cb:
                try:
                    cb(result, err)
                except Exception:
                    pass
            return
        if "id" in msg and has_method:
            self._handle_server_request(msg)
            return
        if has_method:
            method = str(msg.get("method") or "")
            params = msg.get("params")
            if not isinstance(params, dict):
                params = {}
            if method == "session/event":
                try:
                    self.eventReceived.emit(params)
                except Exception:
                    pass
            elif method == "v4/telemetry/model-request-metrics":
                self.eventReceived.emit({"type": "oda.request.usage", "payload": params})
            elif method == "session/lifecycle/changed":
                try:
                    self.lifecycleChanged.emit(params)
                except Exception:
                    pass

    def _handle_server_request(self, msg: dict) -> None:
        rid = msg.get("id")
        method = str(msg.get("method") or "")
        if method == "session/requestRuntimePreferences":
            # Keep subagents foreground so a pause cannot leave background
            # work running; disable memory extraction and extra search layers
            # that are unnecessary for a design workspace.
            result = {
                "nativeSearchEnhancementsEnabled": True,
                "toolSearchMode": "off",
                "totalTokensReminderEnabled": False,
                "agentAlwaysBackgroundEnabled": False,
                "memoryEnabled": False,
                "askUserQuestionAutoResolutionEnabled": False,
                "appControlEnabled": True,
                "modelContextBudgetStrategy": "preflight-v1",
            }
            self.send({"id": rid, "result": result})
            return
        if method == "session/readReplyLanguage":
            self.send({"id": rid, "result": {"language": "zh-CN"}})
            return
        # ODA does not use Z Code online plugin auth or interactive prompts.
        # Reject unsupported server requests explicitly so the CLI can take
        # its documented compatibility fallback instead of hanging.
        self.send({"id": rid, "error": {
            "code": -32601,
            "message": f"not supported by ODA app-server client: {method}",
        }})

    def _on_stderr(self):
        proc = self._proc
        if proc is None:
            return
        try:
            data = bytes(proc.readAllStandardError()).decode("utf-8", "replace")
        except Exception:
            return
        for line in data.splitlines():
            s = line.strip()
            if s:
                try:
                    self.stderrLine.emit(s[:1000])
                except Exception:
                    pass
