"""P3-3 analysis_bundle tests — 数据隔离 / 完整性 / 失败路径。"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import analysis_bundle as AB  # noqa: E402


def _fake_zmx(p: Path, tag: str = "a") -> Path:
    p.write_text(f"VERS 231205\nMODE SEQ\nSURF 2\n  STOP\n{tag}\n", encoding="utf-8")
    return p


def _fake_agent_raw(p: Path, parsed: dict | None, ok: bool = True) -> Path:
    p.write_text(json.dumps({
        "task_id": "run_test", "status": "SUCCEEDED", "exit_code": 0,
        "usage": {"status": "reported", "inputTokens": 1, "outputTokens": 1},
        "cli_version": "0.17.1", "level": "L0_READ_ONLY", "mode": "plan",
        "deny_list": ["Bash", "Edit", "Write", "NotebookEdit", "Agent"],
        "prompt_sha256": "p" * 64,
        "raw_response": json.dumps(parsed or {}, ensure_ascii=False),
        "parsed": parsed, "parse_ok": ok,
    }, ensure_ascii=False), encoding="utf-8")
    return p


def _fake_ingest(vdir: Path, *, efl=2.0, rms=53.3, source_sha: str = "") -> Path:
    vdir.mkdir(parents=True)
    metrics = {
        "sha256": source_sha,
        "n_surfaces": 24, "n_elements": 9, "stop_surface": 21,
        "total_track_mm": 222.65, "spot_worst_rms_um": rms,
        "max_distortion_pct": 0.05, "max_astigmatism_mm": 10.7,
        "first_order": {"efl": efl, "working_fno": 55.1, "pmag": -100.0},
        "aperture": {"type": "ObjectSpaceNA", "value": 0.9},
        "zemax_version": "23.12.5.0", "captured_at": "2026-11-07T23:24:58",
    }
    (vdir / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
    (vdir / "analyses.json").write_text(json.dumps({"mtf": {"fields": [{"description": "0"}]}}),
                                        encoding="utf-8")
    return vdir


def _fake_ingest_for(src: Path, vdir: Path, **kw) -> Path:
    return _fake_ingest(vdir, source_sha=hashlib.sha256(src.read_bytes()).hexdigest(), **kw)


def _agent_parsed(**over) -> dict:
    base = {
        "schema_version": "oda.agent_analysis/1",
        "case_id": "t",
        "optical_system_summary": {"system_type": "显微物镜", "conjugate": "finite", "notes": "n"},
        "design_parameters": {"efl_mm": None, "f_number": None, "na": 0.9,
                              "magnification": -100, "surface_count": 24,
                              "element_count": 13, "stop_surface": 21,
                              "glass_materials": ["N-BK7"]},
        "potential_aberrations": [], "engineering_concerns": [],
        "recommended_analyses": ["MTF"], "optimization_directions": [],
        "assumptions": [], "unknowns": ["EFL"],
        "evidence_refs": [],
    }
    base.update(over)
    return base


def test_bundle_schema_and_separation(tmp_path):
    src = _fake_zmx(tmp_path / "src.zmx")
    fix = tmp_path / "fix.zmx"
    fix.write_bytes(src.read_bytes())
    raw = _fake_agent_raw(tmp_path / "agent.json", _agent_parsed())
    vdir = _fake_ingest_for(src, tmp_path / "ingest")
    b = AB.build_bundle(case_id="t", source_zmx=src, fixture_zmx=fix,
                        agent_raw=raw, zemax_version_dir=vdir)
    assert b["schema"] == "oda.analysis_bundle/1"
    for key in ("case_id", "source_zmx_sha256", "agent_analysis", "zemax_measurements",
                "comparison", "provenance", "cli_metadata", "zemax_metadata",
                "prompt_sha256", "acquisition_timestamp", "bundle_sha256"):
        assert key in b
    # 数据分离：agent 的 null 不会变成 zemax 数值
    assert b["agent_analysis"]["parsed"]["design_parameters"]["efl_mm"] is None
    assert b["zemax_measurements"]["first_order"]["efl_mm"] == 2.0
    # Agent 声称的性能数值不在 zemax 侧出现
    assert b["zemax_measurements"]["spot_worst_rms_um"] == 53.3


def test_hash_mismatch_rejected(tmp_path):
    src = _fake_zmx(tmp_path / "src.zmx", "a")
    fix = _fake_zmx(tmp_path / "fix.zmx", "b")
    raw = _fake_agent_raw(tmp_path / "agent.json", _agent_parsed())
    vdir = _fake_ingest_for(src, tmp_path / "ingest")
    with pytest.raises(ValueError, match="哈希不一致"):
        AB.build_bundle(case_id="t", source_zmx=src, fixture_zmx=fix,
                        agent_raw=raw, zemax_version_dir=vdir)


def test_agent_parse_failure_preserved_not_faked(tmp_path):
    src = _fake_zmx(tmp_path / "src.zmx")
    fix = tmp_path / "fix.zmx"
    fix.write_bytes(src.read_bytes())
    raw = _fake_agent_raw(tmp_path / "agent.json", None, ok=False)
    vdir = _fake_ingest_for(src, tmp_path / "ingest")
    b = AB.build_bundle(case_id="t", source_zmx=src, fixture_zmx=fix,
                        agent_raw=raw, zemax_version_dir=vdir)
    assert b["agent_analysis"]["parse_ok"] is False
    assert b["agent_analysis"]["parsed"] == {}
    # 解析失败不能伪造 Agent 结论；Zemax 数据仍独立存在
    assert b["zemax_measurements"]["spot_worst_rms_um"] == 53.3
    assert all(r["agent"] in (None, "N/A") or isinstance(r["agent"], str)
               for r in b["comparison"]["table"])


def test_b2_stale_analysis_source_mismatch(tmp_path):
    """B2: metrics.json from another model must not become a VALID bundle."""
    src = _fake_zmx(tmp_path / "src.zmx", "a")
    fix = tmp_path / "fix.zmx"
    fix.write_bytes(src.read_bytes())
    other = _fake_zmx(tmp_path / "other.zmx", "other")
    raw = _fake_agent_raw(tmp_path / "agent.json", _agent_parsed())
    vdir = _fake_ingest(tmp_path / "ingest",
                        source_sha=hashlib.sha256(other.read_bytes()).hexdigest())
    b = AB.build_bundle(case_id="t", source_zmx=src, fixture_zmx=fix,
                        agent_raw=raw, zemax_version_dir=vdir)
    assert b["status"] == "SOURCE_MISMATCH"
    assert b["valid"] is False
    assert b["comparison"]["table"] == []
    assert b["zemax_measurements"]["model_sha256"] != b["source_zmx_sha256"]


def test_b2_missing_analysis_hash_is_unverified(tmp_path):
    src = _fake_zmx(tmp_path / "src.zmx")
    fix = tmp_path / "fix.zmx"
    fix.write_bytes(src.read_bytes())
    raw = _fake_agent_raw(tmp_path / "agent.json", _agent_parsed())
    vdir = _fake_ingest(tmp_path / "ingest")   # no source_sha
    b = AB.build_bundle(case_id="t", source_zmx=src, fixture_zmx=fix,
                        agent_raw=raw, zemax_version_dir=vdir)
    assert b["status"] == "ZEMAX_UNVERIFIED"
    assert b["valid"] is False


def test_zemax_missing_metrics_fails_honestly(tmp_path):
    src = _fake_zmx(tmp_path / "src.zmx")
    fix = tmp_path / "fix.zmx"
    fix.write_bytes(src.read_bytes())
    raw = _fake_agent_raw(tmp_path / "agent.json", _agent_parsed())
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(FileNotFoundError):
        AB.build_bundle(case_id="t", source_zmx=src, fixture_zmx=fix,
                        agent_raw=raw, zemax_version_dir=empty)


def test_comparison_records_diff_and_match(tmp_path):
    src = _fake_zmx(tmp_path / "src.zmx")
    fix = tmp_path / "fix.zmx"
    fix.write_bytes(src.read_bytes())
    raw = _fake_agent_raw(tmp_path / "agent.json", _agent_parsed())
    vdir = _fake_ingest_for(src, tmp_path / "ingest")
    b = AB.build_bundle(case_id="t", source_zmx=src, fixture_zmx=fix,
                        agent_raw=raw, zemax_version_dir=vdir)
    rows = {r["item"]: r for r in b["comparison"]["table"]}
    assert rows["镜头结构（面数）"]["verdict"] == "match"
    assert rows["镜片数"]["verdict"] == "differs"        # 13 vs 9 保留差异
    assert rows["光阑面"]["verdict"] == "match"
    assert rows["NA"]["verdict"] == "match"
    assert rows["EFL"]["verdict"] == "agent_null"
    assert rows["RMS Spot"]["verdict"] == "agent_abstained"


def test_bundle_roundtrip_and_sha(tmp_path):
    src = _fake_zmx(tmp_path / "src.zmx")
    fix = tmp_path / "fix.zmx"
    fix.write_bytes(src.read_bytes())
    raw = _fake_agent_raw(tmp_path / "agent.json", _agent_parsed())
    vdir = _fake_ingest_for(src, tmp_path / "ingest")
    b = AB.build_bundle(case_id="t", source_zmx=src, fixture_zmx=fix,
                        agent_raw=raw, zemax_version_dir=vdir)
    path = AB.save_bundle(b, tmp_path / "proj")
    assert path.exists()
    loaded = AB.load_bundles(tmp_path / "proj")
    assert len(loaded) == 1
    assert loaded[0]["bundle_sha256"] == b["bundle_sha256"]
    # 归档哈希自洽
    blob = {k: v for k, v in loaded[0].items() if k != "bundle_sha256"}
    calc = hashlib.sha256(json.dumps(blob, ensure_ascii=False, sort_keys=True)
                          .encode("utf-8")).hexdigest()
    assert calc == loaded[0]["bundle_sha256"]


def test_agent_fabricated_numbers_do_not_become_zemax(tmp_path):
    """Agent 若声称 EFL/MTF，也只能出现在 agent 侧；zemax 侧不受影响。"""
    src = _fake_zmx(tmp_path / "src.zmx")
    fix = tmp_path / "fix.zmx"
    fix.write_bytes(src.read_bytes())
    fake = _agent_parsed()
    fake["design_parameters"]["efl_mm"] = 2.0          # agent 声称
    fake["design_parameters"]["mtf"] = 0.9             # 非法字段（应保留在 agent 侧）
    raw = _fake_agent_raw(tmp_path / "agent.json", fake)
    vdir = _fake_ingest_for(src, tmp_path / "ingest", efl=2.5)  # zemax 不同值
    b = AB.build_bundle(case_id="t", source_zmx=src, fixture_zmx=fix,
                        agent_raw=raw, zemax_version_dir=vdir)
    assert b["agent_analysis"]["parsed"]["design_parameters"]["efl_mm"] == 2.0
    assert b["zemax_measurements"]["first_order"]["efl_mm"] == 2.5
    assert b["zemax_measurements"]["spot_worst_rms_um"] == 53.3   # 未被污染
