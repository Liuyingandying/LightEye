# -*- coding: utf-8 -*-
"""Phase 3 fake CLI: writes a valid candidate_plan.json for zero-cost tests.

It reads ``input/candidate_plan.schema.json`` so the plan always stays inside
the task's optimizable-variable whitelist.  Never used for real optics.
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
    cwd = os.getcwd()
    i = 0
    while i < len(argv):
        if argv[i] == "--cwd" and i + 1 < len(argv):
            cwd = argv[i + 1]
            i += 2
        else:
            i += 1
    root = Path(cwd)
    seed = root / "input" / "seed.zmx"
    sha = hashlib.sha256(seed.read_bytes()).hexdigest()
    allowed = []
    schema_path = root / "input" / "candidate_plan.schema.json"
    if schema_path.exists():
        spec = json.loads(schema_path.read_text(encoding="utf-8"))
        allowed = [v["id"] for v in
                   (spec.get("allowed_variables") or {}).get("variables") or []]
    variables = allowed[:3] or ["S1_R"]
    out = root / "output"
    out.mkdir(exist_ok=True)
    if not os.environ.get("FAKE_P3_NO_PLAN"):
        plan = {
            "schema": "oda.agent_design_plan/1",
            "base_seed_sha256": sha,
            "action": "optimize",
            "merit_profile": "rms_priority",
            "variables": variables,
            "timeout_seconds": 60,
            "rationale": "fake CLI for zero-cost dispatch test",
            "expected_tradeoff": "test only",
            "risks": ["MOCK"],
        }
        if os.environ.get("FAKE_P3_BAD_VAR"):
            plan["variables"] = ["S99_R"]
        (out / "candidate_plan.json").write_text(
            json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        print("[fake-p3-cli] wrote output/candidate_plan.json")
    print(json.dumps({"sessionId": "sess_fake_p3",
                      "usage": {"input_tokens": 10, "output_tokens": 20},
                      "response": "PLAN_WRITTEN"}))
    if os.environ.get("FAKE_P3_SLEEP"):
        time.sleep(float(os.environ["FAKE_P3_SLEEP"]))
    return int(os.environ.get("FAKE_P3_EXIT", "0"))


if __name__ == "__main__":
    raise SystemExit(main())
