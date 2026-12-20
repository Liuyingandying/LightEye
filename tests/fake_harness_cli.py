# -*- coding: utf-8 -*-
"""Offline fake Z Code CLI for Z Code Harness integration tests.

Never used for real optics/model calls. Writes a fake ZMX/result/report in the
task workspace and emits the same --json summary envelope shape as Z Code CLI.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path


def main() -> int:
    argv = sys.argv[1:]
    cwd = Path.cwd()
    prompt = ""
    resume = ""
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("-p", "--prompt") and i + 1 < len(argv):
            prompt = argv[i + 1]; i += 2; continue
        if a == "--cwd" and i + 1 < len(argv):
            cwd = Path(argv[i + 1]); i += 2; continue
        if a == "--resume" and i + 1 < len(argv):
            resume = argv[i + 1]; i += 2; continue
        i += 1
    if os.environ.get("FAKE_HARNESS_SLEEP"):
        time.sleep(float(os.environ["FAKE_HARNESS_SLEEP"]))
    if not resume and "PAUSE_TEST" in prompt:
        # Offline scenario for pause-at-safe-point tests: create a real CLI
        # style session log with an active tool, write an intermediate ZMX,
        # finish the tool, then wait to be safely interrupted by ODA.
        home = Path(os.environ.get("USERPROFILE") or str(cwd))
        logdir = home / ".zcode" / "cli" / "log"
        logdir.mkdir(parents=True, exist_ok=True)
        logfile = logdir / "zcode-fake-pause.jsonl"

        def emit(event, **fields):
            rec = {
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
                "event": event, "message": event,
                "sessionId": "sess_fake_pause_001",
            }
            rec.update(fields)
            with logfile.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
                fh.flush()

        emit("session.event.persistence.completed")
        emit("tool.call.started", toolCallId="tool-pause-1",
             context={"toolName": "Bash"})
        emit("tool.bash.process.started", toolCallId="tool-pause-1",
             context={"toolName": "Bash", "pid": os.getpid()})
        work = cwd / "work"
        work.mkdir(parents=True, exist_ok=True)
        (work / "intermediate.zmx").write_text("FAKE_INTERMEDIATE_ZMX\n",
                                                encoding="utf-8")
        time.sleep(1.4)
        emit("tool.call.completed", toolCallId="tool-pause-1",
             context={"toolName": "Bash"})
        emit("tool.bash.process.exited", toolCallId="tool-pause-1",
             context={"toolName": "Bash", "pid": os.getpid(), "exitCode": 0})
        time.sleep(30)
        return 1
    if not resume and "BLOCKER_TEST" in prompt:
        sys.stderr.write("OpticStudio license authorization required. Please sign in.\n")
        sys.stderr.flush()
        time.sleep(20)
        return 1
    if not resume and "SLOW_TEST" in prompt:
        time.sleep(3.0)
    out = cwd / "output"
    out.mkdir(parents=True, exist_ok=True)
    seed = cwd / "input" / "seed" / "model.zmx"
    seed_sha = hashlib.sha256(seed.read_bytes()).hexdigest() if seed.exists() else ""
    zmx = out / "final_design.zmx"
    zmx.write_bytes(b"FAKE_HARNESS_CANDIDATE_ZMX\n" + seed_sha.encode() + b"\n")
    zsha = hashlib.sha256(zmx.read_bytes()).hexdigest()
    result = {
        "schema": "oda.harness_result/1",
        "status": "PARTIAL",
        "summary": "offline fake harness result for integration tests",
        "candidate_zmx": "output/final_design.zmx",
        "candidate_sha256": zsha,
        "design_changes": "fake test change",
        "metrics": {"mtf_at_req_T_worst": {"value": 0.21, "source": "fake"}},
        "contract_checks": [
            {"key": "mtf_min", "target": 0.3, "measured": 0.21,
             "status": "FAIL", "evidence": "fake harness cli"}],
        "optimization_steps": ["fake step"],
        "artifacts": [{"path": "output/final_design.zmx", "kind": "zmx",
                       "sha256": zsha}],
        "report_md": "output/report.md",
        "limitations": ["fake only"],
    }
    (out / "harness_result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "report.md").write_text(
        "# Fake Harness Report\n\nResume: " + (resume or "(new)"), encoding="utf-8")
    sid = resume or "sess_fake_harness_001"
    summary = {
        "sessionId": sid,
        "response": "FAKE_DONE " + ("RESUMED" if resume else "INITIAL"),
        "usage": {"source": "fake", "modelRequestCount": 1,
                  "inputTokens": 10, "outputTokens": 5, "totalTokens": 15},
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
