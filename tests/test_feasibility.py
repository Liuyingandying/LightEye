"""Feasibility engine — deterministic physics checks (level A) and ratings."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.path.insert(0, str(ROOT / "resources" / "copilot"))

from knowledge import feasibility as F  # noqa: E402


def P(**kw):
    out = {}
    for k, v in kw.items():
        out[k] = {"value": v, "unit": "", "source": "user_specified"}
    return out


def test_na_fnumber_conflict_is_critical():
    params = P(na=0.9, f_number=0.4)
    res = F.evaluate(params, {"system_type": "imaging_objective", "conjugate": "infinite"})
    ids = [f["id"] for f in res["findings"]]
    assert "PHYS-NAF-002" in ids
    assert res["verdict"]["status"] == "conflict"
    assert res["verdict"]["label"] == "存在已确认的约束冲突"


def test_na_fnumber_consistent_passes():
    params = P(na=0.25, f_number=2.0)
    res = F.evaluate(params, {"system_type": "imaging_objective", "conjugate": "infinite"})
    assert all(f["id"] != "PHYS-NAF-002" for f in res["findings"])
    assert res["verdict"]["status"] != "conflict"


def test_diffraction_cutoff_conflict():
    # NA 0.4 => cutoff ≈ 1454 lp/mm @ 0.55µm; 2000 lp/mm is impossible
    params = P(na=0.4, mtf_freq_lp_mm=2000.0, mtf_min=0.3)
    res = F.evaluate(params, {"system_type": "microscope_objective", "conjugate": "finite"})
    assert any(f["id"] == "PHYS-DIF-001" and f["severity"] == "critical" for f in res["findings"])
    assert res["verdict"]["status"] == "conflict"


def test_mtf_near_diffraction_limit_flags_high():
    params = P(na=0.4, mtf_freq_lp_mm=1200.0, mtf_min=0.3)
    res = F.evaluate(params, {"system_type": "microscope_objective", "conjugate": "finite"})
    assert any(f["id"] == "PHYS-DIF-002" and f["severity"] == "high" for f in res["findings"])


def test_nyquist_conflict_with_pitch():
    params = P(pixel_pitch_um=4.0, mtf_freq_lp_mm=250.0)
    res = F.evaluate(params, {"system_type": "endoscope", "conjugate": "finite"})
    assert any(f["id"] == "PHYS-NYQ-001" and f["severity"] == "critical" for f in res["findings"])


def test_sensor_diagonal_must_be_covered():
    # image_height is semi-image height: 1.2x1.2 sensor needs >= 0.848 mm.
    params = P(sensor_width_mm=1.2, sensor_height_mm=1.2, image_height_mm=0.7)
    res = F.evaluate(params, {"system_type": "endoscope", "conjugate": "finite"})
    assert any(f["id"] == "PHYS-SEN-002" for f in res["findings"])
    params2 = P(sensor_width_mm=1.2, sensor_height_mm=1.2, image_height_mm=1.8)
    res2 = F.evaluate(params2, {"system_type": "endoscope", "conjugate": "finite"})
    assert any(f["id"] == "PHYS-SEN-003" for f in res2["findings"])


def test_field_vs_image_height_paraxial():
    params = P(efl_mm=50.0, field_deg=20.0, field_mode="full")
    res = F.evaluate(params, {"system_type": "imaging_objective", "conjugate": "infinite"})
    info = [f for f in res["findings"] if f["id"] == "PHYS-FLD-001"]
    import math
    expected = 50 * math.tan(math.radians(10))
    assert info
    assert f"{expected:.2f}" in info[0]["evidence"]


def test_inconsistent_field_and_image_height():
    params = P(efl_mm=50.0, field_deg=20.0, field_mode="full", image_height_mm=30.0)
    res = F.evaluate(params, {"system_type": "imaging_objective", "conjugate": "infinite"})
    assert any(f["id"] == "PHYS-FLD-002" and f["severity"] == "critical" for f in res["findings"])


def test_finite_conjugate_relation():
    # object 25mm in front, m=-2 => image 50mm behind, f = s·s'/(s-s') with s=-25, s'=50
    # f = (-25·50)/(-25-50) = 16.67 mm
    ok = P(object_distance_mm=-25.0, magnification=-2.0, efl_mm=16.667)
    res = F.evaluate(ok, {"system_type": "microscope_objective", "conjugate": "finite"})
    assert any(f["id"] == "PHYS-CON-002" for f in res["findings"])
    bad = P(object_distance_mm=-25.0, magnification=-2.0, efl_mm=50.0)
    res2 = F.evaluate(bad, {"system_type": "microscope_objective", "conjugate": "finite"})
    assert any(f["id"] == "PHYS-CON-001" and f["severity"] == "critical" for f in res2["findings"])


def test_telescope_afocal_note():
    params = P(efl_mm=400.0)
    res = F.evaluate(params, {"system_type": "telescope", "conjugate": "afocal"})
    ids = [f["id"] for f in res["findings"]]
    assert "PHYS-TLS-001" in ids and "PHYS-TLS-002" in ids


def test_dry_na_above_one_is_conflict():
    params = P(na=1.2)
    res = F.evaluate(params, {"system_type": "microscope_objective", "conjugate": "finite"})
    assert any(f["id"] == "PHYS-NAI-001" and f["severity"] == "critical" for f in res["findings"])
    # oil immersion resolves it
    res2 = F.evaluate(P(na=1.2, immersion="oil"),
                      {"system_type": "microscope_objective", "conjugate": "finite"})
    assert all(f["id"] != "PHYS-NAI-001" for f in res2["findings"])


def test_difficulty_bands():
    easy = F.evaluate(P(efl_mm=50.0, f_number=5.6, field_deg=10.0),
                      {"system_type": "imaging_objective", "conjugate": "infinite"})
    assert easy["difficulty"]["level"] in ("低", "中")
    hard = F.evaluate(P(na=0.95, field_deg=120.0, field_mode="full", max_diameter_mm=2.5),
                      {"system_type": "endoscope", "conjugate": "finite"})
    assert hard["difficulty"]["level"] in ("高", "研究级")
    unknown = F.evaluate({}, {})
    assert unknown["difficulty"]["level"] == "无法评级"


def test_no_pseudo_probabilities():
    import re
    res = F.evaluate(P(na=0.9, field_deg=100.0, field_mode="full", max_diameter_mm=2.5),
                     {"system_type": "endoscope", "conjugate": "finite"})
    text = str(res)
    # ordinal ratings only — never an uncalibrated success probability
    for banned in ("成功概率", "成功率", "成功率为", "probability of success"):
        assert banned not in text
    assert not re.search(r"\d+(\.\d+)?\s*%\s*(成功|概率|把握)", text)
    assert res["difficulty"]["level"] in ("高", "研究级")


def test_insufficient_info_verdict():
    res = F.evaluate(P(efl_mm=50.0), {"system_type": "", "conjugate": ""})
    assert res["verdict"]["status"] == "insufficient"
    assert res["verdict"]["label"] == "信息不足，需进一步确认"
