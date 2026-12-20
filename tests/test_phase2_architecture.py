# -*- coding: utf-8 -*-
"""Phase 2 C/D/E: single authorities and build-source guard."""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import build  # noqa: E402
from app import agent_gateway, copilot, process_tree  # noqa: E402
from app import design_contract as DC  # noqa: E402
from app import requirement as R1  # noqa: E402


def test_process_tree_has_no_gateway_reverse_dependency():
    assert process_tree.kill_process_tree.__module__ == "app.process_tree"
    assert agent_gateway.kill_process_tree is process_tree.kill_process_tree
    # The ingest cancellation path imports only the neutral helper; importing
    # the gateway for process killing would be a reverse dependency.
    src = Path(copilot.__file__).read_text(encoding="utf-8")
    assert "from .agent_gateway import kill_process_tree" not in src
    assert "from .process_tree import kill_process_tree" in src


def test_legacy_requirement_delegates_targets_to_contract():
    structured = {"mtf_min": {"value": 0.2}, "mtf_freq_lp_mm": {"value": 50}}
    assert DC.structured_to_targets(structured) == R1.structured_to_targets(structured)
    assert "Legacy" in (R1.__doc__ or "")


def test_build_sources_must_be_in_repository(tmp_path):
    build._require_in_repo(ROOT / "main.py", "entry")
    outside = tmp_path / "outside.py"
    outside.write_text("x", encoding="utf-8")
    with pytest.raises(SystemExit, match="this repository"):
        build._require_in_repo(outside, "entry")


def test_copy_resources_never_overwrites_in_repo_sample():
    sample = ROOT / "resources" / "sample_data" / "cooke_triplet" / "project.json"
    before = hashlib.sha256(sample.read_bytes()).hexdigest()
    build.copy_resources()
    after = hashlib.sha256(sample.read_bytes()).hexdigest()
    assert after == before


def test_build_manifest_lists_commit_and_key_resources():
    manifest = build.write_build_manifest()
    assert manifest["schema"] == "oda.build_source/1"
    assert manifest["entrypoint"] == "main.py"
    assert manifest["app_version"] == build.app_version()
    assert "resources/copilot/core/osd.py" in manifest["resources"]
    assert manifest["dependencies"]["PySide6"]
    assert "no external overwrite" in manifest["policy"]
