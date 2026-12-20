# -*- coding: utf-8 -*-
"""Phase 3 fake candidate worker: a changed byte, a recorded variable.

Zero-cost only.  It never produces a valid optical design; the real path uses
``tools/agent_candidate_worker.py`` with OpticStudio.  Set
``FAKE_P3_COPY_ONLY=1`` to emit a byte-identical copy so the pipeline's
"copy is not a candidate" guard can be tested.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", required=True)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--var-spec", default="")
    ap.add_argument("--python", default="")
    ap.add_argument("--timeout", type=float, default=120)
    a = ap.parse_args()
    seed = Path(a.seed)
    plan = json.loads(Path(a.plan).read_text(encoding="utf-8"))
    out = Path(a.out_dir)
    out.mkdir(parents=True)
    cand = out / "candidate.zmx"
    if os.environ.get("FAKE_P3_COPY_ONLY"):
        cand.write_bytes(seed.read_bytes())
    else:
        cand.write_bytes(seed.read_bytes() + b"\n")
    var = (plan.get("variables") or ["S1_R"])[0]
    report = {
        "schema": "oda.agent_candidate_report/2",
        "status": "SUCCEEDED",
        "seed_sha256": sha(seed),
        "plan_sha256": sha(Path(a.plan)),
        "candidate": str(cand),
        "candidate_sha256": sha(cand),
        "candidate_differs_from_seed": sha(cand) != sha(seed),
        "changed_variables": {var: {"before": 1.0, "after": 1.01, "delta": 0.01}},
        "n_changed_variables": 1,
        "merit_initial": 1.0,
        "merit_final": 0.9,
        "original_unchanged": True,
        "succeeded": True,
    }
    (out / "candidate_report.json").write_text(
        json.dumps(report, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"status": "SUCCEEDED"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
