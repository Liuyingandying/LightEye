# -*- coding: utf-8 -*-
"""Phase 1 Task 5 regressions: B2 stale analysis rejection, B4 glass identity."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "resources" / "copilot"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from core import osd as O  # noqa: E402
from knowledge import checks as C  # noqa: E402
from knowledge import review as RV  # noqa: E402

SAMPLE = ROOT / "resources/sample_data"
MICRO = ROOT / "tests/fixtures/microscope_100x"


def _sample(d: Path, name: str) -> dict:
    return json.loads((d / name).read_text(encoding="utf-8"))


def test_b4_unknown_placeholder_glass_is_rejected():
    osd = _sample(MICRO, "osd.json")
    assert C.glass_resolution(osd, {}, {}, {})["passed"] is True
    for s in osd["surfaces"]:
        if s.get("material") == "N-BK7":
            s["material"] = "NOT_A_REAL_GLASS"
            s["glass"] = {"name": "NOT_A_REAL_GLASS"}
            break
    res = C.glass_resolution(osd, {}, {}, {})
    assert res["passed"] is False
    assert "NOT_A_REAL_GLASS" in res["evidence"]


def test_b4_rule_reaches_review_findings():
    osd = _sample(MICRO, "osd.json")
    for s in osd["surfaces"]:
        if s.get("material") == "N-BK7":
            s["material"] = "NOT_A_REAL_GLASS"
            s["glass"] = {"name": "NOT_A_REAL_GLASS"}
            break
    ana = _sample(MICRO, "analyses.json")
    met = _sample(MICRO, "metrics.json")
    rv = RV.review(osd, ana, met)
    assert "SPEC-GLASS-001" in {f["id"] for f in rv["findings"]}
