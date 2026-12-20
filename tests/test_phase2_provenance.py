# -*- coding: utf-8 -*-
"""Phase 2 A2: analysis provenance sidecar and SOURCE_MISMATCH gating."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import analysis_bundle as AB  # noqa: E402


def _zmx(p: Path, tag: str = "a") -> Path:
    p.write_text(f"VERS 231205\nMODE SEQ\nSURF 2\n{tag}\n", encoding="utf-8")
    return p


def _bundle(tmp_path: Path, model: Path, *, sha: str | None = None,
            provenance: dict | None = None) -> Path:
    b = tmp_path / "ver"
    b.mkdir(parents=True)
    (b / "metrics.json").write_text(json.dumps({
        "sha256": hashlib.sha256(model.read_bytes()).hexdigest() if sha is None else sha,
        "n_surfaces": 2, "n_elements": 1,
    }), encoding="utf-8")
    (b / "analyses.json").write_text("{}", encoding="utf-8")
    (b / "osd.json").write_text(json.dumps({"surfaces": [], "elements": []}),
                                encoding="utf-8")
    if provenance is not None:
        (b / "provenance.json").write_text(json.dumps(provenance), encoding="utf-8")
    return b


def test_audit_valid_mismatch_and_unverified(tmp_path):
    model = _zmx(tmp_path / "model.zmx")
    valid = _bundle(tmp_path / "v", model)
    a = AB.audit_analysis_source(valid, model)
    assert a["status"] == "VALID" and a["usable_for_current_model"] is True

    mism = _bundle(tmp_path / "m", model, sha="0" * 64)
    b = AB.audit_analysis_source(mism, model)
    assert b["status"] == "SOURCE_MISMATCH"
    assert b["usable_for_current_model"] is False

    unk = _bundle(tmp_path / "u", model, sha="")
    c = AB.audit_analysis_source(unk, model)
    assert c["status"] == "UNVERIFIED"


def test_explicit_provenance_mismatch_overrides_matching_hash(tmp_path):
    model = _zmx(tmp_path / "model.zmx")
    b = _bundle(tmp_path / "v", model,
                provenance={"status": "SOURCE_MISMATCH",
                            "reason": "metrics belong to an older model"})
    a = AB.audit_analysis_source(b, model)
    assert a["status"] == "SOURCE_MISMATCH"
    assert a["provenance"]["reason"].startswith("metrics belong")


def test_bundle_never_becomes_valid_from_mismatch_sidecar(tmp_path):
    src = _zmx(tmp_path / "src.zmx")
    fix = tmp_path / "fix.zmx"
    fix.write_bytes(src.read_bytes())
    vdir = _bundle(tmp_path / "v", src,
                   provenance={"status": "SOURCE_MISMATCH",
                               "reason": "historical metrics"})
    b = AB.build_bundle(case_id="t", source_zmx=src, fixture_zmx=fix,
                        agent_raw=None, zemax_version_dir=vdir)
    assert b["status"] == "SOURCE_MISMATCH"
    assert b["valid"] is False
    assert b["provenance"]["analysis_provenance"]["status"] == "SOURCE_MISMATCH"
