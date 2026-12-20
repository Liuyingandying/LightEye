# -*- coding: utf-8 -*-
"""Normalize Z Code native app-server events into an execution timeline.

The raw NDJSON protocol log written by ``ZCodeAppServer`` (one file per turn)
is the source of truth.  This module incrementally parses those logs into a
chronological list of real entries: user instruction, streamed assistant
messages, tool calls with inputs/outputs/errors, and turn completion.  Parsing
is incremental (byte offset per file) so the UI can poll a running task without
re-reading the whole multi-megabyte log; when a panel is reopened after an app
restart, the persisted protocol logs restore the complete record.
"""
from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path
from typing import Any

MAX_TEXT = 400_000


def _clip(s: str, n: int = MAX_TEXT) -> str:
    s = str(s or "")
    return s if len(s) <= n else s[:n] + f"\n… [已截断，原始长度 {len(s)} 字符]"



# Native result text can include configuration snippets or headers. Sanitize
# at the bridge boundary, without changing the on-disk history or the parser's
# buffers (an individual credential can span multiple input deltas).
_SECRET = r"(?:api[_-]?key|(?:access|refresh|auth)[_-]?token|authorization|password|client[_-]?secret|token)"
_SECRET_KEY = re.compile(r"(?:.*[_-])?" + _SECRET + "$", re.I)
_SECRET_TEXT = re.compile(
    r"""(?i)((?<![a-z0-9])(?:--)?""" + _SECRET +
    r"""["']?\s*(?:[:=]\s*|\s+)["']?(?:(?:Bearer|Basic)\s+)?|Bearer\s+)"""
    r"""[^\s"'&,;}\]]+|(?<!\w)sk-[a-zA-Z0-9_-]{16,}"""
)


def _visible(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: "••••" if _SECRET_KEY.fullmatch(k) else _visible(v)
                for k, v in value.items()}
    if isinstance(value, list):
        return [_visible(item) for item in value]
    if isinstance(value, str):
        return _SECRET_TEXT.sub(lambda m: (m[1] or "") + "••••", value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _number(value, default=0):
    try:
        return int(value)
    except (ValueError, TypeError, OverflowError):
        return default


def _stringify_result(res: Any) -> tuple[str, bool | None]:
    """Return (human-readable content, success flag) for a tool result."""
    if res is None:
        return "", None
    if isinstance(res, dict):
        ok = res.get("success")
        content = res.get("content")
        if content is None:
            content = res.get("output") or res.get("text") or res.get("message")
        if content is None:
            content = res
        if isinstance(content, (dict, list)):
            content = json.dumps(content, ensure_ascii=False, indent=1)
        return _clip(str(content)), (bool(ok) if ok is not None else None)
    if isinstance(res, list):
        return _clip(json.dumps(res, ensure_ascii=False, indent=1)), None
    return _clip(str(res)), None


def _parse_input(raw: str):
    raw = str(raw or "")
    if not raw:
        return ""
    try:
        return json.loads(raw)
    except Exception:
        return raw


class ExecutionParser:
    """Incrementally parse one ``protocol_turn_<n>.jsonl`` file."""

    def __init__(self, path: str | Path, turn: int = 1):
        self.path = str(path)
        self.turn = int(turn)
        self.offset = 0
        self._partial = b""
        self.entries: list[dict] = []
        self._seq = 0
        self._by_id: dict[str, dict] = {}
        self._assistants: dict[str, dict] = {}
        self._tool_inputs: dict[str, str] = {}
        self._error_n = 0
        self._file_stamp = None
        self._last_assistant = None

    # ------------------------------------------------------------------ #
    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _add(self, entry: dict) -> dict:
        entry.setdefault("turn", self.turn)
        entry["_seq"] = self._next_seq()
        self.entries.append(entry)
        self._by_id[entry["id"]] = entry
        return entry

    def _ensure_tool(self, tool_id: str, name: str = "", ts: int | None = None) -> dict:
        tool_id = str(tool_id or f"tool-{self._seq + 1}")
        entry = self._by_id.get("tool:" + tool_id)
        if entry is None:
            entry = self._add({
                "id": "tool:" + tool_id, "kind": "tool", "turn": self.turn,
                "ts": int(ts or 0), "ts_end": None,
                "call_id": tool_id, "name": name or "tool",
                "input": "", "status": "scheduled",
                "started_at": None, "ended_at": None,
                "duration_ms": None, "progress": "",
                "result": "", "result_success": None,
                "error": None,
            })
        else:
            if name and (entry.get("name") in ("", "tool")):
                entry["name"] = name
            if ts and not entry.get("ts"):
                entry["ts"] = int(ts)
        return entry

    # ------------------------------------------------------------------ #
    def poll(self) -> bool:
        """Read newly appended complete lines. Returns True if parsed data."""
        try:
            stat = Path(self.path).stat()
            size = stat.st_size
        except OSError:
            return False

        # After a restart logs may have been replaced or truncated. Reset
        # both byte cursor and normalized rows, including unfinished deltas.
        stamp = (stat.st_ino, stat.st_mtime_ns)
        rotated = self._file_stamp is not None and (
            size < self.offset or self._file_stamp[0] != stamp[0] or
            (size == self.offset and self._file_stamp != stamp))
        if not rotated and size == self.offset:
            return False
        try:
            with open(self.path, "rb") as fh:
                if rotated:
                    self.__init__(self.path, self.turn)
                fh.seek(self.offset)
                data = fh.read(size - self.offset)
            self._file_stamp = stamp
            self.offset += len(data)
        except OSError:
            return False
        data = self._partial + data
        lines = data.split(b"\n")
        self._partial = lines.pop() if lines else b""
        changed = rotated
        for raw in lines:
            if not raw.strip():
                continue
            # Cheap filter: skip multi-megabyte telemetry/heartbeat lines before
            # JSON parsing.  Only native session/event lines carry the record.
            if b'"session/event"' not in raw:
                continue
            try:
                rec = json.loads(raw.decode("utf-8", errors="replace"))
            except Exception:
                continue
            if not isinstance(rec, dict) or rec.get("method") != "session/event":
                continue
            params = rec.get("params") or {}
            if isinstance(params, dict):
                self._handle(params)
                changed = True
        return changed

    def _handle(self, params: dict) -> None:
        typ = str(params.get("type") or "")
        payload = params.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        ts = _number(params.get("timestamp"))
        if typ == "turn.started":
            if f"user:{self.turn}" in self._by_id:
                return
            inp = _clip(payload.get("input"))
            entry = self._add({
                "id": f"user:{self.turn}", "kind": "user", "turn": self.turn,
                "ts": ts, "label": "用户指令",
                "text": inp, "prompt_full": inp,
            })
            # Real natural-language request is filled from task.json by caller;
            # keep the full harness prompt as detail only when it differs.
            return
        if typ == "model.streaming":
            kind = str(payload.get("kind") or "")
            if kind == "reasoning_delta":
                return
            if kind in ("tool_input_start", "tool_input_delta", "tool_input_end", "tool_call"):
                if self._last_assistant:
                    self._last_assistant["streaming"] = False
                tid = str(payload.get("toolCallId") or "")
                if not tid:
                    return
                name = str(payload.get("toolName") or "")
                entry = self._ensure_tool(tid, name, ts)
                if kind == "tool_call":
                    if payload.get("input") is not None:
                        entry["input"] = payload["input"]
                    self._tool_inputs.pop(tid, None)
                elif kind == "tool_input_start":
                    self._tool_inputs[tid] = ""
                    entry["input"] = ""
                elif kind == "tool_input_delta":
                    buf = self._tool_inputs.get(tid, "") + str(payload.get("delta") or "")
                    self._tool_inputs[tid] = buf
                    entry["input"] = _clip(buf, 200_000)
                else:
                    buf = self._tool_inputs.pop(tid, "")
                    if buf:
                        entry["input"] = _parse_input(buf)
                return
            if kind != "text_delta":
                return
            msg_id = str(payload.get("assistantMessageId") or "")
            if not msg_id:
                msg_id = (self._last_assistant["msg_id"] if self._last_assistant
                          and self._last_assistant["streaming"] else f"msg-{self._seq + 1}")
            delta = str(payload.get("delta") or "")
            entry = self._by_id.get("assistant:" + msg_id)
            if entry is None:
                entry = self._add({
                    "id": "assistant:" + msg_id, "kind": "assistant",
                    "ts": ts, "ts_last": ts, "msg_id": msg_id,
                    "label": "模型回复", "text": "", "streaming": True,
                })
                self._assistants[msg_id] = entry
            if self._last_assistant is not None and self._last_assistant is not entry:
                self._last_assistant["streaming"] = False
            self._last_assistant = entry
            entry["streaming"] = not payload.get("done")
            if delta:
                entry["text"] = _clip(str(entry.get("text") or "") + delta)
                entry["ts_last"] = ts or entry.get("ts_last")
            return
        if typ == "tool.updated":
            if self._last_assistant:
                self._last_assistant["streaming"] = False
            kind = str(payload.get("kind") or "")
            tid = str(payload.get("toolCallId") or "")
            name = str(payload.get("toolName") or "")
            if not tid:
                return
            entry = self._ensure_tool(tid, name, ts)
            if payload.get("input") is not None:
                entry["input"] = payload["input"]
            if kind == "scheduled":
                entry["status"] = "scheduled"
                if name:
                    entry["name"] = name
                if entry.get("ts") == 0:
                    entry["ts"] = ts
                return
            if kind == "started":
                entry["status"] = "running"
                entry["started_at"] = _number(payload.get("startedAt"), ts)
                if name:
                    entry["name"] = name
                return
            if kind == "progress":
                if entry.get("status") == "scheduled":
                    entry["status"] = "running"
                preview = payload.get("outputPreview")
                if isinstance(preview, dict):
                    txt = preview.get("text") or preview.get("stdoutTail") or ""
                else:
                    txt = preview if isinstance(preview, str) else ""
                txt = str(txt or payload.get("stdoutTail") or payload.get("stderrTail") or "")
                if txt:
                    entry["progress"] = _clip(txt, 4000)
                entry["elapsed_ms"] = payload.get("elapsedMs")
                return
            if kind in ("result", "error"):
                entry["ended_at"] = entry["ts_end"] = ts
                entry["duration_ms"] = _number(payload.get("duration", payload.get("durationMs")), None)
                if entry["duration_ms"] is None and entry["started_at"] and ts >= entry["started_at"]:
                    entry["duration_ms"] = ts - entry["started_at"]
                entry["progress"] = ""
            if kind == "result":
                res = payload.get("result")
                text, ok = _stringify_result(res)
                entry["result"] = text
                entry["result_success"] = ok
                entry["status"] = "error" if ok is False else "success"
                if isinstance(res, dict) and res.get("truncated"):
                    entry["result_truncated"] = True
                    entry["original_bytes"] = _number(res.get("originalBytes"))
                    entry["returned_bytes"] = _number(res.get("returnedBytes"))
                if isinstance(res, dict) and res.get("error"):
                    entry["error"] = res["error"]
                    entry["status"] = "error"
            elif kind == "error":
                entry["status"] = "error"
                entry["error"] = payload.get("error") or payload.get("message") or "工具执行出错"
            return
        if typ == "turn.completed":
            if f"turn_end:{self.turn}" in self._by_id:
                return
            # Finalize streaming assistant messages
            for e in self._assistants.values():
                e["streaming"] = False
            response = str(payload.get("response") or "")
            result_type = str(payload.get("resultType") or "")
            response_dup = False
            if response:
                last = self.entries[-1] if self.entries else None
                if last and last.get("kind") == "assistant":
                    response_dup = response.strip() == str(last.get("text") or "").strip()
            self._add({
                "id": f"turn_end:{self.turn}", "kind": "turn_end",
                "ts": ts, "label": "本轮完成",
                "result_type": result_type or "completed",
                "status": "success" if result_type in ("success", "completed", "") else result_type,
                "response": _clip(response), "response_duplicate": response_dup,
                "duration_ms": payload.get("duration"),
                "usage": payload.get("usage") or {},
            })
            return
        if typ == "turn.failed":
            err = payload.get("error") or {}
            if not isinstance(err, dict):
                err = {"message": str(err)}
            msg = str(err.get("message") or err.get("underlyingErrorMessage") or
                      payload.get("turnPhase") or "Z Code turn failed")
            for e in self._assistants.values():
                e["streaming"] = False
            self._error_n += 1
            self._add({
                "id": f"turn_error:{self.turn}:{self._error_n}", "kind": "error",
                "ts": ts, "label": "执行错误", "message": _clip(msg),
                "detail": err,
            })
            return


class ExecutionTimeline:
    """Owns incremental parsers for all turns of one task."""

    def __init__(self, task_dir: str | Path):
        self.task_dir = Path(task_dir)
        self.parsers: dict[str, ExecutionParser] = {}
        self.poll()

    def poll(self) -> bool:
        log_dir = self.task_dir / "logs"
        paths = {}
        if log_dir.is_dir() and log_dir.resolve().parent == self.task_dir.resolve():
            for p in log_dir.glob("protocol_turn_*.jsonl"):
                match = re.fullmatch(r"protocol_turn_(\d+)\.jsonl", p.name)
                if match and not p.is_symlink():
                    paths[str(p)] = int(match[1])
        changed = set(paths) != set(self.parsers)
        for key in set(self.parsers) - set(paths):
            del self.parsers[key]
        for key, turn in paths.items():
            if key not in self.parsers:
                self.parsers[key] = ExecutionParser(key, turn)
            if self.parsers[key].poll():
                changed = True
        return changed

    def entries(self) -> list[dict]:
        rows = []
        for parser in sorted(self.parsers.values(), key=lambda p: p.turn):
            for entry in parser.entries:
                row = {k: v for k, v in entry.items() if not k.startswith("_")}
                # A resumed session can reuse native message/tool identifiers.
                if row["kind"] in ("tool", "assistant"):
                    row["id"] = f'{parser.turn}:{row["id"]}'
                rows.append(row)
        return rows

    @property
    def has_protocol(self) -> bool:
        return any(p.entries for p in self.parsers.values())


def _combine_turn(rows, turn, tn, task_status):
    """Fill missing portions of a partial/legacy turn from persisted task data."""
    status = str(turn.get("status") or task_status or "")
    request = str(turn.get("user_text") or "")
    user = next((e for e in rows if e["kind"] == "user"), None)
    if user:
        # The log carries the original prompt. Never follow a prompt_path from
        # a task file: imported workspaces can contain stale/foreign paths.
        user["text"] = request or user["text"]
        user["status"] = status
        if user["text"] == user["prompt_full"]:
            user.pop("prompt_full")
    elif request:
        rows.insert(0, {"id": f"user:{tn}", "kind": "user", "turn": tn, "ts": 0,
                        "label": "用户指令", "text": request, "status": status})
    end = next((e for e in rows if e["kind"] == "turn_end"), None)
    error = next((e for e in rows if e["kind"] == "error"), None)
    response = str((end or {}).get("response") or turn.get("response") or "")
    last = next((e for e in reversed(rows) if e["kind"] == "assistant"), None)
    if response and (not last or not last["text"].strip().startswith(response.strip())):
        # Non-streaming providers may only send the reply in turn.completed.
        i = rows.index(end) if end else len(rows)
        rows.insert(i, {"id": f"assistant:final:{tn}", "kind": "assistant", "turn": tn,
                        "ts": (end or {}).get("ts", 0), "label": "模型回复",
                        "text": _clip(response), "streaming": False})
    if end and response:
        end["response_duplicate"] = True
    if (not error and turn.get("error") and status not in ("PAUSED", "STOPPED", "INTERRUPTED")
            and not (end and end["status"] in ("error", "failed"))):
        rows.append({"id": f"error:task:{tn}", "kind": "error", "turn": tn,
                     "ts": 0, "label": "执行错误", "message": _clip(turn["error"])})
    if end or error or status in {"SUCCEEDED", "FAILED", "STOPPED", "INTERRUPTED", "PAUSED"}:
        for e in rows:
            if e["kind"] == "assistant":
                e["streaming"] = False
            if e["kind"] == "tool" and e["status"] in {"scheduled", "running"}:
                e["status"] = "interrupted" if status in {"PAUSED", "STOPPED", "INTERRUPTED"} else "incomplete"
    return rows


def build_timeline(task: dict, timeline: ExecutionTimeline | None) -> dict:
    """Merge by turn number, including gaps and partial native logs."""
    task = task or {}
    by_turn = {}
    for row in timeline.entries() if timeline else ():
        by_turn.setdefault(row["turn"], []).append(row)
    meta = {_number(t.get("turn"), i): t for i, t in enumerate(task.get("turns") or [], 1)
            if isinstance(t, dict)}
    if task.get("user_request"):
        first = meta[1] = dict(meta.get(1, {}))
        first["user_text"] = first.get("user_text") or task["user_request"]
    if task.get("status") == "FAILED" and task.get("error"):
        tn = max([*meta, *by_turn], default=1)
        last = meta[tn] = dict(meta.get(tn, {}))
        err = task["error"]
        last["error"] = last.get("error") or (err.get("message") if isinstance(err, dict) else err)
    entries = []
    for tn in sorted(set(meta) | set(by_turn)):
        entries.extend(_combine_turn(by_turn.get(tn, []), meta.get(tn, {}), tn, task.get("status")))
    tools = [e for e in entries if e.get("kind") == "tool"]
    errors = [e for e in entries if e.get("kind") == "error" or
              e.get("status") in ("error", "failed")]
    return _visible({
        "schema": "oda.harness_execution/1",
        "task_id": task.get("task_id") or "",
        "project_id": task.get("project_id") or "",
        "title": task.get("title") or "",
        "status": task.get("status") or "",
        "stage": task.get("stage") or "",
        "created_at": task.get("created_at") or "",
        "updated_at": task.get("updated_at") or "",
        "prompt_full_available": bool(entries and any(e.get("prompt_full") for e in entries)),
        "entries": entries,
        "summary": {
            "n_entries": len(entries),
            "n_tools": len(tools),
            "n_tools_running": sum(1 for e in tools if e.get("status") in ("running", "scheduled")),
            "n_tools_error": sum(1 for e in tools if e.get("status") == "error"),
            "n_assistant": sum(1 for e in entries if e.get("kind") == "assistant"),
            "n_errors": len(errors),
            "live_tools": list(task.get("live_tools") or [])[-3:],
            "live_text": next((e["text"][-400:] for e in reversed(entries)
                               if e.get("streaming")), ""),
            "active_tool_names": list(task.get("active_tool_names") or []),
            "status": task.get("status") or "",
            "stage": task.get("stage") or "",
        },
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    })
