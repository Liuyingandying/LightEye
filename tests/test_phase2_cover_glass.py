# -*- coding: utf-8 -*-
"""Phase 2 A1: cover-glass role detection is evidence-based, not heuristic."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "resources" / "copilot"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from knowledge import measure as M  # noqa: E402
from app.evaluation_contract import build_unified  # noqa: E402
from app.zemax_metrics import zemax_from_bundle  # noqa: E402

SAMPLE = ROOT / "tests/fixtures/microscope_100x"


def _osd() -> dict:
    return json.loads((SAMPLE / "osd.json").read_text(encoding="utf-8"))


def test_explicit_cg_comments_identify_cover_glass():
    info = M.cover_glass_element(_osd())
    assert info["status"] == "VERIFIED"
    assert info["role"] == "cover_glass"
    el = info["element"]
    assert (el["first_surface"], el["last_surface"]) == (1, 2)
    assert abs(el["ct"] - 0.17) < 1e-9
    assert "CG" in info["evidence"] or "cover" in info["evidence"]


def test_blank_plate_is_unknown_not_cover_glass():
    osd = _osd()
    for s in osd["surfaces"]:
        if s["index"] in (1, 2):
            s["comment"] = ""
    info = M.cover_glass_element(osd)
    assert info["status"] == "UNVERIFIED"
    assert info["role"] == "unknown"
    assert info["element"] is None


def test_filter_comment_is_not_cover_glass():
    osd = _osd()
    for s in osd["surfaces"]:
        if s["index"] == 1:
            s["comment"] = "IR filter"
        if s["index"] == 2:
            s["comment"] = "filter rear"
    info = M.cover_glass_element(osd)
    assert info["status"] == "UNVERIFIED"
    assert info["role"] == "unknown"       # no cover role anywhere
    # Plate roles still identifies it as a filter, not a cover glass.
    roles = M.plate_roles(osd)
    assert roles and roles[0]["role"] == "filter"


def test_contract_surface_mapping_can_confirm_cover_glass():
    osd = _osd()
    for s in osd["surfaces"]:
        if s["index"] in (1, 2):
            s["comment"] = ""
    contract = {"parameters": {"cover_glass_surface": {"value": "1-2"}}}
    info = M.cover_glass_element(osd, contract)
    assert info["status"] == "VERIFIED"
    assert info["role"] == "cover_glass"
    assert (info["element"]["first_surface"], info["element"]["last_surface"]) == (1, 2)


def test_ambiguous_double_cover_comments_stay_unverified():
    osd = _osd()
    # Turn the first lens segment (3-4) into a second plate with a cover
    # comment; there is now no unique cover-glass role.
    surfs = {s["index"]: s for s in osd["surfaces"]}
    surfs[3]["radius"] = float("inf")
    surfs[3]["comment"] = "CG front 2"
    surfs[4]["radius"] = float("inf")
    surfs[4]["comment"] = "cover 2 rear"
    info = M.cover_glass_element(osd)
    assert info["status"] == "UNVERIFIED"
    assert info["role"] == "ambiguous"


def _z(**over):
    base = {"cover_glass_mm": 0.17, "cover_glass_role": "cover_glass",
            "cover_glass_status": "VERIFIED", "cover_glass_evidence": "comments: CG front",
            "efl_mm": 50.0, "working_fno": 5.0, "rms_worst_um": 10.0,
            "mtf_at_req_T_worst": 0.2, "mtf_at_req_freq_lpmm": 50.0,
            "wavelengths_nm": [486.0, 587.0, 656.0], "field_type": "Angle",
            "field_max_abs": 10.0, "n_elements": 3, "distortion_pct": 0.1,
            "total_track_mm": 60.0, "max_diameter_mm": 50.0}
    base.update(over)
    return base


def _contract(**over):
    c = {"version": 1, "parameters": {
        "cover_glass_mm": {"value": 0.17, "unit": "mm", "source": "user_specified"},
        "efl_mm": {"value": 50.0, "unit": "mm", "source": "user_specified"},
        "f_number": {"value": 5.0, "unit": "", "source": "user_specified"},
        "mtf_min": {"value": 0.1, "unit": "", "source": "user_specified"},
        "mtf_freq_lp_mm": {"value": 50.0, "unit": "lp/mm", "source": "user_specified"},
        "wavelengths_nm": {"value": [486.0, 587.0, 656.0], "unit": "nm",
                           "source": "user_specified"},
    }, "acceptance": {"criteria": []}, "hard_constraints": []}
    c.update(over)
    return c


def test_measured_cover_glass_can_pass_contract():
    o = {"paraxial_metrics": {"efl_mm": 50.0, "working_fno": 5.0},
         "spot_metrics": {"per_field": [{"rms_um_poly": 10.0}]},
         "mtf_metrics": {"fft_mtf": {"worst_T": 0.2}},
         "distortion_metrics": {"max_pct": 0.1}}
    d = build_unified("a" * 64, _z(), o, contract=_contract())
    check = next(x for x in d["hard_constraints"]["checks"]
                 if x["key"] == "cover_glass_mm")
    assert check["status"] == "PASS"
    assert check["measured"] == 0.17


def test_unmeasured_cover_glass_is_unverified():
    o = {"paraxial_metrics": {"efl_mm": 50.0, "working_fno": 5.0},
         "spot_metrics": {"per_field": [{"rms_um_poly": 10.0}]},
         "mtf_metrics": {"fft_mtf": {"worst_T": 0.2}},
         "distortion_metrics": {"max_pct": 0.1}}
    d = build_unified("a" * 64, _z(cover_glass_mm=None), o, contract=_contract())
    check = next(x for x in d["hard_constraints"]["checks"]
                 if x["key"] == "cover_glass_mm")
    assert check["status"] == "UNVERIFIED"


def test_zemax_bundle_exposes_cover_glass_from_comments():
    z = zemax_from_bundle(SAMPLE, mtf_freq_lp_mm=20)
    assert z["cover_glass_mm"] == 0.17
    assert z["cover_glass_role"] == "cover_glass"
    assert z["cover_glass_status"] == "VERIFIED"
