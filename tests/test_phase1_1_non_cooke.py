# -*- coding: utf-8 -*-
"""Phase 1.1 Task C: non-Cooke contract checks (synthetic + real marker)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.evaluation_contract import build_unified  # noqa: E402
from app.zemax_metrics import zemax_from_bundle  # noqa: E402


def _contract(**over):
    c = {"version": 1, "parameters": {
        "na": {"value": 0.9, "unit": "", "source": "user_specified"},
        "magnification": {"value": -100.0, "unit": "×", "source": "user_specified"},
        "object_height_mm": {"value": 0.11, "unit": "mm", "source": "user_specified"},
        "wavelengths_nm": {"value": [486.1327, 546.074, 587.5618, 656.2725],
                           "unit": "nm", "source": "user_specified"},
        "mtf_freq_lp_mm": {"value": 20.0, "unit": "lp/mm", "source": "user_specified"},
    }, "acceptance": {"criteria": [
        {"metric": "mtf", "target": "≥0.15"}
    ]}, "hard_constraints": []}
    c.update(over)
    return c


def _z(**over):
    base = {"efl_mm": 2.237969, "working_fno": 54.16, "na": 0.9,
            "magnification": -99.9999996, "enpd": 0.779,
            "rms_worst_um": 56.302, "mtf_at_req_T_worst": 0.187,
            "mtf_at_req_freq_lpmm": 20.0, "distortion_pct": 0.078,
            "n_elements": 13, "total_track_mm": 223.02,
            "max_diameter_mm": 160.0,
            "wavelengths_nm": [486.1327, 546.074, 587.5618, 656.2725],
            "field_type": "ObjectHeight", "field_max_abs": 0.11,
            "glasses": ["N-BK7"]}
    base.update(over)
    return base


def _o():
    return {"paraxial_metrics": {"efl_mm": 2.237969, "working_fno": 2.87},
            "spot_metrics": {"per_field": [{"rms_um_poly": 56.302},
                                           {"rms_um_poly": 46.15},
                                           {"rms_um_poly": 33.27}]},
            "mtf_metrics": {"fft_mtf": {"worst_T": 0.191}},
            "wavefront_metrics": {"opd_rms_waves": 0.0419},
            "psf_metrics": {"strehl_ratio": 0.986},
            "distortion_metrics": {"max_pct": 0.07795}}


def test_non_cooke_contract_passes_on_spec_and_mtf_floor():
    d = build_unified("a" * 64, _z(), _o(), contract=_contract())
    assert d["overall_status"] == "PASS", d["hard_constraints"]
    keys = {c["key"]: c for c in d["hard_constraints"]["checks"]}
    assert keys["na"]["status"] == "PASS"
    assert keys["magnification"]["status"] == "PASS"
    assert keys["object_height_mm"]["status"] == "PASS"
    assert keys["accept_mtf"]["status"] == "PASS"


def test_cover_glass_is_unverified_not_guessed():
    c = _contract()
    c["parameters"]["cover_glass_mm"] = {"value": 0.17, "unit": "mm",
                                         "source": "user_specified"}
    d = build_unified("a" * 64, _z(), _o(), contract=c)
    assert d["overall_status"] == "UNVERIFIED"
    check = next(x for x in d["hard_constraints"]["checks"]
                 if x["key"] == "cover_glass_mm")
    assert check["status"] == "UNVERIFIED"
    assert check["measured"] is None


def test_zemax_bundle_reads_na_and_magnification(tmp_path):
    b = tmp_path / "bundle"
    b.mkdir()
    (b / "metrics.json").write_text(json.dumps({
        "sha256": "a" * 64, "n_surfaces": 25, "n_elements": 13,
        "aperture": {"type": "ObjectSpaceNA", "value": 0.9},
        "first_order": {"efl": 2.237969, "working_fno": 54.16,
                        "pmag": -99.9999996, "enpd": 0.779},
        "spot_worst_rms_um": 56.302, "field_heights": [0.0, 0.055, 0.11],
        "wavelengths_nm": [486.1327, 546.074, 587.5618, 656.2725],
    }), encoding="utf-8")
    (b / "analyses.json").write_text(json.dumps({"mtf": {"fields": []}}),
                                     encoding="utf-8")
    (b / "osd.json").write_text(json.dumps({
        "surfaces": [], "elements": [],
        "system": {"field_type": "ObjectHeight"},
    }), encoding="utf-8")
    z = zemax_from_bundle(b, mtf_freq_lp_mm=20)
    assert z["na"] == 0.9
    assert z["magnification"] == -99.9999996
    assert z["field_type"] == "ObjectHeight"
    assert z["field_max_abs"] == 0.11


REAL_ZMX = os.environ.get("LIGHTEYE_MICROSCOPE_ZMX")


@pytest.mark.real_zemax
@pytest.mark.skipif(not REAL_ZMX or not os.environ.get("ODA_OPTILAND_PYTHON"),
                    reason="set LIGHTEYE_MICROSCOPE_ZMX and ODA_OPTILAND_PYTHON")
def test_real_non_cooke_e2e_script(tmp_path):
    out = tmp_path / "e2e"
    cmd = [sys.executable, str(ROOT / "tools" / "phase1_1_non_cooke_e2e.py"),
           "--zmx", str(REAL_ZMX), "--project-dir", str(tmp_path / "project"),
           "--out", str(out), "--optiland-python",
           os.environ["ODA_OPTILAND_PYTHON"], "--mtf-freq", "20"]
    r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300)
    assert r.returncode == 0, (r.stdout + r.stderr)[-1500:]
    d = json.loads((out / "e2e_result.json").read_text(encoding="utf-8"))
    assert d["all_checks_ok"] is True
    assert d["zemax"]["glass_segments"] == 13
    assert d["zemax"]["n_surfaces"] == 24
    assert d["evaluation"]["overall_status"] in ("PASS", "UNVERIFIED")
