# -*- coding: utf-8 -*-
"""W1 静态集成检查：UI/桥接/模块存在性与旧缺陷清理。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _read(p: str) -> str:
    return (ROOT / p).read_text(encoding="utf-8", errors="replace")


def test_modules_importable():
    import app.candidate_manager  # noqa: F401
    import app.evaluation_service  # noqa: F401
    import app.initial_design  # noqa: F401
    import app.provider  # noqa: F401
    import app.optimization_supervisor  # noqa: F401


def test_bridge_exposes_w1_slots():
    s = _read("app/bridge.py")
    for name in ("getProviderInfo", "saveProvider", "getAgentCapabilities",
                 "getCandidates", "createInitialCandidate", "acceptCandidate",
                 "rejectCandidate", "rollbackCandidate",
                 "startCandidateEvaluation", "getSupervisorState"):
        assert name in s


def test_ui_candidate_and_evaluation_panels():
    s = _read("resources/ui/assets/app.js")
    assert "candidateManagerHTML" in s
    assert "evaluationPanelHTML" in s
    assert "SYNTH" not in s.split("function timelineHTML")[1].split("function filteredCands")[0]
    assert "createInitialCandidate" in s
    assert "supervisorPanelHTML" in s


def test_data_js_removed_and_not_referenced():
    assert not (ROOT / "resources/ui/assets/data.js").exists()
    assert "assets/data.js" not in _read("resources/ui/index.html")
    assert "ODA_DATA" not in _read("resources/ui/index.html")


def test_agent_dialog_modes_from_backend():
    s = _read("app/dialogs/agent_runs_dialog.py")
    assert 'self.cmb_mode.addItem("plan（L0 只读）", "plan")' in s
    assert "edit" not in s.split("self.cmb_mode")[1].split("setCurrentIndex")[0]


def test_library_payload_helper():
    from app import initial_design
    cases = initial_design.available_cases()
    assert len(cases) >= 1
    assert all("available" in c and "model_hash" in c for c in cases)
