"""QWebChannel bridge between the native shell and the web workbench."""
from __future__ import annotations

import json
import logging
import threading

from PySide6.QtCore import QObject, Signal, Slot

log = logging.getLogger(__name__)


class DesktopBridge(QObject):
    usageReady = Signal(str, str)
    contextChanged = Signal(str)
    projectChanged = Signal(str)
    dirtyChanged = Signal(bool)
    ingestProgress = Signal(str)
    ingestFinished = Signal(bool, str)
    requirementSaved = Signal(bool, str)
    aiParseFinished = Signal(bool, str)
    iterationSaved = Signal(bool, str)
    contractSaved = Signal(bool, str)
    acquisitionState = Signal(str, str)     # state, detail
    bundleCreated = Signal(str)             # bundle path
    candidateEvaluationFinished = Signal(bool, str)  # ok, json/message
    autoDesignChanged = Signal(str)         # run_id (legacy loop)
    harnessChanged = Signal(str)            # task_id (Z Code Harness)
    harnessLog = Signal(str, str)           # task_id, line
    projectPayloadChanged = Signal(str)     # JSON {payload, context} for SPA project switch
    analysisBackfill = Signal(str, bool, str)  # version_id, ok, message
    providerTestFinished = Signal(bool, str)  # ok, json/result

    openWorkspaceRequested = Signal()
    openSettingsRequested = Signal()
    openLogsRequested = Signal()
    openAboutRequested = Signal()
    openDiagnosticsRequested = Signal()
    openTasksRequested = Signal()
    newProjectRequested = Signal()
    importZmxRequested = Signal()
    openProjectRequested = Signal(str)
    runIngestRequested = Signal()
    notifyRequested = Signal(str)
    navigateRequested = Signal(str)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._context: dict = {}
        self._dirty = False
        self._services = None  # BridgeServices set by MainWindow

    # ------------------------------------------------------------------ #
    def set_context(self, context: dict) -> None:
        self._context = dict(context or {})
        self.contextChanged.emit(json.dumps(self._context, ensure_ascii=False))

    @Slot(result=str)
    def getContext(self) -> str:
        return json.dumps(self._context, ensure_ascii=False)

    def set_project(self, payload_id: str) -> None:
        self.projectChanged.emit(str(payload_id or ""))

    @Slot(bool)
    def setDirty(self, dirty: bool) -> None:
        if dirty != self._dirty:
            self._dirty = bool(dirty)
            self.dirtyChanged.emit(self._dirty)

    @property
    def dirty(self) -> bool:
        return self._dirty

    def clear_dirty(self) -> None:
        self.setDirty(False)

    # ------------------------------------------------------------------ #
    # native actions (called from the web UI)
    # ------------------------------------------------------------------ #
    @Slot()
    def newProject(self) -> None:
        self.newProjectRequested.emit()

    @Slot()
    def importZmx(self) -> None:
        self.importZmxRequested.emit()

    @Slot(str)
    def openProject(self, project_id: str) -> None:
        self.openProjectRequested.emit(str(project_id or ""))

    @Slot()
    def runIngest(self) -> None:
        self.runIngestRequested.emit()

    @Slot()
    def openWorkspace(self) -> None:
        self.openWorkspaceRequested.emit()

    @Slot()
    def openSettings(self) -> None:
        self.openSettingsRequested.emit()

    @Slot()
    def openLogs(self) -> None:
        self.openLogsRequested.emit()

    @Slot()
    def openAbout(self) -> None:
        self.openAboutRequested.emit()

    @Slot()
    def openDiagnostics(self) -> None:
        self.openDiagnosticsRequested.emit()

    @Slot()
    def openTasks(self) -> None:
        self.openTasksRequested.emit()

    @Slot(str)
    def notify(self, message: str) -> None:
        self.notifyRequested.emit(str(message or ""))

    @Slot(str)
    def navigate(self, page: str) -> None:
        self.navigateRequested.emit(str(page or ""))

    # ------------------------------------------------------------------ #
    # requirement / AI / iteration persistence (1.2.0)
    # ------------------------------------------------------------------ #
    def set_services(self, services) -> None:
        """Attach a BridgeServices provider (MainWindow) for data-backed slots."""
        self._services = services

    @Slot(str, result=bool)
    def saveRequirement(self, payload_json: str) -> bool:
        """Persist the requirement state of the current project. Returns success."""
        if self._services is None:
            return False
        ok, message = self._services.save_requirement(payload_json)
        self.requirementSaved.emit(ok, message)
        return ok

    @Slot(str)
    def aiParse(self, text: str) -> None:
        """Run real AI requirement parsing off-thread; emits aiParseFinished.

        On failure the signal carries ok=False plus a safe reason; the web side
        falls back to rule-based extraction and labels the source accordingly.
        """
        if self._services is None:
            self.aiParseFinished.emit(False, "桥接服务未就绪")
            return
        text = str(text or "").strip()
        if not text:
            self.aiParseFinished.emit(False, "输入为空")
            return

        def worker() -> None:
            ok, result = self._services.ai_parse_requirement(text)
            self.aiParseFinished.emit(ok, result)

        threading.Thread(target=worker, daemon=True, name="oda-ai-parse").start()

    @Slot(str, result=bool)
    def saveIterationRecord(self, payload_json: str) -> bool:
        if self._services is None:
            return False
        ok, message = self._services.save_iteration_record(payload_json)
        self.iterationSaved.emit(ok, message)
        return ok

    @Slot(result=bool)
    def startZemaxAnalysis(self) -> bool:
        """UI「执行 Zemax 分析」入口（可信本地采集，不经 Agent）。"""
        if self._services is None:
            return False
        return bool(self._services.start_zemax_analysis())

    @Slot(result=bool)
    def cancelZemaxAnalysis(self) -> bool:
        if self._services is None:
            return False
        return bool(self._services.cancel_zemax_analysis())

    @Slot(result=str)
    def getAcquisitionState(self) -> str:
        if self._services is None:
            return "{}"
        try:
            return self._services.acquisition_state_json()
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"error": str(exc)}, ensure_ascii=False)

    @Slot(result=str)
    def getAnalysisBundles(self) -> str:
        """当前项目的 Agent×Zemax 分析包列表（P3-3 最小工作台数据通道）。"""
        if self._services is None:
            return "[]"
        try:
            return self._services.analysis_bundles_json()
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"error": str(exc)}, ensure_ascii=False)

    # ------------------------------------------------------------------ #
    # W1 Provider / Agent / Candidate / Evaluation
    # ------------------------------------------------------------------ #
    @Slot(result=str)
    def getProviderInfo(self) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        return json.dumps(self._services.provider_info(), ensure_ascii=False)

    @Slot(result=str)
    def activateFullPayload(self) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        try:
            return json.dumps(self._services.activate_full_payload(),
                              ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"ok": False, "error": str(exc)[:200]})

    @Slot(str, result=str)
    def saveProviderLegacy(self, payload_json: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        return json.dumps(self._services.save_provider_json(payload_json),
                          ensure_ascii=False)

    @Slot(result=str)
    def getAgentCapabilities(self) -> str:
        if self._services is None:
            return "{}"
        return json.dumps(self._services.agent_capabilities(), ensure_ascii=False)

    @Slot(result=str)
    def getCandidates(self) -> str:
        if self._services is None:
            return "{}"
        return json.dumps(self._services.candidates_payload(), ensure_ascii=False)

    @Slot(result=str)
    def getSupervisorState(self) -> str:
        if self._services is None:
            return "{}"
        return json.dumps(self._services.supervisor_state(), ensure_ascii=False)

    @Slot(str, result=str)
    def createInitialCandidate(self, case_id: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        return json.dumps(self._services.create_initial_candidate(case_id),
                          ensure_ascii=False)

    @Slot(result=str)
    def auditLegacyCandidates(self) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        return json.dumps(self._services.legacy_candidate_audit(), ensure_ascii=False)

    @Slot(bool, bool, result=str)
    def migrateLegacyCandidates(self, apply: bool, confirm: bool) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        return json.dumps(
            self._services.migrate_legacy_candidates(bool(apply), bool(confirm)),
            ensure_ascii=False)

    @Slot(str, result=bool)
    def acceptCandidate(self, candidate_id: str) -> bool:
        if self._services is None:
            return False
        return bool(self._services.accept_candidate(candidate_id))

    @Slot(str, result=bool)
    def rejectCandidate(self, candidate_id: str) -> bool:
        if self._services is None:
            return False
        return bool(self._services.reject_candidate(candidate_id))

    @Slot(str, result=bool)
    def rollbackCandidate(self, candidate_id: str) -> bool:
        if self._services is None:
            return False
        return bool(self._services.rollback_candidate(candidate_id))

    @Slot(str)
    def startCandidateEvaluation(self, candidate_id: str) -> None:
        if self._services is None:
            self.candidateEvaluationFinished.emit(False, "桥接服务未就绪")
            return

        def worker() -> None:
            ok, payload = self._services.evaluate_candidate(candidate_id)
            self.candidateEvaluationFinished.emit(ok, payload)

        threading.Thread(target=worker, daemon=True,
                         name="oda-candidate-eval").start()

    # ------------------------------------------------------------------ #
    # Phase 3: single closed loop (workbench → Agent → worker → Zemax)
    # ------------------------------------------------------------------ #
    @Slot(str, result=str)
    def startAutoDesign(self, candidate_id: str) -> str:
        """Freeze a task and start the real loop. Returns {ok, run_id, ...}."""
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        try:
            result = self._services.start_auto_design(str(candidate_id or ""))
        except Exception as exc:  # noqa: BLE001 — surfaced to the UI verbatim
            return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                              ensure_ascii=False)
        if result.get("ok") and result.get("run_id"):
            self.autoDesignChanged.emit(str(result["run_id"]))
        return json.dumps(result, ensure_ascii=False)

    @Slot(str, result=str)
    def getAutoDesignState(self, run_id: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        return json.dumps(self._services.auto_design_state(str(run_id or "")),
                          ensure_ascii=False)

    @Slot(result=str)
    def getLatestAutoDesignState(self) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        return json.dumps(self._services.auto_design_latest_state(),
                          ensure_ascii=False)

    @Slot(str, result=bool)
    def cancelAutoDesign(self, run_id: str) -> bool:
        if self._services is None:
            return False
        return bool(self._services.cancel_auto_design(str(run_id or "")))

    @Slot(str, result=str)
    def pauseAutoDesign(self, run_id: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        try:
            return json.dumps(self._services.pause_auto_design(str(run_id or "")),
                              ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                              ensure_ascii=False)

    @Slot(str, result=str)
    def resumeAutoDesign(self, run_id: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        try:
            result = self._services.resume_auto_design(str(run_id or ""))
            if result.get("ok"):
                self.autoDesignChanged.emit(str(run_id or ""))
            return json.dumps(result, ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                              ensure_ascii=False)

    @Slot(result=str)
    def getDesignTasks(self) -> str:
        if self._services is None:
            return "[]"
        try:
            return json.dumps(self._services.design_tasks(), ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"error": str(exc)}, ensure_ascii=False)

    # ------------------------------------------------------------------ #
    # Z Code Harness: autonomous design workbench (one continuous session)
    # ------------------------------------------------------------------ #
    @Slot(str)
    def requestStudioUsage(self, request_id: str) -> None:
        from . import model_meter
        ws = self._services.workspace.workspace if self._services else None
        path = ws.path if ws else None

        def gather():
            try:
                data = model_meter.report(path) if path else {}
                result = json.dumps(dict(ok=bool(path), value=data), ensure_ascii=False)
            except Exception as exc:
                result = json.dumps(dict(ok=False, error=str(exc)[:200]))
            try:
                self.usageReady.emit(request_id, result)
            except RuntimeError:
                pass  # Window closed while the workspace was being read.

        threading.Thread(target=gather, name="oda-workspace-usage", daemon=True).start()

    @Slot(str, str, result=str)
    def studioCall(self, action: str, payload: str) -> str:
        from . import studio
        try:
            value = studio.service(self._services, action, json.loads(payload))
            return json.dumps(dict(ok=True, value=value), ensure_ascii=False, allow_nan=False)
        except Exception as exc:
            return json.dumps(dict(ok=False, error=str(exc)[:300]), ensure_ascii=False)

    @Slot(str, result=str)
    def startHarnessTask(self, prompt: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        try:
            res = self._services.start_harness_task(str(prompt or ""))
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                              ensure_ascii=False)
        if res.get("ok") and res.get("task_id"):
            self.harnessChanged.emit(str(res["task_id"]))
        return json.dumps(res, ensure_ascii=False)

    @Slot(str, result=str)
    def getHarnessState(self, task_id: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        return json.dumps(self._services.harness_state(str(task_id or "")),
                          ensure_ascii=False)

    @Slot(str, result=str)
    def getHarnessExecution(self, task_id: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        try:
            return json.dumps(self._services.harness_execution(str(task_id or "")),
                              ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                              ensure_ascii=False)

    @Slot(str, str, result=str)
    def exportAnalysisFile(self, filename: str, data: str) -> str:
        from .chart_exports import export_analysis_file

        try:
            path = export_analysis_file(filename, data)
        except (OSError, ValueError) as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)
        return json.dumps({"ok": True, "path": str(path)}, ensure_ascii=False)

    @Slot(str)
    def ensureAnalysisBackfill(self, version_id: str) -> None:
        """Switching versions should respect cached failures, unlike Retry."""
        if self._services is not None and version_id:
            try:
                self._services.start_analysis_backfill(version_id, force=False)
            except Exception:
                log.exception("Version analysis check failed")

    @Slot(str, result=str)
    def startAnalysisBackfill(self, version_id: str = "") -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        try:
            res = self._services.start_analysis_backfill(str(version_id or ""), force=True)
            return json.dumps(res, ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                              ensure_ascii=False)

    @Slot(result=str)
    def getLatestHarnessState(self) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        return json.dumps(self._services.harness_latest_state(), ensure_ascii=False)

    @Slot(result=str)
    def getActiveHarnessState(self) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        return json.dumps(self._services.harness_active_state(), ensure_ascii=False)

    @Slot(str, result=str)
    def activateHarnessTask(self, task_id: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        res = self._services.activate_harness_task(str(task_id or ""))
        if res.get("ok") and res.get("task_id"):
            self.harnessChanged.emit(str(res["task_id"]))
        return json.dumps(res, ensure_ascii=False)

    @Slot(result=str)
    def newHarnessConversation(self) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        return json.dumps(self._services.new_harness_conversation(), ensure_ascii=False)

    @Slot(str, str, result=str)
    def setHarnessDraft(self, project_id: str, text: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        return json.dumps(self._services.set_harness_draft(
            str(project_id or ""), str(text or "")), ensure_ascii=False)

    @Slot(str, result=str)
    def pauseHarnessTask(self, task_id: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        res = self._services.pause_harness_task(str(task_id or ""))
        if res.get("ok") and res.get("state"):
            self.harnessChanged.emit(str(task_id or ""))
        return json.dumps(res, ensure_ascii=False)

    @Slot(str, result=str)
    def stopHarnessTask(self, task_id: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        res = self._services.stop_harness_task(str(task_id or ""))
        if res.get("ok"):
            self.harnessChanged.emit(str(task_id or ""))
        return json.dumps(res, ensure_ascii=False)

    @Slot(str, str, result=str)
    def sendHarnessInstruction(self, task_id: str, text: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        res = self._services.send_harness_instruction(str(task_id or ""), str(text or ""))
        if res.get("ok") and res.get("task_id"):
            self.harnessChanged.emit(str(res.get("task_id")))
        return json.dumps(res, ensure_ascii=False)

    @Slot(str, str, result=str)
    def continueHarnessTask(self, task_id: str, text: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        res = self._services.continue_harness_task(str(task_id or ""), str(text or ""))
        if res.get("ok") and res.get("task_id"):
            self.harnessChanged.emit(str(res.get("task_id")))
        return json.dumps(res, ensure_ascii=False)

    @Slot(str, str, result=bool)
    def openHarnessPath(self, task_id: str, rel_path: str) -> bool:
        if self._services is None:
            return False
        return bool(self._services.open_harness_path(str(task_id or ""),
                                                     str(rel_path or "")))

    @Slot(result=str)
    def listHarnessTasks(self) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "tasks": []})
        return json.dumps(self._services.harness_list_tasks(), ensure_ascii=False)

    # ------------------------------------------------------------------ #
    # Multi-provider AI configuration
    # ------------------------------------------------------------------ #
    @Slot(result=str)
    def getProviders(self) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        return json.dumps(self._services.provider_state(), ensure_ascii=False)

    @Slot(str, result=str)
    def saveProvider(self, payload_json: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        try:
            payload = json.loads(payload_json or "{}")
        except ValueError as exc:
            return json.dumps({"ok": False, "error": str(exc)})
        return json.dumps(self._services.save_provider(payload), ensure_ascii=False)

    @Slot(str, result=str)
    def deleteProvider(self, provider_id: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        return json.dumps(self._services.delete_provider(str(provider_id or "")),
                          ensure_ascii=False)

    @Slot(str, bool, str, result=str)
    def setProviderEnabled(self, provider_id: str, enabled: bool,
                           model_id: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        return json.dumps(self._services.set_provider_enabled(
            str(provider_id or ""), bool(enabled), str(model_id or "")),
            ensure_ascii=False)

    @Slot(str, str, result=str)
    def setActiveModel(self, provider_id: str, model_id: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        return json.dumps(self._services.set_active_model(
            str(provider_id or ""), str(model_id or "")), ensure_ascii=False)

    @Slot(str, result=str)
    def testProvider(self, payload_json: str) -> str:
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        try:
            payload = json.loads(payload_json or "{}")
        except ValueError as exc:
            self.providerTestFinished.emit(False, json.dumps(
                {"ok": False, "error": str(exc)}, ensure_ascii=False))
            return json.dumps({"ok": False, "error": str(exc)})
        self._services.test_provider_async(payload)
        return json.dumps({"ok": True, "started": True})

    # ------------------------------------------------------------------ #
    # Design Contract v2 service (Phase 1) — single sync entry point
    # ------------------------------------------------------------------ #
    # NOTE: two str *arguments* plus a str result -> @Slot(str, str, result=str)
    @Slot(str, str, result=str)
    def contractCall(self, method: str, payload_json: str) -> str:
        """Dispatch a contract-service call. Always returns a JSON envelope:
        ``{"ok": bool, "error": str, "rev": int, "saved": bool, ...result}``.
        Mutating payloads carrying ``"save": true`` persist to the project.
        """
        if self._services is None:
            return json.dumps({"ok": False, "error": "桥接服务未就绪"})
        try:
            payload = json.loads(payload_json or "{}")
            if not isinstance(payload, dict):
                raise ValueError("payload 不是对象")
        except ValueError as exc:
            return json.dumps({"ok": False, "error": f"payload JSON 无效: {exc}"})
        result = self._services.contract_service_call(str(method or ""), payload)
        if result.get("ok") and result.get("_saved"):
            self.contractSaved.emit(True, result.get("saved_message", ""))
        clean = {k: v for k, v in result.items() if not k.startswith("_")}
        clean["saved"] = bool(result.get("_saved"))
        return json.dumps(clean, ensure_ascii=False)
