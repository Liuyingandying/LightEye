from __future__ import annotations

import json
from pathlib import Path

from app.project_data import ProjectDataAdapter, _version_payload

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "resources" / "sample_data" / "cooke_triplet"
OPTIMIZED = SAMPLE / "versions" / "20261104_214644_optimized"


def test_optiland_sample_exposes_measured_spot_and_separate_distortion():
    payload = _version_payload(OPTIMIZED)
    assert payload is not None
    assert payload["engine"]["id"] == "optiland"
    assert len(payload["spot_points"]) == 3 * 3 * 127
    assert payload["spot_meta"]["points_available"] is True
    # Exported headline RMS remains available alongside per-field detail.
    rms = payload["metrics"]["spot_rms_um"]
    assert [item["field"] for item in rms] == [1, 2, 3]
    assert [item["rms_um"] for item in rms] == [15.38947, 26.54673, 24.70412]
    assert max(item["rms_um"] for item in rms) == payload["metrics"]["spot_worst_rms_um"]
    assert all(item["basis"] == "polychromatic" for item in rms)
    assert "逐视场多色 RMS" in payload["spot_meta"]["point_sampling"]["pattern"]
    distortion = [s for s in payload["fcd"]["series"]
                  if len(s["distortion_pct"]) == len(s["height_mm"])]
    curvature = [s for s in payload["fcd"]["series"]
                 if len(s["tangential_shift_mm"]) == len(s["height_mm"])
                 and len(s["sagittal_shift_mm"]) == len(s["height_mm"])]
    assert len(distortion) == 3
    assert curvature == []
    assert all(s["field_coordinate"] == "physical" and s["field_unit"] == "deg"
               for s in distortion)
    assert max(distortion[0]["height_mm"]) == 20.0


def test_optiland_availability_does_not_report_distortion_as_field_curvature(tmp_path):
    project = tmp_path / "public"
    version = project / "versions" / "v1"
    version.mkdir(parents=True)
    (version / "metrics.json").write_text('{"spot_worst_rms_um": 4}', encoding="utf-8")
    (version / "analyses.json").write_text(json.dumps({
        "fcd": {"series": [{
            "field_coordinate": "physical", "field_unit": "deg",
            "height_mm": [0, 10, 20], "distortion_pct": [0, 0.2, 0.6],
            "tangential_shift_mm": [], "sagittal_shift_mm": [],
        }]}
    }), encoding="utf-8")
    available = ProjectDataAdapter(None)._availability([version])
    assert available["distortion"] is True
    assert available["field_curvature"] is False
    assert available["spot"] is False


def test_field_rms_prefers_engine_result_and_never_substitutes_worst_wavelength(tmp_path):
    version = tmp_path / "versions" / "example"
    version.mkdir(parents=True)
    (version / "osd.json").write_text('{"system": {}}', encoding="utf-8")
    (version / "metrics.json").write_text(json.dumps({
        "spot_rms_um": [{"field": 1, "rms_um": 30}, {"field": 2, "rms_um": 20}]
    }), encoding="utf-8")
    colors = [{"wave": 1, "rms_um": 30}, {"wave": 2, "rms_um": 18}]
    (version / "analyses.json").write_text(json.dumps({
        "engine": {"id": "optiland"},
        "spot": {"fields": [
            {"field": 1, "rms_um": 26.55, "per_wavelength": colors},
            {"field": 2, "per_wavelength": colors},
            {"field": 3, "per_wavelength": colors[:1]},
            {"field": 4, "per_wavelength": colors},
        ]},
    }), encoding="utf-8")
    payload = _version_payload(version)
    assert payload["metrics"]["spot_rms_um"] == [
        {"field": 1, "rms_um": 26.55, "basis": "polychromatic"},
        {"field": 2, "rms_um": 20},
        {"field": 3, "rms_um": 30, "basis": "monochromatic"},
    ]
