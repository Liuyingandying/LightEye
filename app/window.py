"""Main desktop window: Assistant-first shell around a generic project workbench."""
from __future__ import annotations

import base64
import json
import logging
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QByteArray, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QAction, QCloseEvent, QDesktopServices, QIcon, QKeySequence
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEngineScript, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QInputDialog,
    QMainWindow, QMessageBox, QStackedWidget,
)

from . import config, optical_engines, theme
from . import ai_client
from . import contract_service
from . import design_contract as design_contract_store
from . import requirement as requirement_store
from .bridge import DesktopBridge
from .copilot import CopilotEnvironment, CopilotIngestRunner, copy_ingest_output
from .acquisition_service import ZemaxAcquisition
from .analysis_backfill import AnalysisBackfillService
from .agent_gateway import GatewayAgent, LEVEL_L0_READ_ONLY, LEVEL_L1_ASSET_PROTECTED
from .harness_service import HarnessService
from .provider_store import ProviderStore
from .provider import OdaProvider, provider_from_settings, credential_ref_for
from .zcode_adapter import MODEL_CAPABILITY_PRESETS
from .dialogs.about_dialog import AboutDialog
from .dialogs.agent_runs_dialog import AgentRunsDialog
from .dialogs.diagnostics_dialog import DiagnosticsDialog
from .dialogs.logs_dialog import LogsDialog
from .dialogs.settings_dialog import SettingsDialog
from .dialogs.tasks_dialog import TasksDialog
from .dialogs.workspace_dialog import WorkspaceDialog
from .i18n import tr
from .project_data import ProjectDataAdapter
from .settings import SettingsStore
from .status import StatusService, TaskManager
from .widgets.status_bar import AppStatusBar
from .workspace import WorkspaceError, WorkspaceManager

log = logging.getLogger(__name__)

PAGES = ["chat", "home", "assistant", "review", "knowledge", "analysis", "iteration"]
PAGE_META = {
    "chat": {"crumb": "对话工作台"},
    "home": {"crumb": "Home"},
    "assistant": {"crumb": "Design Assistant"},
    "review": {"crumb": "Requirement Review"},
    "knowledge": {"crumb": "Knowledge Base"},
    "analysis": {"crumb": "Imaging Analysis"},
    "iteration": {"crumb": "Design Iteration"},
}


class MainWindow(QMainWindow):
    fullPayloadReady = Signal(object)

    def __init__(self, settings: SettingsStore, workspace: WorkspaceManager,
                 status: StatusService, tasks: TaskManager, font_family: str):
        super().__init__()
        self.settings = settings
        self.workspace = workspace
        self.status = status
        self.tasks = tasks
        self.font_family = font_family
        self.adapter = ProjectDataAdapter(workspace)
        self.copilot_env = CopilotEnvironment(settings)
        self.ingest_runner: CopilotIngestRunner | None = None
        self.agent_gateway = GatewayAgent(parent=self)   # P3-1：真实 CLI 网关
        self.acquisition = ZemaxAcquisition(settings, self.copilot_env, self)
        self._last_bundle = ""
        self._acq_finished_at = ""
        self._acq_task_id = ""
        self.acquisition.stateChanged.connect(self._on_acquisition_state)
        self.acquisition.progress.connect(
            lambda msg: self.statusBar().showMessage(str(msg)[:160], 4000))
        self.acquisition.bundleCreated.connect(self._on_bundle_created)
        self.acquisition.finished.connect(self._on_acquisition_finished)

        self._web: QWebEngineView | None = None
        self._web_ready = False
        self._web_started = False
        self._payload: dict = {}
        self._payload_is_lite = False
        self._full_payload: dict | None = None
        self._full_payload_id = ""
        self._full_payload_loading = False
        self._payload_gen = 0
        self._full_payload_lock = threading.Lock()
        self._full_payload_cache: dict[str, tuple[float, dict]] = {}
        self._reload_keep_hash = False
        self._last_page = settings.get("general.last_page") or "home"
        self._workspace_opened_once = False
        self._current_project_id = ""
        self._auto_services: dict[str, object] = {}
        self.provider_store = ProviderStore(self.settings)
        self.harness_service = HarnessService(self.settings, self.copilot_env,
                                              parent=self)
        self.analysis_backfill = AnalysisBackfillService(self.copilot_env, self)
        self.analysis_backfill.progress.connect(
            lambda msg: self.statusBar().showMessage(str(msg)[:160], 4000))
        self.analysis_backfill.finished.connect(self._on_analysis_backfill_finished)

        self.setWindowTitle(config.app_title())
        self.setWindowIcon(QIcon(str(config.RESOURCE_DIR / "icon.ico")))
        self.setMinimumSize(1024, 700)
        self.resize(*config.DEFAULT_WINDOW)

        self.bridge = DesktopBridge(self)
        self.bridge.set_services(self)
        self.channel = QWebChannel(self)
        self.channel.registerObject("bridge", self.bridge)
        self.harness_service.stateChanged.connect(self._on_harness_state_changed)
        self.harness_service.logLine.connect(
            lambda tid, stream, line: self.bridge.harnessLog.emit(
                str(tid), f"[{stream}] {line}"))

        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        self.app_status = AppStatusBar(config.APP_VERSION, self)
        self.setStatusBar(self.app_status)
        self.app_status.workspaceClicked.connect(self.open_workspace_manager)
        self.app_status.projectClicked.connect(self.open_workspace_manager)
        self.app_status.zemaxClicked.connect(self.open_diagnostics)
        self.app_status.aiClicked.connect(lambda: self.open_settings(initial_index=3))
        self.app_status.taskClicked.connect(self.open_tasks)

        self._connect_bridge()
        self._build_menus()
        self._apply_theme()
        self._restore_window()
        self.status.changed.connect(self._refresh_status)
        self.status.enginesChanged.connect(self._refresh_engine_context)
        self.tasks.changed.connect(self._refresh_status)
        self._refresh_status()
        self.fullPayloadReady.connect(self._on_full_payload_ready)
        self._load_content()
        QTimer.singleShot(300, self._maybe_open_workspace_on_start)
        QTimer.singleShot(1200, self._warm_background_caches)

    def _warm_background_caches(self):
        """Warm CLI/provider caches off the UI thread so task start is instant."""
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return

        def _work():
            try:
                self.harness_service._resolve_cli_spec()
            except Exception:
                pass
            try:
                self.harness_service._active_provider()
            except Exception:
                pass

        threading.Thread(target=_work, name="oda-warm-caches", daemon=True).start()

    # ------------------------------------------------------------------ #
    # payload / context
    # ------------------------------------------------------------------ #
    def _current_project(self):
        return self.workspace.current_project()

    def _resolved_theme(self) -> str:
        return theme.resolve_theme(self.settings.get("general.theme", "light"))

    def _recent_projects(self, limit: int = 6) -> list[dict]:
        ws = self.workspace.workspace
        if not ws:
            return []
        items = sorted(ws.projects, key=lambda p: (p.updated_at or "", p.name), reverse=True)
        return [{
            "id": p.project_id,
            "name": p.name,
            "kind": p.kind or "",
            "status": p.status,
            "updated_at": p.updated_at or "",
            "version_label": p.version_label or "",
            "ready": p.is_ready,
        } for p in items[:limit]]

    def _project_meta(self) -> str:
        p = self._current_project()
        if not p:
            return "未选择项目"
        parts = [p.kind or "设计项目"]
        if p.versions:
            latest = p.versions[-1]
            parts.append(latest.get("label") or latest["version_id"])
            m = ((self._payload or {}).get("data") or {}).get("optimized", {}).get("metrics", {})
            if m.get("n_surfaces"):
                parts.append(f"{m['n_surfaces']} surfaces")
            if m.get("n_elements"):
                parts.append(f"{m['n_elements']} elements")
        return " · ".join(parts)

    def _context(self) -> dict:
        project = self._current_project()
        ws = self.workspace.workspace
        pr = (self._payload or {}).get("project") or {}
        return {
            "app": {"name": config.APP_NAME, "version": config.APP_VERSION, "build": config.APP_BUILD},
            "theme": self._resolved_theme(),
            "start_page": self._start_page(),
            "workspace": {
                "name": ws.name if ws else "",
                "path": str(ws.path) if ws else "",
            },
            "project": {
                "id": project.project_id if project else "",
                "name": project.name if project else "",
                "kind": project.kind if project else "",
                "status": pr.get("status", "none"),
                "path": str(project.path) if project else "",
                "version_label": pr.get("version_label", ""),
                "version_id": pr.get("version_id", ""),
                "ready": bool((self._payload or {}).get("data")),
                "meta": self._project_meta(),
            },
            "recent_projects": self._recent_projects(),
            "workspace_projects": self._recent_projects(limit=None),
            "availability": (self._payload or {}).get("availability", {}),
            "engines": self.status.engine_snapshot(),
            "copilot": self.copilot_env.availability(),
            "ai": self._ai_context(),
        }

    def _ai_context(self) -> dict:
        """AI provider state for the workbench. Never includes the API key."""
        provider = self.settings.get("ai.provider", "none") or "none"
        model = self.settings.get("ai.model", "")
        endpoint = self.settings.get("ai.endpoint", "")
        configured = provider not in ("", "none")
        key_present = bool(self.settings.get_api_key())
        if not configured or not key_present:
            state = "unconfigured"
        else:
            state = "configured"
        return {
            "state": state,
            "provider": provider,
            "model": model,
            "endpoint": endpoint,
        }

    # ------------------------------------------------------------------ #
    # requirement / AI / iteration services (invoked via the bridge)
    # ------------------------------------------------------------------ #
    def save_requirement(self, payload_json: str) -> tuple[bool, str]:
        """Legacy v1-shaped save — routed through Design Contract v2 so the
        store keeps a single schema and a single writer."""
        project = self._current_project()
        if not project:
            return False, "没有当前项目"
        try:
            payload = json.loads(payload_json or "{}")
        except ValueError:
            return False, "需求 JSON 无效"
        if not str(payload.get("raw_input", "")).strip() and not payload.get("structured"):
            return False, "需求内容为空"
        try:
            payload = dict(payload)
            payload.setdefault("schema", requirement_store.SCHEMA)
            contract = design_contract_store.migrate_v1(payload)
            if contract is None:
                return False, "需求内容为空"
            saved = design_contract_store.save_contract(
                project.path, contract, payload.get("history_action") or "update",
                payload.get("history_summary") or "")
        except Exception:
            log.exception("Failed to save requirement")
            return False, "写入 requirement.json 失败"
        try:
            self._payload = self.adapter.payload_for(project)
        except Exception:
            log.exception("Failed to refresh payload after requirement save")
        return True, f"需求已保存 · REV {saved.get('version', 0)}"

    # ------------------------------------------------------------------ #
    # W1: Provider / Agent / Candidate / Evaluation
    # ------------------------------------------------------------------ #
    def _candidate_manager(self):
        project = self._current_project()
        if not project:
            return None
        from .candidate_manager import CandidateManager
        return CandidateManager(project.path)

    def provider_info(self) -> dict:
        provider = provider_from_settings(self.settings)
        key_present = bool(self.settings.get_api_key())
        caps = {}
        if provider:
            caps = MODEL_CAPABILITY_PRESETS.get(
                f"{provider.provider_id}/{provider.model_id}", {})
        return {
            "ok": True,
            "configured": provider is not None,
            "provider_id": provider.provider_id if provider else "none",
            "model_id": provider.model_id if provider else "",
            "base_url": provider.base_url if provider else "",
            "protocol": provider.protocol if provider else "",
            "credential_ref": credential_ref_for(self.settings),
            "key_present": key_present,
            "capabilities": caps,
            "source": "app/provider.py + SettingsStore secure key",
        }

    def save_provider_json(self, payload_json: str) -> dict:
        try:
            payload = json.loads(payload_json or "{}")
            provider = OdaProvider(
                provider_id=str(payload.get("provider_id") or "").strip(),
                protocol=str(payload.get("protocol") or "openai-chat-completions"),
                base_url=str(payload.get("base_url") or "").strip().rstrip("/"),
                model_id=str(payload.get("model_id") or "").strip(),
                credential_ref=credential_ref_for(self.settings),
            )
            problems = provider.validate()
            if problems:
                return {"ok": False, "error": "；".join(problems)}
            self.settings.set("ai.provider", provider.provider_id)
            self.settings.set("ai.model", provider.model_id)
            self.settings.set("ai.endpoint", provider.base_url)
            key = str(payload.get("api_key") or "").strip()
            if key and not self.settings.set_api_key(key):
                return {"ok": False, "error": "密钥写入安全存储失败"}
            self.settings.save()
            self.bridge.set_context(self._context())
            return {"ok": True, "provider": self.provider_info()}
        except Exception as exc:  # noqa: BLE001
            log.exception("save provider failed")
            return {"ok": False, "error": str(exc)[:300]}

    def agent_capabilities(self) -> dict:
        return {
            "levels": [
                {"id": LEVEL_L0_READ_ONLY, "label": "L0 只读",
                 "modes": ["plan"], "available": True},
                {"id": LEVEL_L1_ASSET_PROTECTED, "label": "资产保护写入",
                 "modes": ["edit"], "available": False,
                 "reason": "需要显式 isolation_attestation，UI 尚未提供"},
            ],
            "default_level": LEVEL_L0_READ_ONLY,
            "default_mode": "plan",
            "resume": False,
            "events": "log-lines",
            "provider": self.provider_info(),
        }

    def supervisor_state(self) -> dict:
        project = self._current_project()
        if not project:
            return {"runs": [], "candidates": [], "read_only": True,
                    "new_optimization": False}
        from .supervisor_readonly import supervisor_state
        return supervisor_state(project.path)

    def candidates_payload(self) -> dict:
        mgr = self._candidate_manager()
        if mgr is None:
            return {"ok": True, "project": None, "candidates": [], "best": None}
        project = self._current_project()
        contract = design_contract_store.load_contract(project.path) if project else None
        sha = design_contract_store.contract_sha256(contract) if contract else ""
        best = mgr.best_audited(sha)
        return {"ok": True,
                "project": project.project_id if project else None,
                "candidates": mgr.list_audited(sha),
                "best": (best.get("candidate_id")
                         if best and best.get("verification_status") == "VERIFIED" else None),
                "legacy_candidate_audit": mgr.audit(sha)}

    def legacy_candidate_audit(self) -> dict:
        mgr = self._candidate_manager()
        if mgr is None:
            return {"ok": False, "error": "没有当前项目"}
        project = self._current_project()
        contract = design_contract_store.load_contract(project.path) if project else None
        sha = design_contract_store.contract_sha256(contract) if contract else ""
        return {"ok": True, "audit": mgr.audit(sha)}

    def migrate_legacy_candidates(self, apply: bool = False,
                                  confirm: bool = False) -> dict:
        mgr = self._candidate_manager()
        if mgr is None:
            return {"ok": False, "error": "没有当前项目"}
        project = self._current_project()
        contract = design_contract_store.load_contract(project.path) if project else None
        sha = design_contract_store.contract_sha256(contract) if contract else ""
        try:
            result = mgr.migrate_legacy_acceptances(
                apply=bool(apply), confirm=bool(confirm),
                current_contract_sha256=sha)
            self._payload = self.adapter.payload_for(project)
            return {"ok": True, "migration": result}
        except Exception as exc:  # noqa: BLE001
            log.warning("legacy candidate migration failed: %s", exc)
            return {"ok": False, "error": str(exc)[:300]}

    def create_initial_candidate(self, case_id: str) -> dict:
        project = self._current_project()
        if not project:
            return {"ok": False, "error": "没有当前项目"}
        try:
            from . import initial_design
            contract = design_contract_store.load_contract(project.path)
            rec = initial_design.create_initial_candidate(
                project.path, case_id, contract=contract)
            self._payload = self.adapter.payload_for(project)
            return {"ok": True, "candidate": rec}
        except Exception as exc:  # noqa: BLE001
            log.exception("create initial candidate failed")
            return {"ok": False, "error": str(exc)[:300]}

    def accept_candidate(self, candidate_id: str) -> bool:
        mgr = self._candidate_manager()
        if not mgr:
            return False
        try:
            project = self._current_project()
            contract = design_contract_store.load_contract(project.path) if project else None
            mgr.accept(
                candidate_id,
                current_contract_sha256=design_contract_store.contract_sha256(contract)
                if contract else "")
            self._payload = self.adapter.payload_for(self._current_project())
            return True
        except Exception as exc:
            log.warning("accept candidate failed: %s", exc)
            return False

    def reject_candidate(self, candidate_id: str) -> bool:
        mgr = self._candidate_manager()
        if not mgr:
            return False
        try:
            mgr.reject(candidate_id, "manual reject")
            return True
        except Exception:  # noqa: BLE001
            return False

    def rollback_candidate(self, candidate_id: str) -> bool:
        mgr = self._candidate_manager()
        if not mgr:
            return False
        try:
            mgr.rollback(candidate_id, "manual rollback")
            return True
        except Exception:  # noqa: BLE001
            return False

    # ------------------------------------------------------------------ #
    # Phase 3: workbench → Agent → deterministic worker → Zemax → decision
    # ------------------------------------------------------------------ #
    def _seed_for_auto_design(self, project, contract: dict,
                              candidate_id: str = ""):
        """Resolve the seed ZMX for a run, with its measurement bundle.

        Priority: explicit candidate → accepted best → the project's own
        latest analyzed version (seed identified from real project files) →
        KB case matching the contract.  Never invent a seed.
        """
        from .candidate_manager import CandidateManager
        from . import initial_design
        mgr = CandidateManager(project.path)
        if candidate_id:
            rec = mgr.get(candidate_id)
            zmx = Path(str(rec.get("candidate_zmx") or ""))
            bundle = Path(str(rec.get("analysis_version_path") or ""))
            if not (bundle / "metrics.json").exists():
                bundle = zmx.parent
            return zmx, bundle, {"source": "candidate", "candidate_id": candidate_id}
        best = mgr.best()
        if best:
            zmx = Path(str(best.get("candidate_zmx") or ""))
            bundle = Path(str(best.get("analysis_version_path") or ""))
            if not (bundle / "metrics.json").exists():
                bundle = zmx.parent
            return zmx, bundle, {"source": "accepted_best",
                                 "candidate_id": best.get("candidate_id")}
        # Prefer the user's existing project version as the seed.  The KB
        # fallback must never silently replace the Microscope 100x stage5_final
        # seed with a different microscope case (or a Cooke triplet).
        try:
            import json as _json
            proj_dir = Path(project.path)
            meta = _json.loads((proj_dir / "project.json").read_text(encoding="utf-8"))
            versions = meta.get("versions") or []
            ordered = ([v for v in versions if v.get("version_id") == meta.get("latest")]
                       + [v for v in reversed(versions) if v.get("version_id") != meta.get("latest")])
            for v in ordered:
                vdir = proj_dir / "versions" / str(v.get("version_id") or "")
                zmx = vdir / "model.zmx"
                if zmx.exists() and (vdir / "metrics.json").exists() \
                        and (vdir / "osd.json").exists():
                    return zmx, vdir, {
                        "source": "project_version",
                        "version_id": v.get("version_id"),
                        "label": v.get("label") or "",
                        "sha256": v.get("sha256") or "",
                    }
        except Exception as exc:  # noqa: BLE001 — fall through to KB matching
            log.debug("project seed lookup skipped: %s", exc)
        matches = initial_design.match_cases(contract) if contract else []
        if matches:
            case = matches[0]
            ref = Path(str(case.get("prescription_ref") or ""))
            return ref, ref.parent, {"source": "kb_case",
                                     "case_id": case.get("case_id"),
                                     "match_score": case.get("match_score")}
        return None, None, {}

    def start_auto_design(self, candidate_id: str = "") -> dict:
        """Create a frozen task and start the real closed loop (UI entry)."""
        project = self._current_project()
        if not project:
            return {"ok": False, "error": "没有当前项目"}
        contract = design_contract_store.load_contract(project.path)
        if not contract:
            return {"ok": False,
                    "error": "项目没有 Design Contract v2；先确认设计需求再启动自动设计"}
        provider = provider_from_settings(self.settings)
        if provider is None or not self.settings.get_api_key():
            return {"ok": False, "error": "Provider/凭据未配置：无法启动真实 CLI"}
        seed, bundle, info = self._seed_for_auto_design(project, contract, candidate_id)
        if seed is None or not Path(seed).exists():
            return {"ok": False,
                    "error": "没有可用 Seed（无候选、无接受版本、知识库也无匹配案例）"}
        from . import design_task as DT
        from .auto_design import AutoDesignService
        from .workflow_budget import BudgetManager, default_budget_for_rounds
        try:
            max_rounds = int(self.settings.get("design.max_rounds", 3) or 3)
        except (TypeError, ValueError):
            max_rounds = 3
        max_rounds = max(1, min(6, max_rounds))
        budget = default_budget_for_rounds(max_rounds, repair=True)
        preflight = BudgetManager.preflight_new_task(project.path, budget)
        if not preflight.get("ok"):
            log.warning("auto design blocked before task creation: %s", preflight.get("message"))
            return {"ok": False, "error": preflight.get("message") or "预算不足",
                    "stage": "PREFLIGHT", "cli_status": "CLI_NOT_LAUNCHED",
                    "budget_preflight": preflight}
        try:
            task = DT.create_design_task(
                project.path, contract=contract, seed_zmx=seed, seed_bundle=bundle,
                budget=budget, allow_target_gap=True)
        except Exception as exc:  # noqa: BLE001 — seed/contract gate
            log.warning("auto design task creation blocked: %s", exc)
            return {"ok": False, "error": str(exc)[:500]}
        try:
            svc = AutoDesignService(self.settings, project, task["task_id"],
                                    self.copilot_env, max_rounds=max_rounds,
                                    parent=self)
        except Exception as exc:  # noqa: BLE001
            log.exception("auto design service creation failed")
            return {"ok": False, "error": str(exc)[:500]}
        svc.stateChanged.connect(
            lambda rid: self.bridge.autoDesignChanged.emit(str(rid)))
        self._auto_services[svc.run_id] = svc
        state = svc.start()
        self._payload = self.adapter.payload_for(project)
        return {"ok": True, "task_id": task["task_id"], "run_id": svc.run_id,
                "seed": info, "state": state}

    def _auto_design_state_from_disk(self, run_id: str = "") -> dict | None:
        project = self._current_project()
        if not project:
            return None
        root = Path(project.path) / "Workflows"
        if not root.exists():
            return None
        candidates = []
        for p in root.glob("*/agent_design.json"):
            try:
                s = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(s, dict):
                continue
            if run_id and s.get("run_id") != run_id:
                continue
            candidates.append(s)
        if not candidates:
            return None
        candidates.sort(key=lambda s: str(s.get("updated_at") or ""), reverse=True)
        state = candidates[0]
        # Reconcile an in-flight CLI state left by an app crash/interruption.
        try:
            from .auto_design import reconcile_stale_state
            state = reconcile_stale_state(project.path, state) or state
        except Exception:
            pass
        # Persisted tasks do not carry the live BudgetManager object; rebuild
        # the read-only budget summary from task.json + project budget state so
        # the restored UI does not show a misleading 0/— budget.
        try:
            wf = root / str(state.get("task_id") or "")
            task = json.loads((wf / "task.json").read_text(encoding="utf-8"))
            limits = task.get("compute_budget") or {}
            bstate = json.loads((root / "_budget_state.json").read_text(encoding="utf-8"))
            tid = str(state.get("task_id") or "")
            if bstate.get("schema") == "oda.workflow_budget/2":
                tstate = (bstate.get("tasks") or {}).get(tid) or {}
                consumed = tstate.get("consumed") or {}
                reserved_map = tstate.get("reserved") or {}
                used = dict(consumed)
                reserved = {}
                for rec in reserved_map.values():
                    k = rec.get("kind")
                    if k:
                        reserved[k] = int(reserved.get(k, 0)) + int(rec.get("amount", 0))
                        used[k] = int(used.get(k, 0)) + int(rec.get("amount", 0))
                available = {k: max(0, int(limits.get(k, 0)) - int(used.get(k, 0)))
                             for k in limits}
            else:
                consumed = bstate.get("consumed") or {}
                reserved = bstate.get("reserved") or {}
                used = dict(consumed)
                available = {k: max(0, int(limits.get(k, 0)) - int(used.get(k, 0)))
                             for k in limits}
            state = dict(state)
            state["budget"] = {"schema": "oda.workflow_budget_status/2",
                               "task_id": tid, "limits": limits,
                               "consumed": consumed, "reserved": reserved,
                               "used": used, "available": available}
        except Exception:
            pass
        return state

    def auto_design_state(self, run_id: str) -> dict:
        svc = self._auto_services.get(str(run_id or ""))
        if svc is not None:
            return {"ok": True, "state": svc.get_state()}
        disk = self._auto_design_state_from_disk(str(run_id or ""))
        if disk is not None:
            return {"ok": True, "state": disk, "from_disk": True}
        return {"ok": False, "error": f"未知 run_id：{run_id}"}

    def auto_design_latest_state(self) -> dict:
        """Return the latest persisted auto-design run for the current project."""
        project = self._current_project()
        if not project:
            return {"ok": False, "error": "没有当前项目"}
        for svc in self._auto_services.values():
            try:
                if getattr(svc.project, "path", None) == project.path:
                    return {"ok": True, "state": svc.get_state(), "run_id": svc.run_id}
            except Exception:
                continue
        disk = self._auto_design_state_from_disk()
        if disk is None:
            return {"ok": False, "error": "当前项目还没有自动设计运行记录"}
        return {"ok": True, "state": disk, "run_id": disk.get("run_id", ""),
                "from_disk": True}

    def cancel_auto_design(self, run_id: str) -> bool:
        svc = self._auto_services.get(str(run_id or ""))
        if svc is None:
            return False
        return bool(svc.cancel())

    def pause_auto_design(self, run_id: str) -> dict:
        svc = self._auto_services.get(str(run_id or ""))
        if svc is None:
            return {"ok": False, "error": f"未知 run_id：{run_id}"}
        return {"ok": bool(svc.pause()), "state": svc.get_state()}

    def resume_auto_design(self, run_id: str) -> dict:
        svc = self._auto_services.get(str(run_id or ""))
        if svc is None:
            return {"ok": False, "error": f"未知 run_id：{run_id}"}
        return {"ok": bool(svc.resume()), "state": svc.get_state()}

    # ------------------------------------------------------------------ #
    # Z Code Harness (primary autonomous design entry)
    # ------------------------------------------------------------------ #
    def start_harness_task(self, prompt: str, title: str = "") -> dict:
        project = self._current_project()
        if not project:
            return {"ok": False, "error": "没有当前项目"}
        res = self.harness_service.start_task(project, prompt, title)
        self._refresh_status()
        return res

    def harness_state(self, task_id: str) -> dict:
        project = self._current_project()
        if not project:
            return {"ok": False, "error": "没有当前项目"}
        return self.harness_service.state(project, task_id)

    def harness_execution(self, task_id: str) -> dict:
        project = self._current_project()
        if not project:
            return {"ok": False, "error": "没有当前项目"}
        return self.harness_service.execution(project, task_id)

    def _version_dir_for(self, version_id: str) -> str:
        # Never compose a writable file path from a version identifier supplied
        # by the page. Only a version of the active project can be refreshed.
        project = self._current_project()
        if not project or not version_id:
            return ""
        root = project.path.resolve()
        for path in self.adapter._version_dirs(project):
            if path.name == version_id and path.resolve().parent in (
                    root / "analyses", root / "versions"):
                return str(path.resolve())
        return ""

    def start_analysis_backfill(self, version_id: str = "", force: bool = True) -> dict:
        project = self._current_project()
        if not project:
            return {"ok": False, "error": "没有当前项目"}
        vid = str(version_id or "")
        if not vid:
            data = (self._payload or {}).get("data") or {}
            vid = str(((data.get("optimized") or {}).get("version_id")) or "")
        vdir = self._version_dir_for(vid)
        if not vdir:
            return {"ok": False, "error": "找不到当前版本的目录"}
        started = (self.analysis_backfill.start(vid, vdir, force=True)
                   if force else self.analysis_backfill.maybe_start_auto(vid, vdir))
        return {"ok": bool(started), "version_id": vid,
                "message": "已开始异步补齐分析数据" if started else (
                    self.analysis_backfill.last_message or "补齐任务未启动")}

    def _maybe_backfill_payload(self, payload: dict) -> None:
        try:
            data = (payload or {}).get("data") or {}
            v = data.get("optimized") or {}
            if v.get("version_id"):
                self.start_analysis_backfill(str(v["version_id"]), force=False)
        except Exception:
            log.exception("auto analysis backfill check failed")

    def _on_analysis_backfill_finished(self, version_id: str, ok: bool, message: str) -> None:
        # Completion can arrive after switching projects, including projects
        # with identical version labels. Compare resolved paths, not labels.
        pid = self._current_project_id
        project = self._current_project()
        vdir = self.analysis_backfill.version_dir
        if self.analysis_backfill.refresh_required:
            self._full_payload_cache.clear()
        if (not project or project.project_id != pid or not vdir
                or str(vdir) != self._version_dir_for(version_id)):
            return
        self.bridge.analysisBackfill.emit(str(version_id), bool(ok), str(message))
        self._refresh_status()
        if not self.analysis_backfill.refresh_required:
            return
        # Rebuild the payload in the background so charts pick up the newly
        # persisted real wavefront/RI/spot data without manual re-ingest.
        self._payload_gen += 1
        self._full_payload = None
        self._start_full_payload_prefetch(project, self._payload_gen, analysis_refresh=True)

    def harness_latest_state(self) -> dict:
        project = self._current_project()
        if not project:
            return {"ok": False, "error": "没有当前项目"}
        return self.harness_service.latest_state(project)

    def harness_active_state(self) -> dict:
        project = self._current_project()
        if not project:
            return {"ok": False, "error": "没有当前项目", "task_id": "",
                    "state": None, "draft": ""}
        return self.harness_service.active_state(project)

    def activate_harness_task(self, task_id: str) -> dict:
        project = self._current_project()
        if not project:
            return {"ok": False, "error": "没有当前项目"}
        res = self.harness_service.activate_task(project, task_id)
        if res.get("ok"):
            self._refresh_status()
        return res

    def new_harness_conversation(self) -> dict:
        project = self._current_project()
        if not project:
            return {"ok": False, "error": "没有当前项目"}
        res = self.harness_service.new_conversation(project)
        self._refresh_status()
        return res

    def _project_by_id(self, project_id: str):
        target = str(project_id or "")
        if not target:
            return self._current_project()
        ws = self.workspace.workspace
        if not ws:
            return None
        return next((p for p in ws.projects if p.project_id == target), None)

    def set_harness_draft(self, project_id: str, text: str) -> dict:
        project = self._project_by_id(project_id)
        if not project:
            return {"ok": False, "error": "项目不存在"}
        return self.harness_service.set_draft(project, text)

    def pause_harness_task(self, task_id: str) -> dict:
        project = self._current_project()
        if not project:
            return {"ok": False, "error": "没有当前项目"}
        res = self.harness_service.pause_task(project, task_id)
        self._refresh_status()
        return res

    def stop_harness_task(self, task_id: str) -> dict:
        project = self._current_project()
        if not project:
            return {"ok": False, "error": "没有当前项目"}
        res = self.harness_service.stop_task(project, task_id)
        self._refresh_status()
        return res

    def _on_harness_state_changed(self, task_id: str) -> None:
        try:
            self.bridge.harnessChanged.emit(str(task_id))
        except Exception:
            pass
        try:
            self._refresh_status()
        except Exception:
            pass

    def send_harness_instruction(self, task_id: str, text: str) -> dict:
        project = self._current_project()
        if not project:
            return {"ok": False, "error": "没有当前项目"}
        res = self.harness_service.send_instruction(project, task_id, text)
        self._refresh_status()
        return res

    def continue_harness_task(self, task_id: str, text: str = "") -> dict:
        project = self._current_project()
        if not project:
            return {"ok": False, "error": "没有当前项目"}
        res = self.harness_service.continue_task(project, task_id, text)
        self._refresh_status()
        return res

    def harness_list_tasks(self) -> dict:
        project = self._current_project()
        if not project:
            return {"ok": False, "tasks": [], "error": "没有当前项目"}
        rows = self.harness_service.list_tasks(project)
        active_id = next((r.get("task_id") for r in rows if r.get("active")), "")
        return {"ok": True, "tasks": rows, "active_task_id": active_id}

    # ------------------------------------------------------------------ #
    # Multi-provider AI configuration
    # ------------------------------------------------------------------ #
    def provider_state(self) -> dict:
        st = self.provider_store.state()
        return {"ok": True, **st}

    def _refresh_provider_context(self) -> None:
        try:
            self.bridge.set_context(self._context())
        except Exception:
            pass
        try:
            self._refresh_status()
        except Exception:
            pass

    def save_provider(self, payload: dict) -> dict:
        res = self.provider_store.save_provider(payload)
        if res.get("ok"):
            self._refresh_provider_context()
        return res

    def delete_provider(self, provider_id: str) -> dict:
        res = self.provider_store.delete_provider(provider_id)
        if res.get("ok"):
            self._refresh_provider_context()
        return res

    def set_provider_enabled(self, provider_id: str, enabled: bool,
                             model_id: str = "") -> dict:
        res = self.provider_store.set_enabled(provider_id, enabled, model_id)
        if res.get("ok"):
            self._refresh_provider_context()
        return res

    def set_active_model(self, provider_id: str, model_id: str) -> dict:
        res = self.provider_store.set_active(provider_id, model_id)
        if res.get("ok"):
            self._refresh_provider_context()
        return res

    def test_provider_async(self, payload: dict) -> None:
        def worker():
            try:
                res = self.provider_store.test_connection(payload)
            except Exception as exc:  # noqa: BLE001
                res = {"ok": False, "message": f"{type(exc).__name__}: {exc}"}
            self.bridge.providerTestFinished.emit(
                bool(res.get("ok")), json.dumps(res, ensure_ascii=False))

        threading.Thread(target=worker, daemon=True, name="oda-provider-test").start()

    def open_harness_path(self, task_id: str, rel_path: str) -> bool:
        project = self._current_project()
        if not project or not task_id:
            return False
        task_dir = (Path(project.path) / "Harness" / str(task_id)).resolve()
        workspace = (task_dir / "workspace").resolve()
        raw = str(rel_path or "").strip()
        if not raw:
            return False
        cand = Path(raw)
        if not cand.is_absolute():
            cand = workspace / raw
        try:
            cand = cand.resolve()
            cand.relative_to(workspace)
        except Exception:
            return False
        if not cand.exists():
            return False
        if cand.is_file():
            try:
                os.startfile(str(cand))  # noqa: S606 — explicit user action
                return True
            except Exception:
                pass
        return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(
            cand if cand.is_dir() else cand.parent))))

    def design_tasks(self) -> list[dict]:
        project = self._current_project()
        if not project:
            return []
        from . import design_task as DT
        return DT.list_tasks(project.path)

    def evaluate_candidate(self, candidate_id: str) -> tuple[bool, str]:
        """在后台线程中执行 Zemax + Optiland 统一评价（桥接已开线程）。"""
        project = self._current_project()
        mgr = self._candidate_manager()
        if not project or not mgr:
            return False, "没有当前项目"
        try:
            rec = mgr.get(candidate_id)
            contract = design_contract_store.load_contract(project.path)
            from . import optical_engines
            from . import evaluation_service
            engines = optical_engines.engine_status(self.settings)
            opti_py = str(optical_engines.find_optiland_python(self.settings) or "")
            opti_script = str(Path(getattr(config, "TOOLS_DIR", "")) / "optiland_eval.py")
            bundle_script = Path(getattr(config, "TOOLS_DIR", "")) / "optiland_bundle.py"
            mtf_freq = None
            if isinstance(contract, dict):
                cell = (contract.get("parameters") or {}).get("mtf_freq_lp_mm")
                if isinstance(cell, dict):
                    try:
                        mtf_freq = float(cell.get("value"))
                    except (TypeError, ValueError):
                        mtf_freq = None

            def _open_source():
                if not (opti_py and Path(opti_py).exists() and bundle_script.exists()):
                    raise evaluation_service.EvaluationError(
                        "Optiland 开源引擎不可用（未找到 Optiland Python 或 optiland_bundle.py）")
                from .open_source_eval import OpenSourceBundleAdapter
                adapter = OpenSourceBundleAdapter(opti_py, bundle_script,
                                                  mtf_freq_lp_mm=mtf_freq)
                svc_os = evaluation_service.EvaluationService(
                    project.path, open_source_runner=lambda zmx, out, contract=None:
                    adapter.evaluate(zmx, out, contract=contract))
                return svc_os.evaluate_open_source(
                    rec["candidate_zmx"], candidate_id=candidate_id,
                    contract=contract)

            py = self.copilot_env.python_exe()
            root = self.copilot_env.copilot_root()
            zemax_ready = bool(
                engines.get("zemax", {}).get("available")
                and opti_py and Path(opti_py).exists()
                and Path(opti_script).exists() and py and root)
            if not zemax_ready:
                if engines.get("optiland", {}).get("available"):
                    record = _open_source()
                else:
                    return False, ("评价未配置：Zemax 采集环境不可用，且 Optiland 开源引擎不可用"
                                   f"（{engines.get('optiland', {}).get('reason') or '未找到 Optiland'}）")
            else:
                try:
                    broker_extra = {}
                    try:
                        from .zos_broker import broker_env
                        broker_extra = broker_env(py, root)
                    except Exception:
                        log.exception("Zemax broker unavailable; direct ingest fallback")
                    ingest, opti = evaluation_service.make_real_runners(
                        python_exe=py, copilot_root=root,
                        optiland_python=opti_py, optiland_script=opti_script,
                        mtf_freq_lp_mm=mtf_freq, mtf_sample="S_256x256",
                        env_extra=broker_extra)
                    svc = evaluation_service.EvaluationService(
                        project.path, ingest_runner=ingest, optiland_runner=opti,
                        baseline=None, mtf_correlation=None)
                    record = svc.evaluate(rec["candidate_zmx"], candidate_id=candidate_id,
                                          contract=contract)
                except Exception as exc_zemax:  # noqa: BLE001
                    if engines.get("optiland", {}).get("available"):
                        log.warning("Zemax evaluation failed, using Optiland open-source fallback: %s", exc_zemax)
                        record = _open_source()
                    else:
                        raise
            u = record["unified"]
            mgr.link_evaluation(
                candidate_id, evaluation_id=record["evaluation_id"],
                evaluation_path=str(Path(project.path) / "Evaluations" /
                                    record["evaluation_id"] / "evaluation.json"),
                constraints_pass=u["hard_constraints"]["passed"],
                mtf_status=u["mtf_status"],
                metrics={k: v.get("value") for k, v in u["metrics"].items()},
                contract_rev=(contract or {}).get("version", 0) if contract else None,
                contract_sha256=u["hard_constraints"].get("contract_sha256", ""))
            self._payload = self.adapter.payload_for(project)
            return True, json.dumps({
                "evaluation_id": record["evaluation_id"],
                "verdict": u["verdict"],
                "overall_status": u["overall_status"],
                "mtf_status": u["mtf_status"],
                "engine": (record.get("engine") or {}).get("id", ""),
                "provenance": record.get("provenance") or {},
            }, ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001
            log.exception("candidate evaluation failed")
            return False, str(exc)[:400]

    def analysis_bundles_json(self) -> str:
        from . import analysis_bundle as ab
        project = self._current_project()
        if not project:
            return "[]"
        return json.dumps(ab.load_bundles(project.path), ensure_ascii=False)

    CONTRACT_MUTATIONS = ("parse", "applyAi", "answer", "setMode", "setCells", "resumeQuestions", "save")

    def contract_service_call(self, method: str, payload: dict) -> dict:
        """Design Contract v2 service entry (bridge.contractCall)."""
        result = contract_service.dispatch(method, payload)
        if not result.get("ok"):
            return result
        if method == "prompt" and payload.get("save"):
            project = self._current_project()
            prompt = result.get("prompt") or {}
            record = prompt.get("record") or {}
            if project and record:
                try:
                    pdir = self.workspace.safe_project_path(project) / "prompt_compilations"
                    pdir.mkdir(parents=True, exist_ok=True)
                    sha8 = str(record.get("prompt_sha256") or "")[:8]
                    fname = (f"prompt_{record.get('stage', 'stage')}_{record.get('contract_rev', 0)}"
                             f"rev_{sha8}.json")
                    target = pdir / fname
                    target.write_text(json.dumps(record, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
                    result["prompt"]["record"]["persisted_path"] = str(target)
                except Exception:
                    log.exception("Failed to persist prompt compilation record")
                    result["prompt"]["record"]["persisted_path"] = ""
        if method in self.CONTRACT_MUTATIONS and payload.get("save"):
            project = self._current_project()
            if not project:
                return {"ok": False, "error": "没有当前项目，契约修改未保存"}
            try:
                saved = design_contract_store.save_contract(
                    project.path, result.get("contract") or payload.get("contract") or {},
                    str(payload.get("action") or method),
                    str(payload.get("summary") or ""))
            except Exception:
                log.exception("Failed to save design contract")
                return {"ok": False, "error": "写入 requirement.json 失败"}
            result["contract"] = saved
            result["rev"] = saved.get("version", 0)
            result["_saved"] = True
            result["saved_message"] = f"契约已保存 · REV {saved.get('version', 0)}"
            try:
                from . import initial_design
                result["seed_revalidation"] = initial_design.revalidate_seed_contract(
                    project.path, saved)
            except Exception:
                log.exception("Failed to revalidate seed contracts after contract save")
                result["seed_revalidation"] = {"checked": 0, "error": "revalidation failed"}
            try:
                self._payload = self.adapter.payload_for(project)
            except Exception:
                log.exception("Failed to refresh payload after contract save")
        return result

    def ai_parse_requirement(self, text: str) -> tuple[bool, str]:
        """Real AI parse via the configured provider. Returns (ok, json-or-reason)."""
        provider = self.settings.get("ai.provider", "none") or "none"
        model = self.settings.get("ai.model", "")
        endpoint = self.settings.get("ai.endpoint", "")
        if provider in ("", "none"):
            return False, "AI 未配置"
        key = self.settings.get_api_key()
        if not key:
            return False, "API Key 未配置"
        try:
            parsed = ai_client.parse_requirement_ai(provider, model, endpoint, key, text)
        except Exception as exc:
            log.warning("AI parse failed: %s", exc)
            return False, str(exc)
        parsed = dict(parsed)
        parsed["_raw_text"] = text      # consumed by contract_service.apply_ai
        parsed["_model"] = model
        return True, json.dumps(parsed, ensure_ascii=False)

    def save_iteration_record(self, payload_json: str) -> tuple[bool, str]:
        project = self._current_project()
        if not project:
            return False, "没有当前项目"
        try:
            payload = json.loads(payload_json or "{}")
        except ValueError:
            return False, "迭代记录 JSON 无效"
        try:
            itdir = self.workspace.safe_project_path(project) / "iterations"
            itdir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            target = itdir / f"iteration_plan_{stamp}.json"
            payload = dict(payload)
            payload["saved_at"] = datetime.now().isoformat(timespec="seconds")
            target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            log.exception("Failed to save iteration record")
            return False, "写入 iterations/ 失败"
        return True, f"迭代计划已保存 · {target.name}"

    def _start_page(self) -> str:
        # v2.0: always open the simplified conversation workbench by default;
        # legacy workflow pages remain reachable under 高级光学视图.
        behavior = self.settings.get("general.startup_behavior", "restore")
        if behavior == "default":
            page = self.settings.get("general.start_page", "chat")
            if page in PAGES and page != "home":
                return page
        return "chat"

    def _maybe_open_workspace_on_start(self):
        if self._workspace_opened_once:
            return
        self._workspace_opened_once = True
        if self.settings.get("general.startup_behavior", "restore") == "workspace":
            self.open_workspace_manager()

    # ------------------------------------------------------------------ #
    # content loading
    # ------------------------------------------------------------------ #
    def _load_content(self):
        project = self._current_project()
        self._current_project_id = project.project_id if project else ""
        self._payload_gen += 1
        self._full_payload = None
        self._full_payload_id = ""
        self._full_payload_loading = False
        try:
            self._payload = (self.adapter.chat_payload_for(project) if project
                             else self.adapter.empty_payload())
            self._payload_is_lite = bool(project)
        except Exception:
            log.exception("Failed to build fast project payload")
            try:
                self._payload = self.adapter.empty_payload()
            except Exception:
                self._payload = {}
            self._payload_is_lite = False
        if project:
            cached = self._full_payload_cache.get(project.project_id)
            if cached and (time.time() - cached[0]) < 30:
                self._full_payload = cached[1]
                self._full_payload_id = project.project_id
                self._full_payload_loading = False
                self._maybe_backfill_payload(self._full_payload)
            else:
                self._start_full_payload_prefetch(project, self._payload_gen)
        self._show_web()
        name = project.name if project else None
        # Qt on Windows appends the application display name to project titles.
        self.setWindowTitle((name or config.app_title()) + (" *" if self.bridge.dirty else ""))
        self._refresh_status()

    def _start_full_payload_prefetch(self, project, generation: int, analysis_refresh=False):
        """Build heavy Zemax/version payload off the UI thread."""
        self._full_payload_loading = True
        pid = project.project_id
        adapter = self.adapter

        def _work():
            try:
                payload = adapter.payload_for(project)
            except Exception:
                log.exception("Background full payload failed")
                payload = None
            try:
                self.fullPayloadReady.emit({
                    "project_id": pid, "generation": generation,
                    "payload": payload, "analysis_refresh": analysis_refresh})
            except RuntimeError:
                pass

        threading.Thread(target=_work, name="oda-payload-prefetch",
                         daemon=True).start()

    def _on_full_payload_ready(self, result):
        if not isinstance(result, dict):
            return
        pid = str(result.get("project_id") or "")
        gen = result.get("generation")
        payload = result.get("payload")
        if pid != self._current_project_id or gen != self._payload_gen:
            return
        self._full_payload_loading = False
        if payload:
            self._full_payload = payload
            self._full_payload_id = pid
            self._full_payload_cache[pid] = (time.time(), payload)
            if not result.get("analysis_refresh"):
                self._maybe_backfill_payload(payload)
            elif not self._payload_is_lite:
                # Keep chat, execution history and the selected version intact.
                # The transient refresh flag must not leak to future projects.
                self._payload = payload
                self._full_payload = None
                self._full_payload_id = ""
                self._inject_page_scripts()
                self.bridge.projectPayloadChanged.emit(json.dumps({
                    "payload": {**payload, "analysis_refresh": True},
                    "context": self._context(),
                }, ensure_ascii=False))

    def activate_full_payload(self) -> dict:
        """Switch from the lite startup payload to full data on demand."""
        pid = self._current_project_id
        if not pid:
            return {"ok": True, "lite": False}
        if self._full_payload and self._full_payload_id == pid:
            self._payload = self._full_payload
            self._payload_is_lite = False
            self._full_payload = None
            self._full_payload_id = ""
            self._maybe_backfill_payload(self._payload)
            QTimer.singleShot(30, self._apply_full_payload)
            return {"ok": True, "scheduled": True}
        if not self._full_payload_loading:
            project = self._current_project()
            if project:
                self._start_full_payload_prefetch(project, self._payload_gen)
        return {"ok": False, "loading": True}

    def _apply_full_payload(self):
        # activate_full_payload() already swapped self._payload to the full
        # data and set _payload_is_lite=False; the previous guard here caused
        # legacy optical pages to stay on the loading placeholder forever.
        if not isinstance(self._payload, dict) or not self._payload:
            return
        self._inject_page_scripts()
        self.bridge.set_context(self._context())
        self.bridge.set_project((self._payload.get("project") or {}).get("id", ""))
        if self._web_ready and self._web is not None:
            self._reload_keep_hash = True
            self._web.reload()

    def _show_web(self):
        if self._web is None:
            self._create_web()
        self._inject_page_scripts()
        ctx = self._context()
        self.bridge.set_context(ctx)
        self.bridge.set_project((self._payload.get("project") or {}).get("id", ""))
        if self._web_ready:
            # SPA project switch: update payload/context in place without
            # reloading QtWebEngine or resetting JS state / active tasks.
            try:
                self.bridge.projectPayloadChanged.emit(json.dumps(
                    {"payload": self._payload, "context": ctx},
                    ensure_ascii=False))
            except Exception:
                log.exception("Failed to emit project payload update")
        elif not self._web_started:
            self._web_started = True
            self._web.load(QUrl.fromLocalFile(str(config.UI_DIR / "index.html")))
        elif self._web is not None:
            # Project switched while the first page was still loading: reload
            # with the latest injected payload.
            self._web.reload()
        self.stack.setCurrentWidget(self._web)

    def _create_web(self):
        self._web = QWebEngineView(self)
        s = self._web.settings()
        for attr, value in [
            (QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True),
            (QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False),
            (QWebEngineSettings.WebAttribute.JavascriptEnabled, True),
            (QWebEngineSettings.WebAttribute.FullScreenSupportEnabled, True),
            (QWebEngineSettings.WebAttribute.ScrollAnimatorEnabled, False),
        ]:
            try:
                s.setAttribute(attr, value)
            except Exception:
                pass
        self._web.page().setWebChannel(self.channel)
        self._web.loadFinished.connect(self._on_web_loaded)
        self._web.renderProcessTerminated.connect(self._on_render_crashed)
        self._web.urlChanged.connect(self._on_url_changed)
        self.stack.addWidget(self._web)

    def _inject_page_scripts(self):
        if not self._web:
            return
        ctx = self._context()
        payload = self._payload
        source = (
            "window.ODA_CONTEXT = " + json.dumps(ctx, ensure_ascii=False) + ";\n"
            "window.ODA_PAYLOAD = " + json.dumps(payload, ensure_ascii=False) + ";\n"
        )
        scripts = self._web.page().scripts()
        for existing in scripts.toList():
            if existing.name() == "oda-boot":
                scripts.remove(existing)
        script = QWebEngineScript()
        script.setName("oda-boot")
        script.setSourceCode(source)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(True)
        scripts.insert(script)

    def _on_web_loaded(self, ok: bool):
        if not ok:
            self._web_ready = False
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("界面加载失败")
            box.setText("工作台界面未能加载。")
            box.setInformativeText("可以重试、打开日志，或先使用工作区管理器。")
            retry = box.addButton("重试", QMessageBox.ButtonRole.AcceptRole)
            logs = box.addButton("打开日志", QMessageBox.ButtonRole.ActionRole)
            box.addButton("关闭", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is retry and self._web:
                self._web.reload()
            elif box.clickedButton() is logs:
                self.open_logs()
            return
        self._web_ready = True
        self._apply_web_theme()
        if self._reload_keep_hash:
            self._reload_keep_hash = False
            return
        page = self._start_page()
        QTimer.singleShot(120, lambda: self._navigate(page))

    def _on_render_crashed(self, status, code):
        log.error("WebEngine render process terminated: %s %s", status, code)
        self._web_ready = False
        QMessageBox.critical(
            self, "界面渲染异常",
            "界面渲染进程异常退出。\n\n点击“确定”后将重新加载界面，后台任务可继续运行。",
        )
        if self._web:
            self._web.reload()

    def _on_url_changed(self, url: QUrl):
        frag = url.fragment() or ""
        if frag.startswith("/"):
            page = frag[1:]
            if page in PAGES:
                self._last_page = page

    def _apply_web_theme(self):
        if not self._web or not self._web_ready:
            return
        t = self._resolved_theme()
        self._web.page().runJavaScript(f"window.odaSetTheme && window.odaSetTheme({t!r});")

    def _navigate(self, page: str):
        if page not in PAGES:
            page = "home"
        self._last_page = page
        if self._web and self._web_ready:
            self._web.page().runJavaScript(f"window.odaNavigate && window.odaNavigate('{page}');")
            self._web.setFocus()

    # ------------------------------------------------------------------ #
    # status / title
    # ------------------------------------------------------------------ #
    def _refresh_engine_context(self):
        self.bridge.set_context(self._context())

    def _refresh_status(self):
        try:
            snap = self.status.snapshot()
            snap["project"]["data_ready"] = bool((self._payload or {}).get("data"))
            snap["project"]["meta"] = self._project_meta()
            snap["acquisition"] = {
                "state": self.acquisition.state,
                "finished_at": self._acq_finished_at,
                "last_bundle": Path(self._last_bundle).name if self._last_bundle else "",
                "cli_version": (self.agent_gateway.cli_spec.version
                                if self.agent_gateway and self.agent_gateway.cli_spec else ""),
            }
            try:
                htask = self.harness_service.status_summary(self._current_project())
                if htask:
                    snap["task"] = htask
            except Exception:
                log.exception("Failed to build harness task status")
            self.app_status.update_snapshot(snap)
            if self.bridge.dirty:
                self.setWindowTitle((snap.get("project", {}).get("name") or config.app_title()) + " *")
        except Exception:
            log.exception("Failed to refresh status bar")

    # ------------------------------------------------------------------ #
    # bridge
    # ------------------------------------------------------------------ #
    def _connect_bridge(self):
        self.bridge.openWorkspaceRequested.connect(self.open_workspace_manager)
        self.bridge.openSettingsRequested.connect(self.open_settings)
        self.bridge.openLogsRequested.connect(self.open_logs)
        self.bridge.openAboutRequested.connect(self.open_about)
        self.bridge.openDiagnosticsRequested.connect(self.open_diagnostics)
        self.bridge.openTasksRequested.connect(self.open_tasks)
        self.bridge.newProjectRequested.connect(self.new_project)
        self.bridge.importZmxRequested.connect(self.import_zmx)
        self.bridge.openProjectRequested.connect(self.open_project)
        self.bridge.runIngestRequested.connect(self.run_ingest)
        self.bridge.navigateRequested.connect(self._navigate)
        self.bridge.notifyRequested.connect(lambda msg: self.statusBar().showMessage(msg, 3200))
        self.bridge.dirtyChanged.connect(self._on_dirty_changed)

    def _on_dirty_changed(self, dirty: bool):
        project = self._current_project()
        name = project.name if project else None
        self.setWindowTitle((name or config.app_title()) + (" *" if dirty else ""))

    # ------------------------------------------------------------------ #
    # menus
    # ------------------------------------------------------------------ #
    def _build_menus(self):
        lang = self.settings.get("general.language", "zh_CN")
        mb = self.menuBar()
        mb.clear()

        def act(parent, label, slot, shortcut=None):
            a = QAction(label, parent)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            a.triggered.connect(slot)
            return a

        file_menu = mb.addMenu(tr(lang, "menu.file"))
        file_menu.addAction(act(file_menu, "新建设计…", lambda: self._navigate("home"), "Ctrl+N"))
        file_menu.addSeparator()
        file_menu.addAction(act(file_menu, "新建项目…", self.new_project))
        file_menu.addAction(act(file_menu, "导入 ZMX 工程…", self.import_zmx))
        file_menu.addAction(act(file_menu, "打开工作区…", self.open_workspace))
        file_menu.addSeparator()
        file_menu.addAction(act(file_menu, tr(lang, "menu.file.settings"),
                                lambda: self.open_settings(), "Ctrl+,"))
        file_menu.addSeparator()
        file_menu.addAction(act(file_menu, tr(lang, "menu.file.exit"), self.close, "Ctrl+Q"))

        view_menu = mb.addMenu(tr(lang, "menu.view"))
        view_menu.addAction(act(view_menu, "首页 · 需求助手", lambda: self._navigate("home"), "Ctrl+0"))
        view_menu.addSeparator()
        view_menu.addAction(act(view_menu, tr(lang, "menu.view.assistant"),
                                lambda: self._navigate("assistant"), "Ctrl+1"))
        view_menu.addAction(act(view_menu, tr(lang, "menu.view.review"),
                                lambda: self._navigate("review"), "Ctrl+2"))
        view_menu.addAction(act(view_menu, tr(lang, "menu.view.knowledge"),
                                lambda: self._navigate("knowledge"), "Ctrl+3"))
        view_menu.addAction(act(view_menu, tr(lang, "menu.view.analysis"),
                                lambda: self._navigate("analysis"), "Ctrl+4"))
        view_menu.addAction(act(view_menu, tr(lang, "menu.view.iteration"),
                                lambda: self._navigate("iteration"), "Ctrl+5"))
        view_menu.addSeparator()
        view_menu.addAction(act(view_menu, tr(lang, "menu.view.reload"), self._reload_web, "F5"))

        tools = mb.addMenu(tr(lang, "menu.tools"))
        tools.addAction(act(tools, tr(lang, "menu.tools.workspace"),
                            self.open_workspace_manager, "Ctrl+Shift+W"))
        tools.addAction(act(tools, "运行 Zemax 采集", self.run_ingest))
        tools.addAction(act(tools, "Agent 任务运行器…", self.open_agent_runs))
        tools.addSeparator()
        tools.addAction(act(tools, tr(lang, "menu.tools.logs"), self.open_logs, "Ctrl+L"))
        tools.addAction(act(tools, tr(lang, "menu.tools.diagnostics"), self.open_diagnostics))
        tools.addAction(act(tools, tr(lang, "menu.tools.tasks"), self.open_tasks))
        tools.addSeparator()
        tools.addAction(act(tools, tr(lang, "menu.tools.open_data"), self._open_data_dir))
        tools.addAction(act(tools, tr(lang, "menu.tools.open_workspace"), self._open_workspace_dir))

        help_menu = mb.addMenu(tr(lang, "menu.help"))
        help_menu.addAction(act(help_menu, tr(lang, "menu.help.shortcuts"), self.show_shortcuts, "F1"))
        help_menu.addAction(act(help_menu, tr(lang, "menu.help.about"), self.open_about))

    def _reload_web(self):
        if self._web:
            self._web.reload()
        else:
            self._load_content()

    # ------------------------------------------------------------------ #
    # projects / workspace actions
    # ------------------------------------------------------------------ #
    def open_workspace_manager(self):
        dlg = WorkspaceDialog(self.settings, self.workspace, self)
        if dlg.exec():
            self.status.refresh_all(force_zemax=True)
            self._load_content()

    def new_workspace(self):
        parent = QFileDialog.getExistingDirectory(
            self, "选择工作区父目录",
            self.settings.get("workspace.default_parent", str(config.WORKSPACES_DIR)))
        if not parent:
            return
        name, ok = QInputDialog.getText(self, "新建工作区", "工作区名称：")
        if not ok or not name.strip():
            return
        seed = QMessageBox.question(
            self, "示例工程",
            "是否将示例 Cooke Triplet 与 Microscope 工程复制到新工作区？\n\n"
            "选择“否”可得到一个完全空的工作区。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        ) == QMessageBox.StandardButton.Yes
        try:
            ws = self.workspace.create_workspace(Path(parent), name.strip(), switch=True, import_samples=seed)
            self.settings.add_recent_workspace(ws.path)
        except Exception as exc:
            QMessageBox.warning(self, "新建工作区失败", str(exc))
            return
        self.status.refresh_all()
        self._load_content()

    def open_workspace(self):
        path = QFileDialog.getExistingDirectory(self, "打开工作区目录", self.settings.get("workspace.default_parent", ""))
        if not path:
            return
        p = Path(path)
        if not (p / "workspace.json").exists():
            if QMessageBox.question(
                self, "初始化工作区",
                f"该目录不是有效工作区：\n{p}\n\n是否初始化为工作区？已存在文件不会被删除。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            ) != QMessageBox.StandardButton.Yes:
                return
        if QMessageBox.question(
            self, "切换工作区",
            f"将切换到：\n{p}\n\n不同工作区的项目、分析结果和历史记录相互隔离。继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            ws = self.workspace.adopt_workspace(p, import_samples=False)
            self.settings.add_recent_workspace(ws.path)
        except Exception as exc:
            QMessageBox.warning(self, "切换工作区失败", str(exc))
            return
        self.status.refresh_all()
        self._load_content()

    def new_project(self):
        name, ok = QInputDialog.getText(self, "新建项目", "项目名称（例如：100× 干式显微物镜）：")
        if not ok or not name.strip():
            return
        try:
            self.workspace.create_project(name.strip())
        except Exception as exc:
            QMessageBox.warning(self, "新建项目失败", str(exc))
            return
        self.status.refresh_all()
        self._load_content()
        self._navigate("assistant")

    def import_zmx(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入 Zemax 工程", "", "Zemax 工程 (*.zmx)")
        if not path:
            return
        try:
            self.workspace.import_zmx(Path(path))
        except Exception as exc:
            QMessageBox.warning(self, "导入 ZMX 失败", str(exc))
            return
        self.status.refresh_all()
        self._load_content()
        self._navigate("assistant")

    def open_project(self, project_id: str):
        if not project_id:
            return
        try:
            self.workspace.set_current_project(project_id)
        except Exception as exc:
            QMessageBox.warning(self, "切换项目失败", str(exc))
            return
        self.status.refresh_all()
        self._load_content()

    def switch_to_sample(self):
        p = self.workspace.switch_to_sample()
        if not p:
            QMessageBox.information(self, "示例工程", "当前工作区没有示例工程。请新建工作区或导入 ZMX。")
            return
        self.status.refresh_all()
        self._load_content()

    # ------------------------------------------------------------------ #
    # real Zemax ingest
    # ------------------------------------------------------------------ #
    def run_ingest(self):
        """「执行 Zemax 分析」：CHECKING→RUNNING→COLLECTING→VALIDATING→终态。

        采集由本地可信管线执行；Agent 不参与；成功后自动生成 Analysis Bundle。
        """
        project = self._current_project()
        if not project:
            QMessageBox.information(self, "运行 Zemax 采集", "请先选择或新建一个项目。")
            return
        if self.acquisition.is_running():
            QMessageBox.information(self, "正在采集", "已有 Zemax 采集任务在运行。")
            return
        started = self.acquisition.start(project)
        if started:
            self._acq_task_id = self.tasks.begin("Zemax 采集 + Bundle")
            self.tasks.update(self._acq_task_id, 5, "已连接 OpticStudio 采集进程")
        self._refresh_status()

    # ------------------------------------------------------------------ #
    # P3-4 acquisition glue
    # ------------------------------------------------------------------ #
    def start_zemax_analysis(self) -> bool:
        self.run_ingest()
        return self.acquisition.is_running()

    def cancel_zemax_analysis(self) -> bool:
        return self.acquisition.cancel()

    def acquisition_state_json(self) -> str:
        return json.dumps({
            "state": self.acquisition.state,
            "last_bundle": self._last_bundle,
            "finished_at": self._acq_finished_at,
            "cli_version": (self.agent_gateway.cli_spec.version
                            if self.agent_gateway and self.agent_gateway.cli_spec else ""),
            "running": self.acquisition.is_running(),
        }, ensure_ascii=False)

    def _on_acquisition_state(self, state: str, detail: str):
        try:
            self.bridge.acquisitionState.emit(state, detail)
        except Exception:
            pass
        if getattr(self, "_acq_task_id", ""):
            self.tasks.update(self._acq_task_id, None, f"{state} {detail}"[:160])
        self._refresh_status()

    def _on_bundle_created(self, path: str):
        self._last_bundle = str(path)
        try:
            self.bridge.bundleCreated.emit(str(path))
        except Exception:
            pass

    def _on_acquisition_finished(self, ok: bool, message: str):
        if getattr(self, "_acq_task_id", ""):
            self.tasks.finish(self._acq_task_id, ok, message)
            self._acq_task_id = ""
        self._acq_finished_at = datetime.now().isoformat(timespec="seconds")
        if ok:
            try:
                self._full_payload_cache.clear()
                self.workspace.refresh()
                self.status.refresh_all()
                self._load_content()
                self._navigate("analysis")
            except Exception:
                log.exception("Failed to refresh after acquisition")
            self.statusBar().showMessage(f"采集完成 · {message}", 6000)
        else:
            QMessageBox.warning(self, "Zemax 采集", message)
        self._refresh_status()

    def _on_ingest_finished(self, tid: str, ok: bool, message: str):
        self.tasks.finish(tid, ok, message)
        # bridge signal for the web layer (declared in 1.1, now actually emitted)
        self.bridge.ingestFinished.emit(bool(ok), str(message))
        if not ok:
            self._refresh_status()
            QMessageBox.warning(self, "Zemax 采集失败", message)
            return
        try:
            pid, vid = self.ingest_runner.latest_version()
            if not pid or not vid:
                raise RuntimeError("未找到采集输出")
            project = self._current_project()
            if not project or project.project_id != pid:
                project = self.workspace.workspace.current_project()
            if not project:
                raise RuntimeError("没有活动项目")
            pdir = self.ingest_runner.projects_dir
            copy_ingest_output(Path(pdir), pid, vid, Path(project.path))
            self._full_payload_cache.pop(pid, None)
            self.workspace.set_current_project(pid)
            self.workspace.refresh()
            self.status.refresh_all()
            self._load_content()
            self._navigate("analysis")
            self.statusBar().showMessage(f"采集完成：{pid}/{vid}", 5000)
        except Exception as exc:
            log.exception("Failed to adopt ingest output")
            QMessageBox.warning(self, "采集结果导入失败", str(exc))

    # ------------------------------------------------------------------ #
    # settings / dialogs
    # ------------------------------------------------------------------ #
    def open_settings(self, initial_index: int = 0):
        old_theme = self._resolved_theme()
        old_lang = self.settings.get("general.language", "zh_CN")
        dlg = SettingsDialog(
            self.settings, self.workspace, self.status, self.font_family, self,
            on_clear_cache=self.clear_cache,
            on_export_diagnostics=self.export_diagnostics,
            on_open_data=lambda: self._open_path(config.APP_DATA_DIR),
            on_open_workspace=self._open_workspace_dir,
            on_open_workspace_manager=self.open_workspace_manager,
            on_reset=self.reset_settings,
            on_uninstall=self.uninstall_app,
        )
        if initial_index:
            dlg.nav.setCurrentRow(initial_index)
        if dlg.exec():
            self._apply_theme()
            if self.settings.get("general.language", "zh_CN") != old_lang:
                self._build_menus()
            self.status.refresh_all(force_zemax=True)
            self._refresh_status()
            if self._resolved_theme() != old_theme:
                self._apply_web_theme()

    def open_workspace_dir(self):
        ws = self.workspace.workspace
        if ws:
            self._open_path(ws.path)

    def _open_workspace_dir(self):
        self.open_workspace_dir()

    def _open_data_dir(self):
        self._open_path(config.ODA_ROOT)

    def _open_path(self, path: Path | str):
        p = Path(path)
        if p.exists():
            try:
                os.startfile(str(p))  # type: ignore[attr-defined]
            except Exception as exc:
                QMessageBox.warning(self, "打开目录失败", str(exc))
        else:
            QMessageBox.information(self, "目录不存在", str(p))

    def open_logs(self):
        log_dir = Path(self.settings.get("data.log_dir", config.LOG_DIR))
        LogsDialog(log_dir, self, self._resolved_theme()).exec()

    def open_diagnostics(self):
        DiagnosticsDialog(self.status, self, self._resolved_theme()).exec()

    def open_agent_runs(self):
        project = self._current_project()
        if not project:
            QMessageBox.information(self, "Agent 任务运行器", "请先选择或新建一个项目。")
            return
        # 打开前做孤儿恢复（崩溃后的 RUNNING → INTERRUPTED）
        recovered = self.agent_gateway.recover_orphans(project.path)
        if recovered:
            log.info("Recovered interrupted agent runs: %s", recovered)
        AgentRunsDialog(self.agent_gateway, project, self).exec()

    def open_tasks(self):
        TasksDialog(self.tasks, self, self._resolved_theme()).exec()

    def open_about(self):
        AboutDialog(self.status, self, self._resolved_theme()).exec()

    def show_shortcuts(self):
        QMessageBox.information(
            self, "快捷键",
            "Ctrl+,        设置\n"
            "Ctrl+0        首页 · 需求助手\n"
            "Ctrl+1…5      五个模块\n"
            "Ctrl+Shift+W  工作区管理器\n"
            "Ctrl+L        日志查看器\n"
            "F5            重新加载界面\n"
            "F1            本帮助\n"
            "Ctrl+Q        退出\n\n"
            "五页内：⌘/Ctrl+K 命令面板；Esc 关闭弹层；图表 hover 读数。",
        )

    # ------------------------------------------------------------------ #
    # tasks / maintenance
    # ------------------------------------------------------------------ #
    def clear_cache(self):
        if QMessageBox.question(
            self, "清理缓存",
            "将清理应用缓存与当前工作区的 Cache 目录。\n"
            "不会删除项目、ZMX、分析结果、工作区或用户导入的文件。\n\n继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        targets = [config.CACHE_DIR]
        if self.workspace.workspace:
            targets.append(self.workspace.workspace.path / "Cache")

        def work(progress):
            total = 0
            for i, target in enumerate(targets):
                progress(10 + int(80 * i / max(1, len(targets))), f"清理 {target.name}…")
                if target.exists():
                    for child in target.iterdir():
                        try:
                            if child.is_dir():
                                total += sum(f.stat().st_size for f in child.rglob("*") if f.is_file())
                                shutil.rmtree(child, ignore_errors=True)
                            else:
                                total += child.stat().st_size
                                child.unlink(missing_ok=True)
                        except Exception:
                            log.exception("Failed to remove cache item %s", child)
            progress(100, f"已清理 {total / 1024 / 1024:.1f} MB")
            return f"缓存清理完成，释放 {total / 1024 / 1024:.1f} MB"

        self.tasks.submit("清理缓存", work)

    def export_diagnostics(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "导出诊断包", str(config.LOG_DIR / "oda_diagnostics.zip"), "ZIP (*.zip)")
        if not path:
            return
        try:
            self.status.export_diagnostics(Path(path))
            QMessageBox.information(self, "诊断导出", f"已导出：\n{path}")
        except Exception as exc:
            QMessageBox.warning(self, "诊断导出失败", str(exc))

    def reset_settings(self):
        current = self.settings.get("workspace.current", str(config.DEFAULT_WORKSPACE))
        self.settings.reset(keep_workspace=True)
        self.settings.set("workspace.current", current)
        self.settings.save()
        self._apply_theme()
        self._build_menus()
        self.status.refresh_all()
        self._refresh_status()
        QMessageBox.information(self, "恢复默认设置", "设置已恢复默认。工作区与项目未被删除。")

    def uninstall_app(self):
        candidates = [Path(sys.executable).parent / "unins000.exe", config.BASE_DIR / "unins000.exe"]
        unins = next((p for p in candidates if p.exists()), None)
        if not unins:
            QMessageBox.information(
                self, "卸载",
                "当前是开发运行，未检测到卸载程序。\n\n"
                "安装版会在 Windows 设置 → 应用、开始菜单以及本设置页提供卸载入口。\n"
                "无论哪种方式，工作区与光学设计工程都不会被自动删除。",
            )
            return
        if QMessageBox.question(
            self, "卸载 光眼 · LightEye",
            "将启动卸载程序。\n\n卸载时可以选择是否清理应用设置/缓存/日志；"
            "工作区、项目、ZMX 与分析结果始终保留。\n\n继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        from PySide6.QtCore import QProcess
        QProcess.startDetached(str(unins), [])
        self.close()

    # ------------------------------------------------------------------ #
    # theme / window
    # ------------------------------------------------------------------ #
    def _apply_theme(self):
        resolved = self._resolved_theme()
        app = QApplication.instance()
        if app:
            app.setStyleSheet(theme.qss(resolved))
        self._apply_web_theme()

    def _restore_window(self):
        remember = bool(self.settings.get("general.remember_window", True))
        if remember:
            raw = self.settings.get("window.geometry", "")
            if raw:
                try:
                    self.restoreGeometry(QByteArray.fromBase64(raw.encode("ascii")))
                except Exception:
                    pass
            raw_state = self.settings.get("window.state", "")
            if raw_state:
                try:
                    self.restoreState(QByteArray.fromBase64(raw_state.encode("ascii")))
                except Exception:
                    pass
        screens = QApplication.screens()
        if screens:
            rect = self.frameGeometry()
            if not any(s.availableGeometry().intersects(rect) for s in screens):
                self.resize(*config.DEFAULT_WINDOW)
                geo = self.frameGeometry()
                geo.moveCenter(screens[0].availableGeometry().center())
                self.move(geo.topLeft())

    def _save_window(self):
        if not self.settings.get("general.remember_window", True):
            return
        try:
            self.settings.set("window.geometry", bytes(self.saveGeometry().toBase64()).decode("ascii"))
            self.settings.set("window.state", bytes(self.saveState().toBase64()).decode("ascii"))
            self.settings.set("general.last_page", self._last_page)
            self.settings.save()
        except Exception:
            log.exception("Failed to save window state")

    def closeEvent(self, event: QCloseEvent):
        if self.bridge.dirty:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("未保存的内容")
            box.setText("当前会话还有未导出的提示词/需求修改。")
            box.setInformativeText("退出会丢失这些修改。仍要退出吗？")
            quit_btn = box.addButton("仍要退出", QMessageBox.ButtonRole.DestructiveRole)
            cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(cancel_btn)
            box.exec()
            if box.clickedButton() is not quit_btn:
                event.ignore()
                return
        self._save_window()
        self.analysis_backfill.cancel()
        try:
            self.harness_service.shutdown()
        except Exception:
            log.exception("harness shutdown failed")
        try:
            from .zos_broker import stop_broker
            stop_broker()
        except Exception:
            log.exception("Zemax broker shutdown failed")
        if self._web:
            self._web.page().deleteLater()
        event.accept()
