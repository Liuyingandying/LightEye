"""Design Contract v2 (oda.requirement/2) — schema, migration, persistence."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import design_contract as DC  # noqa: E402
from app import requirement as R1  # noqa: E402


def test_empty_contract_schema_and_modes():
    c = DC.empty_contract()
    assert c["schema"] == "oda.requirement/2"
    assert c["mode"] == "guided"
    assert set(DC.MODES) == {"guided", "assignment", "learning", "expert"}
    assert set(DC.SOURCES) == {
        "user_specified", "derived", "assumed", "suggested", "measured", "unknown"}


def test_normalize_coerces_and_keeps_unknown_keys_out():
    raw = {"mode": "bogus", "version": "5", "parameters": {
        "efl_mm": {"value": 50, "unit": "mm", "source": "user_specified"},
        "bad": {"value": 1, "source": "hacker"},
        "plain": 12,
    }}
    c = DC.normalize(raw)
    assert c["mode"] == "guided"          # bogus mode rejected
    assert c["version"] == 5
    assert c["parameters"]["efl_mm"]["value"] == 50
    assert c["parameters"]["bad"]["source"] == "unknown"   # bad source -> unknown
    assert c["parameters"]["plain"]["value"] == 12


def test_v1_migration_is_lossless(tmp_path):
    v1 = R1.empty_requirement()
    v1["raw_input"] = "设计一个 50 mm F/5 成像物镜，全视场 20°"
    v1["structured"] = {
        "efl_mm": {"value": 50, "unit": "mm", "state": "confirmed"},
        "f_number": {"value": 5, "unit": "", "state": "extracted"},
        "wavelengths_nm": {"value": [486.1, 587.6, 656.3], "unit": "nm", "state": "extracted"},
    }
    v1["hard_constraints"] = [{"key": "text", "label": "硬约束", "value": "不得使用非球面"}]
    v1["assumptions"] = [{"key": "text", "label": "假设", "value": "默认可见光"}]
    v1["pending"] = ["mtf_freq_lp_mm"]
    v1["history"] = [{"time": "2026-11-07T10:00:00", "action": "manual", "summary": "初始需求"}]
    R1.save_requirement(tmp_path, v1)
    original_on_disk = json.loads((tmp_path / "requirement.json").read_text(encoding="utf-8"))

    c = DC.load_contract(tmp_path)
    assert c is not None
    assert c["schema"] == "oda.requirement/2"
    # nothing lost
    assert c["raw_inputs"][0]["text"] == v1["raw_input"]
    assert c["hard_constraints"] == v1["hard_constraints"]
    assert c["assumptions"][0]["value"] == "默认可见光"
    assert [p["key"] for p in c["pending"]] == ["mtf_freq_lp_mm"]
    assert c["history"][0]["summary"] == "初始需求"
    assert c["version"] == original_on_disk["version"]
    assert c["legacy_v1"]["raw_input"] == v1["raw_input"]
    # extracted-from-user-text values become user_specified
    assert c["parameters"]["efl_mm"]["source"] == "user_specified"
    assert c["parameters"]["efl_mm"]["confirmed"] is True
    # derived v1-compat view still works for the adapter
    assert c["structured"]["efl_mm"]["value"] == 50
    targets = DC.structured_to_targets(c["structured"])
    assert targets == {}  # no perf targets stated -> no invented targets


def test_first_v2_save_backs_up_v1_file(tmp_path):
    v1 = R1.empty_requirement()
    v1["raw_input"] = "旧需求"
    v1["structured"] = {"efl_mm": {"value": 25, "unit": "mm", "state": "confirmed"}}
    R1.save_requirement(tmp_path, v1)
    c = DC.load_contract(tmp_path)
    DC.save_contract(tmp_path, c, "update", "升级为 v2")
    assert (tmp_path / "requirement.v1.bak.json").exists()
    bak = json.loads((tmp_path / "requirement.v1.bak.json").read_text(encoding="utf-8"))
    assert bak["schema"] == "oda.requirement/1"
    now = json.loads((tmp_path / "requirement.json").read_text(encoding="utf-8"))
    assert now["schema"] == "oda.requirement/2"


def test_rev_authority_and_history(tmp_path):
    c = DC.empty_contract()
    c["raw_inputs"] = [{"text": "x", "time": "t", "origin": "rules"}]
    c["parameters"] = {"efl_mm": DC.new_cell(50, "mm")}
    s1 = DC.save_contract(tmp_path, c, "parse", "第一次")
    s2 = DC.save_contract(tmp_path, s1, "answer", "第二次")
    assert s2["version"] == s1["version"] + 1 == 2
    assert [h["summary"] for h in s2["history"]][-2:] == ["第一次", "第二次"]
    # server-side authority: writing an older rev still bumps
    s3 = DC.save_contract(tmp_path, dict(c), "update", "第三次")
    assert s3["version"] == 3
    # set_rev stamped
    assert all(cell["set_rev"] for cell in s3["parameters"].values())


def test_load_missing_or_empty_is_none(tmp_path):
    assert DC.load_contract(tmp_path) is None
    (tmp_path / "requirement.json").write_text("{}", encoding="utf-8")
    assert DC.load_contract(tmp_path) is None
    (tmp_path / "requirement.json").write_text("not json", encoding="utf-8")
    assert DC.load_contract(tmp_path) is None


def test_mode_switch_only_changes_mode():
    c = DC.empty_contract()
    c["parameters"] = {"na": DC.new_cell(0.9, "", "user_specified", confirmed=True)}
    c2 = DC.normalize(DC_mimic_set_mode(c, "expert"))
    assert c2["mode"] == "expert"
    assert c2["parameters"]["na"]["source"] == "user_specified"   # untouched
    assert c2["parameters"]["na"]["value"] == 0.9


def DC_mimic_set_mode(c, mode):
    import copy
    c = copy.deepcopy(c)
    c["mode"] = mode
    return c


def test_param_sources_roundtrip():
    c = DC.empty_contract()
    for key, src in [("efl_mm", "user_specified"), ("na", "assumed"),
                     ("f_number", "derived"), ("epd_mm", "measured"),
                     ("magnification", "suggested")]:
        c["parameters"][key] = DC.new_cell(1, "", src)
    view = DC.params_view(c)
    assert view["na"]["source"] == "assumed"
    assert view["epd_mm"]["source"] == "measured"
