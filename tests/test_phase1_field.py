# -*- coding: utf-8 -*-
"""Phase 1 Task 2 regressions: full/half/diagonal field semantics."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "resources" / "copilot"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from knowledge import feasibility as F  # noqa: E402
from knowledge import requirements as R  # noqa: E402
from app import contract_service as CS  # noqa: E402
from app import design_contract as DC  # noqa: E402


@pytest.mark.parametrize("text,ftype", [
    ("设计一个 50 mm F/5 全视场 20° 的成像物镜", "full_field_angle"),
    ("设计一个 50 mm F/5 半视场 20° 的成像物镜", "half_field_angle"),
    ("设计一个 50 mm F/5 对角视场 20° 的成像物镜", "diagonal_field_angle"),
    ("设计一个 50 mm F/5 水平视场 20° 的成像物镜", "unspecified_field_angle"),
    ("设计一个 50 mm F/5 垂直视场 20° 的成像物镜", "unspecified_field_angle"),
    ("设计一个 50 mm F/5 视场 20° 的成像物镜", "unspecified_field_angle"),
])
def test_field_parser_types(text, ftype):
    spec = R.parse_requirements(text)
    assert spec["field"]["type"] == ftype


def test_full_half_diagonal_contract_cells():
    full = CS.apply_parse(DC.empty_contract(), "设计一个 50 mm、F/5、全视场 20° 的可见光成像物镜")[0]
    half = CS.apply_parse(DC.empty_contract(), "设计一个 50 mm、F/5、半视场 20° 的可见光成像物镜")[0]
    diag = CS.apply_parse(DC.empty_contract(), "设计一个 50 mm、F/5、对角视场 20° 的可见光成像物镜")[0]
    assert full["parameters"]["field_mode"]["value"] == "full"
    assert full["parameters"]["field_deg"]["value"] == 20
    assert half["parameters"]["field_mode"]["value"] == "half"
    assert diag["parameters"]["field_mode"]["value"] == "full"
    assert diag["parameters"]["field_axis"]["value"] == "diagonal"
    unspecified = CS.apply_parse(DC.empty_contract(), "设计一个 50 mm、F/5、视场 20° 的可见光成像物镜")[0]
    assert "field_mode" not in unspecified["parameters"]
    assert any(p["key"] == "field_mode" for p in unspecified["pending"])


def test_field_mode_question_and_answer():
    c = CS.apply_parse(DC.empty_contract(), "设计一个 50 mm、F/5、视场 20° 的可见光成像物镜")[0]
    q = CS.next_question(c)
    assert q and q["key"] == "field_mode"
    c = CS.answer_question(c, "field_mode", "半视场")
    assert c["parameters"]["field_mode"]["value"] == "half"
    assert not any(p["key"] == "field_mode" for p in c["pending"])


def test_old_v1_field_angle_without_mode_is_marked_pending():
    v1 = {"schema": "oda.requirement/1", "raw_input": "50 mm 成像物镜，视场 20°",
          "structured": {"field_deg": {"value": 20, "unit": "°", "state": "extracted"}}}
    c = DC.migrate_v1(v1)
    assert c["parameters"]["field_deg"]["value"] == 20
    assert any(p["key"] == "field_mode" for p in c["pending"])


def test_sensor_uses_half_dimension_not_full_diagonal():
    def p(**kw):
        return {k: {"value": v, "unit": "", "source": "user"} for k, v in kw.items()}
    ok = F.check_sensor_cover(p(sensor_width_mm=36, sensor_height_mm=24,
                                image_height_mm=21.6, field_axis="diagonal"), {})
    assert ok["id"] == "PHYS-SEN-003"
    bad = F.check_sensor_cover(p(sensor_width_mm=36, sensor_height_mm=24,
                                 image_height_mm=10, field_axis="diagonal"), {})
    assert bad["id"] == "PHYS-SEN-002"
    h_ok = F.check_sensor_cover(p(sensor_width_mm=36, sensor_height_mm=24,
                                  image_height_mm=18, field_axis="horizontal"), {})
    assert h_ok["id"] == "PHYS-SEN-003"


def test_unknown_field_mode_does_not_get_paraxial_height():
    def p(**kw):
        return {k: {"value": v, "unit": "", "source": "user"} for k, v in kw.items()}
    res = F.check_field_image_height(p(efl_mm=50, field_deg=20), {"conjugate": "infinite"})
    assert [x["id"] for x in res] == ["PHYS-FLD-000"]
