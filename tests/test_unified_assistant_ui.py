"""Offline regressions for the production unified-assistant JavaScript.

Only Node's standard library is required.  The companion runner evaluates the
real app.js in a fresh VM with a deliberately small document/sessionStorage stub;
it never imports the Python backend, starts a browser, or calls a model.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RUNNER = Path(__file__).with_name("unified_assistant_ui.cjs")
APP_JS = ROOT / "resources" / "ui" / "assets" / "app.js"
NODE = shutil.which("node")

CASES = (
    "historical_mode_guided",
    "historical_mode_assignment",
    "historical_mode_learning",
    "historical_mode_expert",
    "thread_keeps_original_brief_without_audit_messages",
    "analysis_distinguishes_measured_distortion_from_missing_field_curvature",
    "draft_survives_page_changes",
    "home_start_retains_unparsed_draft_with_existing_contract",
    "home_start_retains_empty_draft_with_existing_contract",
    "empty_draft_survives_reload",
    "drafts_are_project_and_workspace_scoped",
    "draft_storage_failure_is_nonfatal",
    "answer_and_manual_drafts_survive_reload",
    "canonical_save_refreshes_parameters_sources_assumptions_and_revision",
    *(f"mutation_{method}_requires_saved_confirmation" for method in (
        "parse", "applyAi", "answer", "setCells", "resumeQuestions", "save"
    )),
    "readonly_old_response_cannot_roll_back_contract",
    "latest_question_response_wins",
    "question_refresh_retries_after_revision_changes",
    "question_refresh_retry_failure_stops_loading",
    "generate_contract_serializes_validation_and_save",
    "resume_questions_serializes_save_and_refresh",
    "generate_contract_failures_preserve_drafts_and_unlock",
    "resume_questions_failures_preserve_drafts_and_unlock",
    "failed_answer_save_preserves_drafts_and_unlocks",
    "suggestion_button_requires_an_actual_suggestion_value",
    "question_explanation_precedes_legacy_why",
    "answer_number",
    "answer_zero",
    "answer_choice",
    "answer_text",
    "answer_assumed",
    "answer_skip",
    "empty_or_invalid_answer_does_not_submit_zero",
    "manual_save_submits_only_edited_fields",
    "manual_save_without_edits_does_not_write",
    "manual_reverted_field_keeps_its_original_provenance",
    "failed_manual_save_keeps_the_draft",
    "completion_summary_shows_assumptions_without_opening_manual",
    "stale_pending_replaced_by_service_projection",
    "answer_refreshes_next_question_and_pending",
    "answer_final_question_shows_completion_not_phantom_pending",
    "completion_adopt_assumptions_keeps_assumed_origin",
    "completion_keep_assumptions_needs_no_write",
    "completion_return_confirms_resumes_deferred",
    "completion_return_confirm_focuses_brief_when_finished",
)


@pytest.mark.skipif(NODE is None, reason="Offline UI regressions require Node.js")
@pytest.mark.parametrize("case", CASES)
def test_unified_assistant_ui(case: str) -> None:
    result = subprocess.run(
        [NODE, str(RUNNER), str(APP_JS), case],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    assert result.returncode == 0 and f"PASS {case}\n" in result.stdout, (
        f"Production app.js UI regression did not complete successfully: {case}\n"
        f"{result.stdout}\n{result.stderr}"
    )
