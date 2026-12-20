"""Offline checks for the persisted Z Code execution panel."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from app.harness_execution import ExecutionTimeline, build_timeline


def _event(typ, ts, **payload):
    data = {"method": "session/event", "params": {"type": typ, "timestamp": ts, "payload": payload}}
    return json.dumps(data, ensure_ascii=False).encode("utf8") + b"\n"


def _log(root, turn=1):
    path = root / "logs" / f"protocol_turn_{turn}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _tool(kind, ts, tid="tool", **kw):
    return _event("tool.updated", ts, kind=kind, toolCallId=tid, toolName="read", **kw)


def _stream(kind, ts, **kw):
    return _event("model.streaming", ts, kind=kind, **kw)


def test_live_append_partial_utf8_restart_and_aggregate(tmp_path):
    path = _log(tmp_path)
    prefix = b'{"method":"telemetry"}\n{"method":"session/event",broken\n'
    prefix += _event("turn.started", 100, input="context and user")
    prefix += _event("turn.started", 101, input="duplicate")
    prefix += _stream("reasoning_delta", 102, delta="private reasoning")
    prefix += _stream("text_delta", 103, delta="检查")
    prefix += _stream("text_delta", 104, delta="中")
    prefix += _stream("tool_input_start", 105, toolCallId="tool")
    prefix += _stream("tool_input_delta", 106, toolCallId="tool", delta='{"file_')
    prefix += _stream("tool_input_delta", 107, toolCallId="tool", delta='path":"test"}')
    prefix += _stream("tool_input_end", 108, toolCallId="tool")
    prefix += _tool("scheduled", 109) + _tool("started", 110)
    preview = _tool("progress", 113, outputPreview={"text": "运行中"}, elapsedMs=3)
    cut = preview.index("运行中".encode()) + 2
    path.write_bytes(prefix + preview[:cut])
    tl = ExecutionTimeline(tmp_path)
    task = {"status": "RUNNING", "turns": [{"turn": 1, "user_text": "user"}]}
    rows = build_timeline(task, tl)["entries"]
    assert [e["kind"] for e in rows] == ["user", "assistant", "tool"]
    assert rows[0]["text"] == "user" and rows[0]["prompt_full"] == "context and user"
    assert rows[1]["text"] == "检查中" and not rows[1]["streaming"]
    assert rows[2]["input"] == {"file_path": "test"}
    assert rows[2]["status"] == "running" and not rows[2]["progress"]
    assert not tl.poll()
    with path.open("ab") as out:
        out.write(preview[cut:])
    assert tl.poll() and not tl.poll()
    data = build_timeline(task, tl)
    assert data["summary"]["n_tools_running"] == 1
    assert data["entries"][-1]["progress"] == "运行中"
    with path.open("ab") as out:
        out.write(_tool("result", 125, duration=12,
                        result={"success": True, "content": "ok", "truncated": True,
                                "originalBytes": 8, "returnedBytes": 2}))
        out.write(_stream("tool_call", 127, toolCallId="other", input={"path": "new"}))
        out.write(_tool("started", 130, "other"))
        out.write(_tool("error", 145, "other", error={"message": "timeout"}))
        out.write(_stream("text_delta", 150, assistantMessageId="done", delta="结果"))
        out.write(_event("turn.completed", 152, resultType="success", response="结果"))
    assert tl.poll()
    data = build_timeline(task, tl)
    rows = data["entries"]
    assert rows[2]["duration_ms"] == 12 and rows[2]["result"] == "ok"
    assert rows[2]["result_truncated"] and rows[2]["original_bytes"] == 8
    assert rows[3]["duration_ms"] == 15 and rows[3]["error"]["message"] == "timeout"
    assert rows[3]["input"] == {"path": "new"}
    assert rows[-1]["response_duplicate"] and len(rows) == 6
    assert data["summary"]["n_tools_error"] == data["summary"]["n_errors"] == 1
    assert data["summary"]["n_tools_running"] == 0
    assert data["summary"]["n_assistant"] == 2
    assert build_timeline(task, ExecutionTimeline(tmp_path))["entries"] == rows
    assert "private reasoning" not in json.dumps(data)


def test_legacy_mixed_turns_and_reused_ids(tmp_path):
    task = {"status": "SUCCEEDED", "user_request": "first", "turns": [
        {"turn": 1, "response": "legacy"},
        {"turn": 2, "user_text": "second"},
        {"turn": 10, "user_text": "last"},
    ]}
    for turn in (10, 2):
        _log(tmp_path, turn).write_bytes(
            _tool("result", 100, result={"success": True, "content": "done"})
            + _event("turn.completed", 102, response=f"reply {turn}", resultType="success"))
    tl = ExecutionTimeline(tmp_path)
    rows = build_timeline(task, tl)["entries"]
    assert [r["turn"] for r in rows] == [1, 1, 2, 2, 2, 2, 10, 10, 10, 10]
    assert len({e["id"] for e in rows}) == len(rows)
    assert [r["text"] for r in rows if r["kind"] == "assistant"] == ["legacy", "reply 2", "reply 10"]
    _log(tmp_path, 2).unlink()
    assert tl.poll()
    assert build_timeline(task, tl)["summary"]["n_tools"] == 1
    _log(tmp_path, 10).write_bytes(_event("turn.failed", 103, error="offline"))
    assert tl.poll()
    result = build_timeline(task, tl)
    assert result["summary"]["n_errors"] == 1
    assert result["summary"]["n_tools"] == 0
    assert result["entries"][-1]["message"] == "offline"


def test_legacy_errors_and_incomplete_logs(tmp_path):
    task = {"user_request": "question", "status": "FAILED", "error": {"message": "offline"}}
    tl = ExecutionTimeline(tmp_path)
    assert not tl.has_protocol
    assert build_timeline(task, tl)["entries"] == build_timeline(task, None)["entries"]
    assert build_timeline(task, tl)["summary"]["n_errors"] == 1
    _log(tmp_path).write_bytes(_tool("started", 100))
    assert tl.poll()
    assert build_timeline({"status": "PAUSED"}, tl)["entries"][0]["status"] == "interrupted"
    assert build_timeline({"status": "FAILED"}, tl)["entries"][0]["status"] == "incomplete"
    # Summary creation must never mutate the incremental parser state.
    assert build_timeline({"status": "RUNNING"}, tl)["entries"][0]["status"] == "running"


def test_masked_bridge_payload(tmp_path):
    _log(tmp_path).write_bytes(
        _stream("tool_call", 1, toolCallId="tool", input={"apiKey": "privateAAA",
            "args": ["--password privateBBB", "Authorization: Bearer privateCCC"]})
        + _tool("result", 2, result={"content": '{"access_token":"privateDDD"}'})
        + _event("turn.failed", 3, error={"message": "failed", "client_secret": "privateEEE"}))
    tl = ExecutionTimeline(tmp_path)
    data = build_timeline({"pid": 535, "title": "API_KEY=privateFFF"}, tl)
    assert "private" not in json.dumps(data)
    assert "pid" not in data and data["entries"][0]["input"]["apiKey"] == "••••"
    assert tl.entries()[0]["input"]["apiKey"] == "privateAAA"


def test_service_keeps_cached_timelines_project_local_and_read_only(tmp_path):
    from app.harness_service import HarnessService, TASK_SCHEMA

    svc = HarnessService.__new__(HarnessService)
    svc._tasks = {}
    svc._exec_timelines = {}
    for pid in ("first", "other", "first"):
        project = SimpleNamespace(path=tmp_path / pid, project_id=pid)
        task_dir = Path(project.path) / "Harness" / "same"
        data = {"schema": TASK_SCHEMA, "task_id": "same", "project_id": pid, "status": "SUCCEEDED"}
        if not task_dir.exists():
            _log(task_dir).write_bytes(_event("turn.started", 1, input=pid))
            (task_dir / "task.json").write_text(json.dumps(data), encoding="utf8")
        original = (task_dir / "task.json").stat().st_mtime_ns
        result = svc.execution(project, "same")
        assert result["ok"] and result["log_available"]
        assert result["entries"][0]["text"] == pid
        assert not svc.execution(project, "../same")["ok"]
        assert (task_dir / "task.json").stat().st_mtime_ns == original
        assert not (project.path / "Harness" / "active_session.json").exists()
    assert len(svc._exec_timelines) == 2
