# -*- coding: utf-8 -*-
"""Offline fake Z Code app-server for ODA protocol/pause tests.

Speaks the same NDJSON ``app-server --stdio`` messages as real Z Code 0.18:
session/create|resume|subscribe|setMode|send|stop, and pushes session/event
notifications.  It never calls a model or OpticStudio.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

SID = "sess_fake_proto_001"
_lock = threading.Lock()
_active_stop = None
_active_thread = None
_methods_log = None


def _log_method(method, params):
    if not _methods_log:
        return
    try:
        with open(_methods_log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"label": _label(params), "method": method,
                                 "at": time.time()}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _label(params):
    if not isinstance(params, dict):
        return ""
    return str(params.get("content") or params.get("sessionId") or "")


def send(obj):
    with _lock:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def event(typ, payload, turn_id="turn_fake_1"):
    send({"method": "session/event", "params": {
        "sessionId": SID, "turnId": turn_id, "type": typ, "payload": payload}})


def _write_outputs(cwd: Path, response: str):
    out = cwd / "output"
    out.mkdir(parents=True, exist_ok=True)
    zmx = out / "final_design.zmx"
    zmx.write_text("FAKE_PROTOCOL_ZMX\n", encoding="utf-8")
    (out / "report.md").write_text("# Fake protocol report\n", encoding="utf-8")
    result = {
        "schema": "oda.harness_result/1", "status": "PASS",
        "summary": "offline fake protocol result",
        "candidate_zmx": "output/final_design.zmx",
        "candidate_sha256": "",
    }
    (out / "harness_result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return response


def _run_turn(cwd: Path, content: str, resume: bool, stop_event: threading.Event):
    turn_id = "turn_fake_1"
    event("turn.started", {"turnNumber": 0, "input": content}, turn_id)
    if "MODEL_SLOW_TEST" in content:
        for i in range(100):
            if stop_event.is_set():
                break
            event("model.streaming", {"kind": "text_delta",
                                      "delta": f"chunk-{i} "}, turn_id)
            time.sleep(0.08)
        if stop_event.is_set():
            event("turn.completed", {
                "resultType": "cancelled", "response": "",
                "usage": {"modelRequestCount": 1, "inputTokens": 1,
                          "outputTokens": 1, "totalTokens": 2},
                "duration": 100}, turn_id)
            return
        out = _write_outputs(cwd, "FAKE_MODEL_DONE")
        event("turn.completed", {
            "resultType": "success", "response": out,
            "usage": {"modelRequestCount": 1, "inputTokens": 1,
                      "outputTokens": 1, "totalTokens": 2},
            "duration": 100}, turn_id)
        return
    if "STUCK_STOP_TEST" in content:
        # Deliberately ignores stop_event (simulates a hung native abort).
        deadline = time.time() + 60
        while time.time() < deadline:
            time.sleep(0.2)
        return
    if "TOOL_SLOW_TEST" in content:
        tid = "tool-fake-1"
        event("tool.updated", {
            "kind": "scheduled", "toolCallId": tid, "toolName": "Bash",
            "input": {"command": "python -c time.sleep(60)"}}, turn_id)
        event("tool.updated", {"kind": "started", "toolCallId": tid,
                               "toolName": "Bash", "startedAt": time.time()},
              turn_id)
        child = None
        try:
            import subprocess
            child = subprocess.Popen([sys.executable, "-c",
                                      "import time; time.sleep(60)"],
                                     cwd=str(cwd),
                                     stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL,
                                     close_fds=True)
            event("tool.updated", {
                "kind": "progress", "toolCallId": tid, "toolName": "Bash",
                "pid": child.pid}, turn_id)
            marker = Path(cwd) / "work" / "child.pid"
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(str(child.pid), encoding="utf-8")
            deadline = time.time() + 60
            while time.time() < deadline:
                if stop_event.is_set():
                    try:
                        child.kill()
                    except Exception:
                        pass
                    break
                if child.poll() is not None:
                    break
                time.sleep(0.03)
        finally:
            if child is not None:
                try:
                    child.wait(timeout=2)
                except Exception:
                    pass
                try:
                    if child.poll() is None:
                        child.kill()
                except Exception:
                    pass
        event("tool.updated", {"kind": "batch", "toolCallIds": [tid],
                               "successCount": 0, "errorCount": 0}, turn_id)
        if stop_event.is_set():
            event("turn.completed", {
                "resultType": "cancelled", "response": "",
                "usage": {"modelRequestCount": 1, "inputTokens": 1,
                          "outputTokens": 1, "totalTokens": 2},
                "duration": 100}, turn_id)
            return
        out = _write_outputs(cwd, "FAKE_TOOL_DONE")
        event("turn.completed", {
            "resultType": "success", "response": out,
            "usage": {"modelRequestCount": 1, "inputTokens": 1,
                      "outputTokens": 1, "totalTokens": 2},
            "duration": 100}, turn_id)
        return
    # default quick success (also verifies same-session resume)
    time.sleep(0.05)
    out = _write_outputs(cwd, "FAKE_DONE " +
                         ("RESUMED" if resume else "INITIAL"))
    event("turn.completed", {
        "resultType": "success", "response": out,
        "usage": {"modelRequestCount": 1, "inputTokens": 1,
                  "outputTokens": 1, "totalTokens": 2},
        "duration": 50}, turn_id)


def _start_turn(cwd: Path, content: str, resume: bool):
    global _active_stop, _active_thread
    stop_event = threading.Event()
    _active_stop = stop_event

    def _worker():
        try:
            _run_turn(cwd, content, resume, stop_event)
        except Exception as exc:  # noqa: BLE001
            event("turn.failed", {"error": {"message": str(exc)}})

    _active_thread = threading.Thread(target=_worker, daemon=True)
    _active_thread.start()


def _dbg(cwd: Path, text: str):
    try:
        p = Path(cwd) / "logs" / "fake_debug.log"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(f"{time.time()} {text}\n")
    except OSError:
        pass


def main():
    global _methods_log
    argv = sys.argv[1:]
    cwd = Path.cwd()
    for i, a in enumerate(argv):
        if a == "--cwd" and i + 1 < len(argv):
            cwd = Path(argv[i + 1])
    _dbg(cwd, f"start argv={argv}")
    _methods_log = os.environ.get("FAKE_PROTO_METHODS_LOG", "")
    if not _methods_log:
        _methods_log = str(cwd / "logs" / "fake_methods.jsonl")
    resume_seen = False
    send_count = 0
    last_content = ""
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        method = msg.get("method")
        rid = msg.get("id")
        params = msg.get("params") or {}
        _dbg(cwd, f"got {method} id={rid}")
        _log_method(method, params)
        if method == "session/create":
            send({"id": rid, "result": {
                "session": {"sessionId": SID, "mode": "yolo"},
                "snapshot": {"session": {"sessionId": SID}}}})
        elif method == "session/resume":
            if params.get("sessionId") == SID:
                resume_seen = True
                send({"id": rid, "result": {
                    "session": {"sessionId": SID, "mode": "yolo"},
                    "snapshot": {"session": {"sessionId": SID}}}})
            else:
                send({"id": rid, "error": {"code": -32004,
                                           "message": "Session not found"}})
        elif method == "session/subscribe":
            send({"id": rid, "result": {"sessionId": SID, "eventSeq": 0,
                                        "events": []}})
        elif method == "session/setMode":
            send({"id": rid, "result": {"sessionId": SID, "mode": "yolo"}})
        elif method == "session/send":
            last_content = str(params.get("content") or "")
            send({"id": rid, "result": {"sessionId": SID, "accepted": True,
                                        "stateRevision": 1}})
            _start_turn(cwd, last_content, resume_seen or send_count > 0)
            send_count += 1
        elif method == "session/stop":
            if "STUCK_STOP_TEST" in last_content:
                # Simulate a hung tool that ignores the native stop; ODA's
                # 2.6s watchdog must terminate the task process tree.
                send({"id": rid, "result": {}})
            else:
                if _active_stop is not None:
                    _active_stop.set()
                send({"id": rid, "result": {}})
        elif method == "session/close":
            send({"id": rid, "result": {"closed": True}})
        elif rid is not None:
            send({"id": rid, "error": {"code": -32601,
                                       "message": "unsupported in fake"}})
    _dbg(cwd, "stdin EOF / main exit")


if __name__ == "__main__":
    main()
