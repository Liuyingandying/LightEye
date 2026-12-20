# -*- coding: utf-8 -*-
"""Regression: newly ingested analyses version must outrank an older seed version."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _metrics(path: Path):
    path.mkdir(parents=True, exist_ok=True)
    (path / "metrics.json").write_text(json.dumps({"efl_mm": 1.0}), encoding="utf-8")


def test_project_data_latest_prefers_newer_ingested_analysis(tmp_path):
    from app.project_data import ProjectDataAdapter
    proj = tmp_path / "Proj"
    _metrics(proj / "versions" / "20261217_213500_seed_mm")
    _metrics(proj / "analyses" / "20261217_214928_p34-final")
    project = SimpleNamespace(path=proj, project_id="Proj", name="Proj", kind="x")
    ws = SimpleNamespace(workspace=SimpleNamespace(name="W", path=tmp_path, projects=[project]),
                         projects=[project])
    adapter = ProjectDataAdapter(ws)
    dirs = adapter._version_dirs(project)
    assert [d.name for d in dirs] == [
        "20261217_213500_seed_mm", "20261217_214928_p34-final"]


def test_project_data_duplicate_name_prefers_analyses(tmp_path):
    from app.project_data import ProjectDataAdapter
    proj = tmp_path / "Proj"
    _metrics(proj / "versions" / "20261217_214928_same")
    _metrics(proj / "analyses" / "20261217_214928_same")
    project = SimpleNamespace(path=proj, project_id="Proj", name="Proj", kind="x")
    ws = SimpleNamespace(workspace=SimpleNamespace(name="W", path=tmp_path, projects=[project]),
                         projects=[project])
    dirs = ProjectDataAdapter(ws)._version_dirs(project)
    assert len(dirs) == 1 and dirs[0].parent.name == "analyses"
