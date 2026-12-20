# -*- coding: utf-8 -*-
"""Phase 1 Task 1 regressions: glass segments, optical elements, 3D solids."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "resources" / "copilot"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from core import osd as O  # noqa: E402
from core import geometry3d as G  # noqa: E402
from knowledge import measure as M  # noqa: E402

SAMPLE = ROOT / "resources/sample_data"
MICRO = ROOT / "tests/fixtures/microscope_100x"
COOKE = SAMPLE / "cooke_triplet/versions/20261104_214644_optimized"


def _sample(d: Path, name: str) -> dict:
    return json.loads((d / name).read_text(encoding="utf-8"))


def _surface(i, material="", radius=0.0, thickness=1.0, sd=5.0):
    return {"index": i, "material": material, "radius": radius,
            "thickness": thickness, "semi_diameter": sd, "type": "Standard",
            "comment": "", "is_stop": False}


class _FakeLDE:
    def __init__(self, materials):
        self.NumberOfSurfaces = len(materials)
        self._s = [_surface(i, m) for i, m in enumerate(materials)]

    def GetSurfaceAt(self, i):
        s = SimpleNamespace(**self._s[i])
        s.Material = self._s[i]["material"]
        return s


def test_microscope_sample_has_13_glass_segments():
    osd = _sample(MICRO, "osd.json")
    segs = O.read_elements(osd["surfaces"])
    assert len(segs) == 13
    assert len({s["material"] for s in segs}) == 8
    assert {"N-KZFS11", "BPH50"} <= {s["material"] for s in segs}
    groups = O.read_cemented_groups(segs)
    assert [g["segment_count"] for g in groups] == [1, 1, 1, 2, 3, 2, 2, 1]
    # measure.elements must rebuild from surfaces, not the stale 9-element list
    mels = M.elements(osd)
    assert len(mels) == 13
    assert len({e["cement_group"] for e in mels}) == 8


def test_cooke_sample_remains_3_air_spaced_elements():
    osd = _sample(COOKE, "osd.json")
    segs = O.read_elements(osd["surfaces"])
    assert len(segs) == 3
    assert all(not s["cemented_before"] and not s["cemented_after"] for s in segs)
    assert len(M.elements(osd)) == 3


def test_cemented_doublet_and_triplet_grouping():
    # object, doublet (1-2 SK16 / 2-3 F2), air, triplet (4-5/5-6/6-7), image
    mats = ["", "SK16", "F2", "", "S-FPL53", "N-KZFS11", "S-FPL53", "", ""]
    segs = O.read_elements([_surface(i, m) for i, m in enumerate(mats)])
    assert [(s["first_surface"], s["last_surface"], s["material"]) for s in segs] == [
        (1, 2, "SK16"), (2, 3, "F2"),
        (4, 5, "S-FPL53"), (5, 6, "N-KZFS11"), (6, 7, "S-FPL53")]
    groups = O.read_cemented_groups(segs)
    assert [g["segment_count"] for g in groups] == [2, 3]


def test_geometry_solid_segments_use_every_glass_surface():
    lde = _FakeLDE(["", "SK16", "F2", "", "SK16", "", ""])
    segs = G.glass_segments_from_lde(lde)
    assert [(a, b, m) for a, b, m in segs] == [
        (1, 2, "SK16"), (2, 3, "F2"), (4, 5, "SK16")]


def test_microscope_version_payload_reports_13_elements():
    from app.project_data import _element_summary
    osd = _sample(MICRO, "osd.json")
    n, glasses = _element_summary(osd)
    assert n == 13
    assert {"N-KZFS11", "BPH50"} <= set(glasses)
