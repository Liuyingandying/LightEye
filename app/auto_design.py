# -*- coding: utf-8 -*-
"""Phase 3 single closed loop: Contract → Prompt → CLI → Worker → Zemax → decision.

This is the **only** execution entry point for an autonomous design run.  It
does not re-implement anything that already exists:

  Prompt     ``contract_service.generate_prompt`` (K3 compiler)
  CLI        ``agent_gateway.GatewayAgent`` (workspace/logs/timeout/cancel)
  Candidate  ``tools/agent_candidate_worker.py`` (r7 merit + r4 optimisation)
  Evaluation ``evaluation_service.EvaluationService`` + contract checks
  Decision   ``design_supervisor.decide`` (single round)

State machine (persisted to ``Workflows/<task>/agent_design.json``):

    PROMPT_READY → DISPATCHED → CLI_RUNNING → CLI_SUCCEEDED
    → CANDIDATE_RUNNING → CANDIDATE_READY → EVALUATING → DECIDED
    (any stage → FAILED / CANCELLED)

The CLI runs in a private host directory outside the user project and may only
write ``output/``.  It never edits a ZMX by hand: it writes a declarative plan
which the deterministic worker executes against the real ZOS-API.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import threading
from collections import deque
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from . import asset_guard, config, contract_service as CS
from . import design_supervisor as DS
from . import design_task as DT
from .agent_gateway import (CliResolver, GatewayAgent, LEVEL_L1_ASSET_PROTECTED,
                            STATUS_SUCCEEDED, sha256_file)
from .candidate_manager import CandidateManager
from .evaluation_service import EvaluationService, make_real_runners
from .provider import provider_from_settings, resolve_api_key
from .workflow_budget import BudgetError, BudgetManager
from .zcode_profiles import ZCodeProfileManager

ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = getattr(config, "TOOLS_DIR", ROOT / "tools")
CANDIDATE_WORKER = TOOLS_DIR / "agent_candidate_worker.py"
TERMINAL = ("CLI_SUCCEEDED", "CANDIDATE_READY", "DECIDED", "FAILED", "CANCELLED",
            "PAUSED")
OPTILAND_VENV = getattr(config, "OPTILAND_PYTHON",
                        ROOT.parent / "phase4_r2_oss" / "_work" / "optiland_venv"
                        / "Scripts" / "python.exe")
MICROSCOPE_PROFILES = ("microscope_wavefront", "microscope_mtf",
                       "microscope_balance", "microscope_wd")


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _atomic(path: Path, data: dict) -> None:
    DT.atomic_json(path, data)


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()



def _sha_text(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _tail(path: Path, n: int = 20) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return lines[-n:]


def _pid_is_zcode_cli(pid: int) -> bool:
    """True only when pid is a live node process running zcode.cjs -p."""
    if int(pid or 0) <= 0:
        return False
    try:
        import psutil
        p = psutil.Process(int(pid))
        if "node" not in (p.name() or "").lower():
            return False
        cmd = p.cmdline() or []
        joined = " ".join(cmd)
        return "zcode.cjs" in joined and "-p" in cmd
    except Exception:
        return False


def reconcile_stale_state(project_dir: str | Path, state: dict | None) -> dict | None:
    """Reconcile a persisted in-flight CLI state after an app crash/restart.

    Only states whose sole liveness witness is the tracked CLI pid are
    reconciled here.  If that process no longer exists (or the pid was reused
    by an unrelated program), the task is marked FAILED/RECOVERY, the original
    state is backed up, and dangling budget reservations are settled via
    BudgetManager.recover_task (launched calls are conservatively consumed).
    Completed / paused / terminal runs are returned unchanged.
    """
    if not isinstance(state, dict):
        return state
    st = str(state.get("state") or "")
    if st in TERMINAL:
        return state
    if st not in ("PROMPT_READY", "DISPATCHED", "CLI_RUNNING"):
        return state
    cli = dict(state.get("cli") or {})
    pid = int(cli.get("pid") or 0)
    if _pid_is_zcode_cli(pid):
        return state
    tid = str(state.get("task_id") or "")
    if not tid:
        return state
    wf = Path(project_dir).resolve() / "Workflows" / tid
    state_path = wf / "agent_design.json"
    backup = wf / "agent_design.before_recovery.json"
    try:
        if state_path.exists() and not backup.exists():
            shutil.copy2(state_path, backup)
    except Exception:
        pass
    out = dict(state)
    out["recovery"] = dict(out.get("recovery") or {})
    events = list(out["recovery"].get("events") or [])
    events.append({
        "event": "stale_inflight_reconciled", "at": _now(),
        "previous_state": st, "previous_stage": state.get("stage", ""),
        "cli_pid": pid, "reason": "CLI 进程已不存在（pid 为空、已退出或已被复用）",
    })
    out["recovery"]["events"] = events[-50:]
    out["state"] = "FAILED"
    out["stage"] = "RECOVERY"
    out["updated_at"] = _now()
    out["error"] = {
        "stage": "RECOVERY",
        "message": ("检测到上次运行在 CLI 阶段异常中断（进程已不存在）；"
                    "已保留既有证据并按规则结算悬挂预算"),
        "at": _now(),
    }
    cli["status"] = "INTERRUPTED_RECOVERED"
    cli["launched"] = bool(cli.get("launched"))
    cli["pid"] = pid
    out["cli"] = cli
    try:
        rec = BudgetManager(project_dir, policy={
            "limits": json.loads((wf / "task.json").read_text(
                encoding="utf-8")).get("compute_budget") or {}},
            task_id=tid).recover_task(tid)
        out["budget_recovery"] = rec
        events.append({"event": "budget_recovered", "at": _now(),
                       "consumed": rec.get("consumed", {}),
                       "released_total": rec.get("released_total", {})})
        out["recovery"]["events"] = events[-50:]
    except Exception as exc:  # noqa: BLE001
        out["budget_recovery"] = {"error": str(exc)[:300]}
    try:
        _atomic(state_path, out)
    except Exception:
        pass
    return out


class AutoDesignService(QObject):
    stateChanged = Signal(str)          # run_id
    finished = Signal(str, str)         # run_id, state
    evaluationDone = Signal(str, str)   # candidate_id, json

    def __init__(self, settings, project, task_id: str, env,
                 *, cli_spec=None, python_exe: str | None = None,
                 stop_after: str = "", require_model_lock: bool = True,
                 candidate_worker: Path | None = None,
                 evaluation_runner=None, host_root: Path | None = None,
                 optiland_python: str | None = None,
                 optiland_script: str | None = None,
                 max_rounds: int = 1, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.project = project
        self.task_id = task_id
        self.env = env
        self.cli_spec = cli_spec
        self.python_exe = str(python_exe or env.python_exe() or "")
        self.stop_after = stop_after
        self.require_model_lock = bool(require_model_lock)
        self.candidate_worker = Path(candidate_worker or CANDIDATE_WORKER).resolve()
        self.evaluation_runner = evaluation_runner
        self.optiland_python = optiland_python
        self.optiland_script = optiland_script
        self.max_rounds = max(1, int(max_rounds or 1))
        self.round = 0
        self.pause_requested = False
        self.parent_candidate_id = ""
        self.prev_context: dict = {}
        self._next_round_payload: tuple | None = None

        self.task = DT.load_task(project.path, task_id)
        self.contract = json.loads(
            Path(self.task["contract"]["path"]).read_text(encoding="utf-8"))
        self.task_root = Path(project.path) / "Workflows" / task_id
        self.original_seed = Path(self.task["seed"]["task_copy"])
        self.original_seed_sha = self.task["seed"]["sha256"]
        self.seed = self.original_seed
        self.seed_sha = self.original_seed_sha
        self.seed_bundle = Path(self.task["seed"].get("bundle") or self.seed.parent)
        self.round_bundle = self.seed_bundle
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.run_id = f"p3_{stamp}_{self.original_seed_sha[:8]}"
        self.base_host = ((Path(host_root) if host_root else
                           Path(config.LOCAL_APP_DIR) / "p3_agent_runs") / self.run_id)
        self.host = self.base_host
        self.evidence = self.task_root / "agent_design" / self.run_id
        self.artifacts = self.task_root / "artifacts"
        self.state_path = self.task_root / "agent_design.json"
        self.dispatch_path = self.host / "dispatch.json"
        self.log_lines: deque[str] = deque(maxlen=80)
        self.gateway: GatewayAgent | None = None
        self.gw_task = None
        self.evaluationDone.connect(self._on_evaluation_done)
        self.candidate_id = ""
        self.seed_candidate_id = ""
        self.eval_record: dict = {}
        self.decision: dict = {}
        limits = {}
        for k, v in (self.task.get("compute_budget") or {}).items():
            if k in ("llm_requests", "optimizations", "evaluations"):
                try:
                    limits[k] = int(v)
                except (TypeError, ValueError):
                    pass
        self.budget = BudgetManager(self.project.path, policy={"limits": limits},
                                    task_id=self.task_id)
        self._profile_manager = None
        self._profile_group = ""
        self._eval_started = False
        self.llm_rid = ""
        self.opt_rid = ""
        self.eval_rid = ""
        self.input_hashes: dict[str, str] = {}
        self.state: dict = {
            "schema": "oda.auto_design/3",
            "run_id": self.run_id, "task_id": task_id,
            "project_id": project.project_id,
            "state": "CREATED", "stage": "", "created_at": _now(),
            "updated_at": _now(), "error": {},
            "contract_sha256": _sha(Path(self.task["contract"]["path"])),
            "contract_rev": int(self.task["contract"].get("revision") or 0),
            "seed_sha256": self.seed_sha, "seed_path": str(self.seed),
            "original_seed_sha256": self.original_seed_sha,
            "round": 0, "max_rounds": self.max_rounds, "rounds": [],
            "parent_candidate_id": "", "best_candidate": {},
            "paused": False, "pause_requested": False,
            "recovery": {"attempts": 0, "events": []},
            "seed_check": self.task.get("seed_check", {}),
            "optimizable": self.task.get("optimizable", {}),
            "prompt": {}, "cli": {}, "candidate": {}, "evaluation": {},
            "version": {}, "decision": {}, "files": [], "log_tail": [],
            "artifacts": {},
        }
        if self.max_rounds > 1:
            self.state["recovery"]["events"].append(
                {"at": _now(), "event": "multi_round_enabled",
                 "max_rounds": self.max_rounds})

    # ------------------------------------------------------------------ #
    def _save(self) -> None:
        self.state["updated_at"] = _now()
        self.state["log_tail"] = list(self.log_lines)[-25:]
        try:
            _atomic(self.state_path, self.state)
        except OSError as exc:
            # A transient file lock must not abort the run; the next tick retries.
            self.log_lines.append(f"[state] 写入失败：{exc}"[:300])
            return
        self.stateChanged.emit(self.run_id)

    def _set(self, state: str, stage: str = "", error: dict | None = None) -> None:
        self.state["state"] = state
        if stage:
            self.state["stage"] = stage
        if error is not None:
            self.state["error"] = error
        self._save()
        self._sync_task_state(state)

    def _sync_task_state(self, state: str) -> None:
        """Mirror the run state into task.json (task is the run's index)."""
        try:
            path = self.task_root / "task.json"
            task = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        task["state"] = state
        task["run_id"] = self.run_id
        task["updated_at"] = _now()
        _atomic(path, task)

    # ------------------------------------------------------------------ #
    def _decision_root(self) -> Path:
        if self.max_rounds > 1 and self.round > 0:
            return self.artifacts / f"round_{self.round}"
        return self.artifacts

    def _fail(self, stage: str, message: str, **extra) -> None:
        if hasattr(self, "_timer"):
            self._timer.stop()
        self.state["error"] = {"stage": stage, "message": str(message)[:2000],
                               "at": _now(), **extra}
        cli = self.state.get("cli") or {}
        if cli.get("status") == "CLI_NOT_LAUNCHED" or cli.get("launched") is False:
            try:
                self.evidence.mkdir(parents=True, exist_ok=True)
                _atomic(self.evidence / "cli_not_launched.json", {
                    "schema": "oda.cli_not_launched/1",
                    "task_id": self.task_id, "run_id": self.run_id,
                    "round": self.round, "recorded_at": _now(),
                    "stage": stage, "reason": str(message)[:1000],
                    "cli": cli,
                    "prompt_compiled": bool(self.state.get("prompt")),
                    "prompt_sha256": (self.state.get("prompt") or {}).get("sha256", ""),
                    "note": "预算/前置检查在 CLI 启动前阻断；无真实 Z Code CLI 进程，"
                            "不得记作模型请求消耗或 CLI 成功",
                })
            except Exception:
                pass
        self._set("FAILED", stage)
        self._write_failure_decision(stage, message)
        self.finished.emit(self.run_id, "FAILED")

    def _write_failure_decision(self, stage: str, message: str) -> None:
        """A failed workflow still gets an explicit STOP decision on disk."""
        try:
            doc = {
                "schema": DS.SCHEMA, "run_id": self.run_id, "task_id": self.task_id,
                "round": self.round,
                "candidate_id": self.candidate_id,
                "seed_sha256": self.seed_sha,
                "candidate_sha256": (self.state.get("candidate") or {}).get(
                    "candidate_sha256", ""),
                "contract_rev": int(self.task["contract"].get("revision") or 0),
                "contract_sha256": self.state.get("contract_sha256", ""),
                "workflow_status": DS.WORKFLOW_FAIL,
                "design_status": DS.DESIGN_UNVERIFIED,
                "action": DS.ACTION_STOP,
                "reasons": [f"执行链在 {stage} 阶段失败：{str(message)[:600]}"],
                "unverified_items": [], "measured": {}, "changed_variables": {},
                "acceptance_basis": [], "quality_claim": "NOT_CLAIMED",
                "next_round_recommended": False, "decided_at": _now(),
            }
            self.decision = doc
            self.state["decision"] = doc
            DS.write_decision(self._decision_root(), doc)
            self._collect_artifacts()
        except Exception:  # noqa: BLE001 — never mask the original failure
            pass

    # ------------------------------------------------------------------ #
    def build_prompt(self) -> dict:
        seed_metrics = {}
        mp = self.round_bundle / "metrics.json"
        if not mp.exists():
            mp = self.task_root / "seed" / "metrics.json"
        if mp.exists():
            seed_metrics = json.loads(mp.read_text(encoding="utf-8"))
        mtf_freq = None
        cell = (self.contract.get("parameters") or {}).get("mtf_freq_lp_mm")
        if isinstance(cell, dict):
            try:
                mtf_freq = float(cell.get("value"))
            except (TypeError, ValueError):
                mtf_freq = None
        try:
            seed_measured = DS.seed_measured_from_bundle(self.round_bundle,
                                                         mtf_freq=mtf_freq)
        except Exception:
            seed_measured = {}
        self._seed_measured_for_prompt = seed_measured
        extra = self._output_contract()
        result = CS.generate_prompt(self.contract, "optimization",
                                    user_extra=extra)
        record = result["record"]
        pkg = {
            "schema": "oda.prompt_package/2",
            "task_id": self.task_id, "project_id": self.project.project_id,
            "run_id": self.run_id, "round": self.round,
            "max_rounds": self.max_rounds,
            "parent_candidate_id": self.parent_candidate_id,
            "previous_round": self.prev_context or None,
            "stage": "optimization",
            "contract_revision": self.contract.get("version", 0),
            "contract_sha256_file": _sha(Path(self.task["contract"]["path"])),
            "contract_sha256_prompt": record.get("contract_sha256", ""),
            "seed_sha256": self.seed_sha,
            "seed_measured": seed_measured,
            "seed_metrics": {k: (seed_metrics.get(k) if isinstance(seed_metrics, dict)
                                 else None) for k in
                             ("spot_worst_rms_um", "mtf_mid_worst_T",
                              "max_distortion_pct", "first_order",
                              "working_distance_mm", "tube_lens_focal_mm")},
            "allowed_variables": [v["id"] for v in
                                  (self.task.get("optimizable") or {}).get("variables", [])],
            "allowed_merit_profiles": (list(MICROSCOPE_PROFILES)
                                       if self.contract.get("system_class") == "microscope_objective"
                                       else ["rms_priority"]),
            "prompt_sha256": record.get("prompt_sha256", ""),
            "prompt_chars": len(result["markdown"]),
            "template_version": record.get("template_version", ""),
            "record": record,
            "note": "design brief + machine-readable output contract",
        }
        self.state["prompt"] = {
            "sha256": pkg["prompt_sha256"], "chars": pkg["prompt_chars"],
            "stage": "optimization", "template_version": pkg["template_version"],
            "package": str(self.evidence / "prompt_package.json"),
            "contract_sha256": pkg["contract_sha256_file"],
            "contract_revision": pkg["contract_revision"],
            "round": self.round,
            "parent_candidate_id": self.parent_candidate_id,
        }
        return {"markdown": result["markdown"], "package": pkg}

    def _seed_prompt_context(self) -> dict:
        """Build initial structure/prescription/material context from the Seed OSD."""
        osd = {}
        for base in (self.round_bundle, self.task_root / "seed"):
            p = Path(base) / "osd.json"
            if p.exists():
                try:
                    osd = json.loads(p.read_text(encoding="utf-8"))
                    break
                except (OSError, ValueError):
                    osd = {}
        sysd = osd.get("system") or {}
        surfaces = [s for s in (osd.get("surfaces") or []) if isinstance(s, dict)]
        glass_surfaces = [s for s in surfaces if str(s.get("material") or "").strip()]
        glasses = sorted({str(s.get("material")) for s in glass_surfaces})
        fields = sysd.get("fields") or []
        wls = sysd.get("wavelengths") or []
        aperture = sysd.get("aperture") or {}
        field_desc = ", ".join(
            f"{f.get('type')}={f.get('y')} mm" if str(f.get("type")) == "ObjectHeight"
            else str(f.get("y")) for f in fields)
        wl_desc = ", ".join(f"{w.get('nm')} nm" for w in wls)
        aspheric = [s.get("index") for s in surfaces
                    if s.get("asphere") or (s.get("conic") not in (None, 0, 0.0))]
        rows = ["| 面 | 注释 | 类型 | 半径/mm | 厚度/mm | 材料 | 半口径/mm | 标记 |",
                "|---:|---|---|---:|---:|---|---:|---|"]
        for s in surfaces:
            r = s.get("radius")
            try:
                r_txt = "∞" if s.get("is_plane") or r is None else f"{float(r):.6g}"
            except (TypeError, ValueError):
                r_txt = str(r)
            try:
                t_txt = f"{float(s.get('thickness') or 0.0):.6g}"
            except (TypeError, ValueError):
                t_txt = str(s.get("thickness"))
            mat = str(s.get("material") or "").strip() or "空气"
            try:
                sd_txt = f"{float(s.get('semi_diameter') or 0.0):.5g}"
            except (TypeError, ValueError):
                sd_txt = str(s.get("semi_diameter"))
            mark = "STOP" if s.get("is_stop") else ""
            rows.append(f"| {s.get('index')} | {s.get('comment') or ''} | {s.get('type') or ''} | "
                        f"{r_txt} | {t_txt} | {mat} | {sd_txt} | {mark} |")
        metrics = {}
        for base in (self.round_bundle, self.task_root / "seed"):
            p = Path(base) / "metrics.json"
            if p.exists():
                try:
                    metrics = json.loads(p.read_text(encoding="utf-8"))
                    break
                except (OSError, ValueError):
                    metrics = {}
        fo = metrics.get("first_order") or {}
        structure = {
            "n_surfaces": len(surfaces),
            "n_glass_surfaces": len(glass_surfaces),
            "n_elements": metrics.get("n_elements"),
            "stop_surface": sysd.get("stop_surface"),
            "aperture": aperture,
            "field_type": sysd.get("field_type"),
            "fields": field_desc,
            "wavelengths": wl_desc,
            "glasses": glasses,
            "aspheric_or_conic_surfaces": aspheric,
            "first_order": {k: fo.get(k) for k in
                            ("efl", "pmag", "enpd", "working_fno")},
            "total_track_mm": metrics.get("total_track_mm"),
            "working_distance_mm": metrics.get("working_distance_mm"),
            "cover_glass_mm": metrics.get("cover_glass_mm"),
            "tube_lens_focal_mm": metrics.get("tube_lens_focal_mm"),
        }
        return {"structure": structure, "prescription": "\n".join(rows),
                "osd_present": bool(surfaces)}

    def _output_contract(self) -> str:
        variables = [v["id"] for v in
                     (self.task.get("optimizable") or {}).get("variables", [])]
        var_line = ", ".join(variables)
        microscope = self.contract.get("system_class") == "microscope_objective"
        profiles = list(MICROSCOPE_PROFILES) if microscope else ["rms_priority"]
        default_profile = "microscope_mtf" if microscope else "rms_priority"
        profile_rules = (
            "- `merit_profile` 只能是以下之一：\n"
            "  - `microscope_wavefront`：保留 Seed 原生 OPDX 波前 + 厚度/倍率约束；\n"
            "  - `microscope_mtf`：追加合同 MTF 频率处的全视场、全波长 MTFT/MTFS 目标（优先用于 MTF 不达标）；\n"
            "  - `microscope_balance`：MTF 与工作距离厚度操作数折中；\n"
            "  - `microscope_wd`：提高工作距离厚度操作数权重（用于 WD 不达标）；\n"
            "  不得使用非本任务的 `rms_priority`，不得加入非合同频率的 MTF 操作数。"
            if microscope else
            "- `merit_profile` 只能是 `rms_priority`；"
        )
        retry = ""
        if self.prev_context:
            retry = (
                "\n## 上一轮真实结果（必须据此调整策略）\n\n"
                + json.dumps(self.prev_context, ensure_ascii=False, indent=1)[:4000]
                + "\n\n请针对失败/未验证项调整 merit_profile、变量集合或 perturb，"
                  "不要原样重复上一轮失败方案；保持用户明确的硬指标不变。\n"
            )
        contract_summary = {}
        for key, cell in ((self.contract.get("parameters") or {}).items()):
            if isinstance(cell, dict) and cell.get("value") not in (None, "", []):
                contract_summary[key] = {"value": cell.get("value"),
                                         "unit": cell.get("unit", ""),
                                         "source": cell.get("source", "")}
        seed_ctx = self._seed_prompt_context()
        st = seed_ctx["structure"]
        prescription = seed_ctx["prescription"]
        budget = self.task.get("compute_budget") or {}
        measured = getattr(self, "_seed_measured_for_prompt", {}) or {}
        goals = []
        if microscope:
            goals += [
                "1. 满足合同全部硬指标：NA、|倍率|、工作距离、盖玻片 0.17 mm、管镜焦距、"
                "合同波长；不得擅自修改用户指标。",
                "2. 提升合同频率处全视场最差 MTF（T/S，全波长加权）至合同下限以上；"
                "必要时通过工作距离操作数把物面到首片曲面顶点距离拉向合同目标。",
                "3. 保持一阶参数（NA、|倍率|、盖玻片、管镜）不退化；不得为了降低 RMS "
                "而破坏一阶参数或违反 Seed 原生中心/边缘厚度与倍率约束。",
                "4. 多轮时根据上一轮真实失败项调整 profile/变量集合，不要原样重复。",
            ]
        else:
            goals += [
                "1. 满足合同全部硬指标；不得擅自修改用户指标或放宽阈值。",
                "2. 在保持一阶参数与制造约束的前提下改善像质。",
                "3. 多轮时根据上一轮真实失败项调整方案，不要原样重复。",
            ]
        explain = "\n".join(f"- {g}" for g in goals)
        materials = st.get("glasses") or []
        material_txt = ", ".join(materials) if materials else "（OSD 未列出）"
        non_sphere_txt = ("无（全部标准球面/平面）" if not st.get("aspheric_or_conic_surfaces")
                          else str(st.get("aspheric_or_conic_surfaces")))
        return f"""## 自动任务上下文（与上文交互式提示冲突时，以本节与机器可读交付要求为准）

本任务为无人值守自动执行：不要向用户提问，不要等待确认，不要输出长篇分析；
初始结构、完整处方表、材料与合同目标已全部列在本节，**不要读取 input/seed.zmx**（UTF-16
大文件）或反复 Grep/Glob；不要用理论公式质疑 Seed 已实测通过的 pmag/管镜关系，一切以合同
硬指标与本轮 Seed 实测为准。禁止做多轮文件探索：不要用 Read/Grep/Glob 读取 seed.zmx 或整份
osd.json；上面的摘要已足够，直接写出 `output/candidate_plan.json`，完成后只回复 `PLAN_WRITTEN`。
本任务不是咨询。

当前轮次：第 {self.round} / {self.max_rounds} 轮；输入 Seed 是原始 Seed 或上一轮候选。
合同 REV {self.contract.get('version', 0)}；Seed SHA256 `{self.seed_sha}`。
可读输入（相对当前工作目录）：`input/seed.zmx`、`input/contract.json`、
`input/metrics.json`、`input/osd.json`、`input/candidate_plan.schema.json`。

### 初始系统与结构（来自 Seed OSD，真实 Zemax 数据）

- 表面数 / 含玻璃表面数 / 元件数：{st.get('n_surfaces')} / {st.get('n_glass_surfaces')} / {st.get('n_elements')}
- 光阑面：{st.get('stop_surface')}；孔径：{json.dumps(st.get('aperture'), ensure_ascii=False)}
- 视场定义 / 视场：{st.get('field_type')} / {st.get('fields')}
- 波长：{st.get('wavelengths')}
- 使用玻璃：{material_txt}
- 非球面/锥面：{non_sphere_txt}
- 一阶量（Seed 实测）：{json.dumps(st.get('first_order'), ensure_ascii=False)}
- 总长：{st.get('total_track_mm')} mm；工作距离（物面到首片曲面顶点）：{st.get('working_distance_mm')} mm；
  盖玻片：{st.get('cover_glass_mm')} mm；管镜焦距：{st.get('tube_lens_focal_mm')} mm

### 初始处方（当前轮输入 Seed 的 Surface / Lens Data 摘要）

{prescription}

### 可优化变量白名单（共 {len(variables)} 个；Agent 只能从中选择，至少 1 个）

{var_line}

### 材料与结构约束

- 玻璃材料固定在 Seed 的既有材料（{material_txt}）；本轮 Worker 仅允许修改白名单内的曲率半径与厚度，不做玻璃替换。
- 盖玻片厚度固定为合同值 0.17 mm（N-BK7），不在白名单，不得修改；只允许改变盖玻片后的空气间隔以达到工作距离目标。
- 保留 Seed 原生中心/边缘厚度、倍率与波前约束；不要引入负厚度、零厚度或越界曲率。

### 本轮设计范围（诚实边界）

- 本流程的范围是 **Seed-based optimization（基于 Seed 的优化）**：Agent 在现有 Seed 结构上决定优化变量子集、Merit Profile、权重/目标覆盖、局部优化或受控扰动与时间上限。
- 本轮**不生成新光学架构、不增删镜片、不替换玻璃材料**；不得通过改变变量数量宣称为架构生成。所有合同硬指标保持不变，独立评价仍以 Contract 原文为准。

### 像质评价与验收口径（独立复测）

- 合同硬检查项（唯一 PASS/FAIL 依据）：{json.dumps(contract_summary, ensure_ascii=False)}
- Seed 当前真实 Zemax 实测摘要：{json.dumps(measured, ensure_ascii=False)}
- MTF 口径：合同频率处全视场最差切向/弧向 FFT MTF，全波长按模型权重合并；Zemax 独立采集
  S_256x256 与 Optiland FFTMTF 同频率对照；跨引擎不一致标 INCOMPARABLE，不得当作 PASS。
- 同时核对 Spot RMS、波前、畸变、色差与工作距离；任何阈值不得放宽。

### 优化目标与优先级

{explain}

### 计算预算与执行限制

- 任务预算：{json.dumps(budget, ensure_ascii=False)}；当前是第 {self.round}/{self.max_rounds} 轮。
- 每轮 1 次 Agent 计划、1 次 ZOS-API 优化、1 次独立评价；LocalOptimization 单轮超时秒数写入 `timeout_seconds`（30–300，建议 240）。
- 只能生成声明式计划；禁止用 Bash/Write 修改 ZMX、Seed、合同或输入文件；优化由独立 Worker 执行。

### 交付要求

唯一允许写出的文件：`output/candidate_plan.json`（纯 JSON，无 Markdown 代码围栏，无解释文字）。
schema 必须为 `oda.agent_design_plan/1`：

{{
  "schema": "oda.agent_design_plan/1",
  "base_seed_sha256": "{self.seed_sha}",
  "action": "optimize",
  "merit_profile": "{default_profile}",
  "variables": [{", ".join(json.dumps(v) for v in variables)}],
  "timeout_seconds": 240,
  "merit_overrides": {{}},
  "rationale": "基于 contract、metrics 与上轮结果选择变量/profile 的理由（<=500字）",
  "expected_tradeoff": "像质、工作距离、制造约束的权衡",
  "risks": ["风险1", "风险2"]
}}

约束：
- `variables` 只能从 {var_line} 中选；这是本项目允许修改的全部变量；盖玻片厚度不在白名单；
- `action` 只能是 `optimize`（局部优化）或 `perturb`（受控扰动）；
- timeout_seconds 范围 30–300；
{profile_rules}
- 可选 `merit_overrides`（对象，字段全部可选；Worker 会真实传入 r7 并在候选报告中回显核验，不得静默忽略）：
  - `mtf_weight`：0–100，MTFT/MTFS 操作数权重；0 表示关闭附加 MTF 目标；
  - `mtf_target`：0.05–1.0，优化期 MTF 目标值（不改变合同 PASS/FAIL 阈值）；
  - `wd_weight`：0–100，TTHI 工作距离操作数权重；0 表示关闭；
  - `constraint_scale`：0.25–50，相对 Seed 缩放 CTGT/CTLT/ETGT/PMAG/REAY 原生约束权重（不修改 OPDX 波形项与硬指标）。
- `base_seed_sha256` 必须与输入 Seed 完全一致（{self.seed_sha}）；
- 若选择 `perturb`，必须额外给 `"perturb": {{"S2_R": 2.0}}`，幅度 |pct|<=10；
- 禁止使用 Bash；禁止写 `input/` 或其他任何路径；不要声称已经完成优化，优化由 Worker 执行并独立复测。
{retry}
完成后只回复：`PLAN_WRITTEN`。"""

    def _begin_round(self, seed_path: Path, bundle_dir: Path | None,
                     parent_candidate_id: str, prev_context: dict | None) -> None:
        self.round += 1
        self.seed = Path(seed_path).resolve()
        self.seed_sha = _sha(self.seed)
        self.round_bundle = Path(bundle_dir).resolve() if bundle_dir else self.seed.parent
        self.parent_candidate_id = str(parent_candidate_id or "")
        self.prev_context = dict(prev_context or {})
        if self.max_rounds > 1:
            self.host = self.base_host / f"round_{self.round}"
            self.evidence = (self.task_root / "agent_design" /
                             f"{self.run_id}_round{self.round}")
        else:
            self.host = self.base_host
            self.evidence = self.task_root / "agent_design" / self.run_id
        self.dispatch_path = self.host / "dispatch.json"
        self.gateway = None
        self.gw_task = None
        self.parent_candidate_id = str(parent_candidate_id or "") if self.round > 1 \
            else str(parent_candidate_id or "")
        self.candidate_id = ""
        self.seed_candidate_id = str(parent_candidate_id or "")
        self.eval_record = {}
        self.decision = {}
        self.llm_rid = self.opt_rid = self.eval_rid = ""
        self.input_hashes = {}
        self._next_round_payload = None
        self.state.update({
            "round": self.round, "state": "CREATED", "stage": "",
            "error": {}, "paused": False, "pause_requested": bool(self.pause_requested),
            "seed_sha256": self.seed_sha, "seed_path": str(self.seed),
            "parent_candidate_id": self.parent_candidate_id,
            "prompt": {}, "cli": {}, "candidate": {}, "evaluation": {},
            "version": {}, "decision": {}, "files": [],
            "previous_round": self.prev_context or None,
        })

    def start(self) -> dict:
        if self.round > 0:
            return self._launch_round()
        self.budget.recover_task(self.task_id)
        self._begin_round(self.original_seed, self.seed_bundle, "", None)
        need_rounds = max(1, self.max_rounds - self.round + 1)
        required = {k: need_rounds for k in
                    ("llm_requests", "optimizations", "evaluations")}
        pre = self.budget.preflight(required)
        self.state["budget_preflight"] = pre
        if not pre.get("ok"):
            self.state["cli"] = {
                "status": "CLI_NOT_LAUNCHED", "launched": False,
                "reason": pre.get("message", ""),
                "budget_preflight": pre,
            }
            self._fail("DISPATCH", pre.get("message") or "预算不足",
                       cli_status="CLI_NOT_LAUNCHED", budget_preflight=pre)
            return self.get_state()
        return self._launch_round()

    def _release_llm(self, reason: str = "") -> None:
        if self.llm_rid:
            try:
                self.budget.release(self.llm_rid, reason=reason)
            except Exception:
                pass
            self.llm_rid = ""

    def _cleanup_profile(self, reason: str = "") -> None:
        if self._profile_manager is not None and self._profile_group:
            try:
                res = self._profile_manager.cleanup(self._profile_group)
                if reason:
                    res["reason"] = reason
                self.log_lines.append(
                    f"[profile] cleanup {res.get('removed')} {reason}"[:300])
            except Exception:
                pass

    def _launch_round(self) -> dict:
        # Reserve the LLM request before compiling/staging/preparing a profile.
        # A task that never launches the CLI must not consume budget.
        try:
            self.llm_rid = self.budget.reserve(
                "llm_requests", 1,
                key=f"{self.run_id}:round_{self.round}:llm",
                run_id=self.run_id)
        except BudgetError as exc:
            self.state["cli"] = {
                "status": "CLI_NOT_LAUNCHED", "launched": False,
                "reason": str(exc), "budget_preflight": self.budget.preflight(),
            }
            self._fail("DISPATCH", str(exc), cli_status="CLI_NOT_LAUNCHED")
            return self.get_state()
        try:
            built = self.build_prompt()
        except Exception as exc:  # noqa: BLE001
            self._release_llm("prompt_compile_failed")
            self._fail("PROMPT", f"Prompt 编译失败：{exc}")
            return self.get_state()
        prompt = built["markdown"]
        pkg = built["package"]
        self._set("PROMPT_READY", "PROMPT")
        self.evidence.mkdir(parents=True, exist_ok=True)
        _atomic(self.evidence / "prompt_package.json", pkg)
        prompt_file = self.evidence / "prompt.md"
        prompt_file.write_text(prompt, encoding="utf-8", newline="\n")
        prompt_input_sha = sha256_file(prompt_file)
        if prompt_input_sha != pkg["prompt_sha256"]:
            self._release_llm("prompt_hash_mismatch")
            self._fail("PROMPT", "提示词文件 SHA 与编译记录不一致")
            return self.get_state()

        staging = self.host / "_staging"
        staging.mkdir(parents=True, exist_ok=True)
        seed_copy = staging / "seed.zmx"
        shutil.copy2(self.seed, seed_copy)
        try:
            guard = asset_guard.protect_readonly(seed_copy)
            verified = asset_guard.verify_readonly(seed_copy, self.seed_sha)
        except asset_guard.AssetError as exc:
            self._release_llm("asset_guard_failed")
            self._fail("PROMPT", f"Seed 资产保护失败：{exc}")
            return self.get_state()
        files = [seed_copy, Path(self.task["contract"]["path"])]
        for name in ("metrics.json", "osd.json"):
            p = self.round_bundle / name
            if not p.exists():
                p = self.task_root / "seed" / name
            if p.exists():
                files.append(p)
        schema_path = staging / "candidate_plan.schema.json"
        _atomic(schema_path, {
            "schema": "oda.agent_design_plan/1",
            "allowed_variables": self.task.get("optimizable", {}),
            "required": ["schema", "base_seed_sha256", "action", "variables"],
            "plan_fields": {
                "optimization_fields": ["action", "merit_profile", "variables",
                                        "perturb", "timeout_seconds", "merit_overrides"],
                "merit_overrides": {
                    "mtf_weight": "float 0..100", "mtf_target": "float 0.05..1.0",
                    "wd_weight": "float 0..100", "constraint_scale": "float 0.25..50",
                },
                "scope": "seed_based_optimization",
            },
        })
        files.append(schema_path)
        pkg_path = staging / "prompt_package.json"
        _atomic(pkg_path, pkg)
        files.append(pkg_path)
        self.input_hashes = {p.name: sha256_file(p) for p in files}

        provider = None
        profile = None
        manager = None
        self._profile_manager = None
        self._profile_group = ""
        if self.require_model_lock:
            provider = provider_from_settings(self.settings)
            key = resolve_api_key(self.settings)
            if provider is None or not key:
                self._release_llm("provider_not_configured")
                self._fail("PROMPT", "Provider/凭据未配置，无法启动真实 CLI")
                return self.get_state()
            manager = ZCodeProfileManager(self.host / "profiles")
            group = "P3_" + "".join(ch for ch in self.run_id
                                    if ch.isalnum() or ch in "_-")[:24] + f"_r{self.round}"
            self._profile_manager = manager
            self._profile_group = group
            try:
                profile = manager.prepare_for_run(
                    group, provider, key,
                    preset=f"{provider.provider_id}/{provider.model_id}",
                    provider_display_name=provider.provider_id)
            except Exception as exc:  # noqa: BLE001
                self._cleanup_profile("profile_prepare_failed")
                self._release_llm("profile_prepare_failed")
                self._fail("PROMPT", f"Provider Profile 准备失败：{exc}")
                return self.get_state()
        spec = self.cli_spec or CliResolver.resolve(self.settings.data)
        if spec is None:
            self._cleanup_profile("cli_not_found")
            self._release_llm("cli_not_found")
            self._fail("PROMPT", "Z Code CLI 不可用（未找到 node/zcode.cjs）")
            return self.get_state()
        self.gateway = GatewayAgent(spec, parent=self)
        self.gateway.statusChanged.connect(self._on_status)
        self.gateway.logLine.connect(self._on_log)
        self.gateway.taskFinished.connect(self._on_gw_finished)
        attestation = {
            "asset_protection_verified": bool(
                verified.get("asset_protection_verified")),
            "protected_roots": [str(self.host / "AgentRuns" / self.run_id / "input"),
                                str(staging)],
            "bash_denied": True,
            "seed_sha256": self.seed_sha,
            "mechanism": "read-only file attribute + SHA256; not an OS sandbox",
        }
        # Bounded per-call CLI timeout.  Real provider latency can exceed
        # 10 minutes; 1500s leaves headroom while remaining an explicit cap.
        cli_timeout = 1500
        try:
            if self.settings is not None:
                raw_timeout = self.settings.get("design.cli_timeout_seconds", 1500)
                if raw_timeout not in (None, ""):
                    cli_timeout = max(120, min(3600, int(raw_timeout)))
        except Exception:
            cli_timeout = 1500
        try:
            self.gw_task = self.gateway.start_task(
                self.host, f"{self.project.project_id}:{self.task_id}", prompt,
                mode="edit", timeout_seconds=cli_timeout,
                level=LEVEL_L1_ASSET_PROTECTED, task_id=self.run_id,
                disallowed_tools=["Bash", "NotebookEdit", "Agent"],
                input_files=files, protected_input_names=["seed.zmx"],
                provider=provider, profile=profile, profile_manager=manager,
                require_model_lock=self.require_model_lock,
                isolation_attestation=attestation,
                prompt_compilation_id=pkg["prompt_sha256"],
                contract_revision=self.contract.get("version", 0))
        except Exception as exc:  # noqa: BLE001
            self._cleanup_profile("gateway_start_failed")
            self._release_llm("gateway_start_failed")
            self.state["cli"] = {
                "status": "CLI_NOT_LAUNCHED", "launched": False,
                "reason": str(exc),
            }
            self._fail("DISPATCH", f"Gateway 启动失败：{exc}",
                       cli_status="CLI_NOT_LAUNCHED")
            return self.get_state()
        pid = int(getattr(self.gw_task, "pid", 0) or 0)
        if pid <= 0:
            proc = getattr(self.gw_task, "proc", None)
            try:
                pid = int(proc.processId() if proc is not None else 0)
            except Exception:
                pid = 0
        argv = spec.argv(prompt, self.gw_task.workspace.root, "edit",
                         disallowed_tools=["Bash", "NotebookEdit", "Agent"])
        # Verify the exact prompt string passed on the CLI argv is the
        # compiled prompt (same SHA as prompt.md and prompt_package).
        arg_prompt = ""
        for a in argv:
            if a == prompt:
                arg_prompt = a
                break
        prompt_arg_sha = _sha_text(arg_prompt) if arg_prompt else ""
        if not prompt_arg_sha or prompt_arg_sha != pkg["prompt_sha256"]:
            try:
                self.gateway.cancel_task(self.run_id)
            except Exception:
                pass
            self._cleanup_profile("prompt_argv_mismatch")
            self._release_llm("prompt_argv_mismatch")
            self._fail("DISPATCH", "CLI argv 中的提示词 SHA 与编译记录不一致")
            return self.get_state()
        public_argv = [("<prompt:%d chars sha:%s>"
                        % (len(prompt), pkg["prompt_sha256"][:16]))
                       if x == prompt else x for x in argv]
        dispatch = {
            "schema": "oda.agent_dispatch/3", "run_id": self.run_id,
            "round": self.round,
            "task_id": self.task_id, "project_id": self.project.project_id,
            "argv": [str(x) for x in argv], "exe": spec.exe,
            "cli_version": spec.version, "cli_entry_sha256": spec.entry_sha256,
            "cwd": str(self.gw_task.workspace.root),
            "mode": "edit", "level": LEVEL_L1_ASSET_PROTECTED,
            "pid": pid,
            "prompt_sha256": pkg["prompt_sha256"],
            "prompt_arg_sha256": prompt_arg_sha,
            "prompt_input_file_sha256": prompt_input_sha,
            "contract_revision": pkg["contract_revision"],
            "contract_sha256": self.state["contract_sha256"],
            "seed_sha256": self.seed_sha,
            "provider": provider.to_json() if provider else None,
            "profile_group": getattr(profile, "group", ""),
            "timeout_seconds": cli_timeout,
            "started_at": _now(),
        }
        _atomic(self.dispatch_path, dispatch)
        if self.llm_rid:
            self.budget.mark_launched(self.llm_rid, pid=pid,
                                      detail=f"zcode pid={pid} round={self.round}")
        self.state["cli"] = {
            "run_id": self.run_id, "pid": pid,
            "launched": True,
            "version": spec.version, "entry_sha256": spec.entry_sha256,
            "exe": spec.exe, "base_args": spec.base_args,
            "mode": "edit",
            "argv": public_argv, "dispatch": str(self.dispatch_path),
            "task_json": str(self.gw_task.workspace.root / "task.json"),
            "logs": str(self.gw_task.workspace.root / "logs"),
            "status": "RUNNING",
            "prompt_sha256": pkg["prompt_sha256"],
            "prompt_arg_sha256": prompt_arg_sha,
            "prompt_input_file_sha256": prompt_input_sha,
            "provider": provider.to_json() if provider else None,
            "profile_group": getattr(profile, "group", ""),
            "guard": guard,
        }
        self._set("DISPATCHED", "CLI")
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._flush)
        self._timer.start(2000)
        return self.get_state()

    def _flush(self) -> None:
        if self.state["state"] not in TERMINAL:
            self._save()

    # ------------------------------------------------------------------ #
    def _on_status(self, task_id: str, status: str) -> None:
        if task_id != self.run_id:
            return
        self.state.setdefault("cli", {})["status"] = status
        if status == "RUNNING":
            self._set("CLI_RUNNING", "CLI")
        else:
            self._save()

    def _on_log(self, task_id: str, stream: str, line: str) -> None:
        if task_id == self.run_id:
            self.log_lines.append(f"[{stream}] {line}"[:500])

    def _flush(self) -> None:
        if self.state["state"] not in TERMINAL:
            self._save()

    # ------------------------------------------------------------------ #
    def _on_status(self, task_id: str, status: str) -> None:
        if task_id != self.run_id:
            return
        self.state.setdefault("cli", {})["status"] = status
        if status == "RUNNING":
            self._set("CLI_RUNNING", "CLI")
        else:
            self._save()

    def _on_log(self, task_id: str, stream: str, line: str) -> None:
        if task_id == self.run_id:
            self.log_lines.append(f"[{stream}] {line}"[:500])

    def _on_gw_finished(self, task_id: str) -> None:
        if task_id != self.run_id or self.gw_task is None:
            return
        task = self.gw_task
        launched = bool(getattr(task, "pid", 0) or getattr(task, "started_at", ""))
        if self.llm_rid:
            if launched:
                self.budget.commit(self.llm_rid, 1,
                                   outcome=str(task.final_status),
                                   detail=f"CLI launched pid={getattr(task, 'pid', 0)} "
                                          f"exit={getattr(task, 'exit_code', None)}")
            else:
                self.budget.release(self.llm_rid,
                                    reason=f"cli_not_launched:{task.final_status}")
            self.llm_rid = ""
        self.state.setdefault("cli", {})["launched"] = launched
        for name, digest in self.input_hashes.items():
            p = task.workspace.input_dir / name
            if not p.exists() or sha256_file(p) != digest:
                self._fail("CLI", f"CLI 修改或删除了输入文件：{name}")
                return
        self.state["cli"].update({
            "status": task.final_status, "exit_code": task.exit_code,
            "session_id": (task.summary or {}).get("sessionId", ""),
            "summary": task.summary, "model_check": task.model_check,
            "finished_at": task.finished_at,
            "stdout_log": str(task.workspace.stdout_log),
            "stderr_log": str(task.workspace.stderr_log),
        })
        self._persist_cli_evidence(task)
        if task.final_status != STATUS_SUCCEEDED:
            self._fail("CLI", f"CLI 终态 {task.final_status}（exit={task.exit_code}）："
                              + " | ".join(_tail(task.workspace.stderr_log, 6))[:1200])
            return
        plan = task.workspace.output_dir / "candidate_plan.json"
        if not plan.exists():
            found = sorted(task.workspace.output_dir.glob("*.json"))
            plan = found[0] if found else plan
        if not plan.exists() or plan.stat().st_size < 20:
            self._fail("CLI", "CLI 成功退出但没有 output/candidate_plan.json；"
                              "仅有建议不算设计完成")
            return
        try:
            raw = plan.read_text(encoding="utf-8", errors="replace")
            start, end = raw.find("{"), raw.rfind("}")
            parsed = json.loads(raw[start:end + 1])
        except Exception as exc:  # noqa: BLE001
            self._fail("CLI", f"CLI 计划不是合法 JSON：{exc}")
            return
        self.state["candidate"]["plan"] = str(plan)
        self.state["candidate"]["plan_sha256"] = _sha(plan)
        self.state["candidate"]["plan_schema"] = parsed.get("schema", "")
        self.state["candidate"]["plan_profile"] = parsed.get("merit_profile", "")
        self.state["candidate"]["plan_variables"] = parsed.get("variables") or []
        self.state["candidate"]["plan_validated_by_worker"] = False
        self._copy(plan, self.evidence / "candidate_plan.json")
        try:
            self._persist_cli_evidence(task)
        except Exception:
            pass
        self._set("CLI_SUCCEEDED", "PLAN")
        if self.stop_after in ("cli", "plan"):
            self._finish("CLI_SUCCEEDED")
            return
        self._run_candidate_worker(plan)

    def _persist_cli_evidence(self, task) -> None:
        dest = self.evidence / "cli"
        dest.mkdir(parents=True, exist_ok=True)
        for p in (task.workspace.root / "task.json",
                  task.workspace.root / "manifest.json",
                  task.workspace.stdout_log, task.workspace.stderr_log,
                  task.workspace.input_dir / "prompt.md",
                  task.workspace.input_dir / "prompt_package.json"):
            if p.exists():
                self._copy(p, dest / p.name)
        if self.dispatch_path.exists():
            self._copy(self.dispatch_path, dest / "dispatch.json")
        try:
            cli = dict(self.state.get("cli") or {})
            dispatch = {}
            if self.dispatch_path.exists():
                dispatch = json.loads(self.dispatch_path.read_text(encoding="utf-8"))
            cli["dispatch"] = dispatch
            cli["candidate_plan"] = {
                "path": (self.state.get("candidate") or {}).get("plan", ""),
                "sha256": (self.state.get("candidate") or {}).get("plan_sha256", ""),
                "schema": (self.state.get("candidate") or {}).get("plan_schema", ""),
                "profile": (self.state.get("candidate") or {}).get("plan_profile", ""),
            }
            cli["cli_evidence_file"] = str(dest / "cli_evidence.json")
            _atomic(dest / "cli_evidence.json", {
                "schema": "oda.cli_evidence/1",
                "task_id": self.task_id, "run_id": self.run_id,
                "round": self.round, "captured_at": _now(),
                "node_exe": dispatch.get("exe") or cli.get("exe", ""),
                "zcode_cjs": (dispatch.get("argv") or [""])[0]
                if dispatch.get("argv") else (cli.get("base_args") or [""])[0],
                "cli_version": cli.get("version") or dispatch.get("cli_version", ""),
                "entry_sha256": cli.get("entry_sha256", ""),
                "mode": dispatch.get("mode") or cli.get("mode", ""),
                "cwd": dispatch.get("cwd", ""),
                "pid": dispatch.get("pid") or cli.get("pid", 0),
                "started_at": dispatch.get("started_at", ""),
                "finished_at": cli.get("finished_at", ""),
                "exit_code": cli.get("exit_code"),
                "final_status": cli.get("status", ""),
                "launched": cli.get("launched", False),
                "prompt_sha256": cli.get("prompt_sha256", ""),
                "prompt_arg_sha256": cli.get("prompt_arg_sha256", ""),
                "prompt_input_file_sha256": cli.get("prompt_input_file_sha256", ""),
                "plan_sha256": (self.state.get("candidate") or {}).get("plan_sha256", ""),
                "plan_path": (self.state.get("candidate") or {}).get("plan", ""),
                "session_id": cli.get("session_id", ""),
                "summary": cli.get("summary", {}),
                "stderr": _tail(task.workspace.stderr_log, 20),
                "stdout_file": str(task.workspace.stdout_log),
                "stderr_file": str(task.workspace.stderr_log),
                "provider": cli.get("provider") or dispatch.get("provider"),
                "profile_group": cli.get("profile_group", ""),
                "model_check": cli.get("model_check", {}),
                "argv_public": cli.get("argv", []),
            })
        except Exception as exc:  # noqa: BLE001
            self.log_lines.append(f"[cli_evidence] {exc}"[:200])
        self._record_files(dest)

    # ------------------------------------------------------------------ #
    def _run_candidate_worker(self, plan: Path) -> None:
        out = self.host / "candidate"
        if out.exists():
            self._fail("CANDIDATE", f"候选输出目录已存在：{out}")
            return
        try:
            self.opt_rid = self.budget.reserve(
                "optimizations", 1,
                key=f"{self.run_id}:round_{self.round}:opt",
                run_id=self.run_id)
        except Exception as exc:  # noqa: BLE001
            self._fail("CANDIDATE", f"优化预算不足：{exc}")
            return
        if not self.python_exe or not Path(self.python_exe).exists():
            if self.opt_rid:
                self.budget.release(self.opt_rid)
                self.opt_rid = ""
            self._fail("CANDIDATE", f"Python 不可用：{self.python_exe}")
            return
        var_spec = self.host / "optimizable_variables.json"
        var_doc = dict(self.task.get("optimizable") or {})
        params = self.contract.get("parameters") or {}

        def _pval(k):
            cell = params.get(k)
            return cell.get("value") if isinstance(cell, dict) else None

        var_doc["contract_targets"] = {
            "system_class": self.contract.get("system_class", ""),
            "mtf_freq_lp_mm": _pval("mtf_freq_lp_mm"),
            "mtf_min": _pval("mtf_min"),
            "working_distance_mm": _pval("working_distance_mm"),
        }
        _atomic(var_spec, var_doc)
        log_path = self.host / "candidate_worker.log"
        self._cand_log = open(log_path, "ab")
        proc = QProcess(self)
        self._cand_proc = proc
        proc.setProgram(self.python_exe)
        proc.setArguments(["-X", "utf8", str(self.candidate_worker),
                           "--seed", str(self.gw_task.workspace.input_dir / "seed.zmx"),
                           "--plan", str(plan), "--out-dir", str(out),
                           "--var-spec", str(var_spec),
                           "--python", self.python_exe, "--timeout", "300"])
        proc.setWorkingDirectory(str(self.host))
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        proc.readyReadStandardOutput.connect(
            lambda: self._cand_log.write(bytes(proc.readAllStandardOutput())))
        proc.finished.connect(self._on_candidate_finished)
        proc.errorOccurred.connect(self._on_candidate_error)
        proc.start()
        self._set("CANDIDATE_RUNNING", "CANDIDATE")

    def _close_cand_log(self) -> None:
        try:
            self._cand_log.close()
        except Exception:
            pass

    def _on_candidate_error(self, err) -> None:
        self._close_cand_log()
        if self.opt_rid:
            self.budget.release(self.opt_rid, reason=f"worker_start_failed:{err}")
            self.opt_rid = ""
        if self.state.get("state") in ("FAILED", "CANCELLED"):
            return
        self._fail("CANDIDATE", f"候选 Worker 启动失败：{err}")

    def _on_candidate_finished(self, code, _status) -> None:
        self._close_cand_log()
        if self.opt_rid:
            self.budget.commit(self.opt_rid, 1, outcome=f"worker_exit={code}",
                               detail="candidate worker launched and finished")
            self.opt_rid = ""
        if self.state.get("state") in ("FAILED", "CANCELLED"):
            return
        report_path = self.host / "candidate" / "candidate_report.json"
        if code != 0 or not report_path.exists():
            tail = _tail(self.host / "candidate_worker.log", 8)
            self._fail("CANDIDATE", f"候选 Worker 失败（exit={code}）："
                                    + " | ".join(tail)[:1200])
            return
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if report.get("status") != "SUCCEEDED":
            self._fail("CANDIDATE", report.get("error", "候选 Worker 未成功"))
            return
        candidate = Path(report["candidate"])
        if not candidate.exists() or _sha(candidate) != report["candidate_sha256"]:
            self._fail("CANDIDATE", "候选 ZMX 缺失或哈希不一致")
            return
        if report["candidate_sha256"] == self.seed_sha:
            self._fail("CANDIDATE", "候选与 Seed 字节相同：拒绝复制件")
            return
        mgr = CandidateManager(self.project.path)
        seed_cid = self.parent_candidate_id or self._ensure_seed_candidate(mgr)
        existing = [c for c in mgr.list()
                    if c.get("creation_method") == "agent_design"
                    and c.get("candidate_zmx_sha256") == report["candidate_sha256"]
                    and c.get("strategy_id") == self.run_id
                    and c.get("task_id") == self.task_id]
        cand = existing[-1] if existing else mgr.derive(
            seed_cid, candidate, method="agent_design",
            reason=(f"Phase 3.2 round {self.round} Agent plan ("
                    f"{(self.state.get('candidate') or {}).get('plan_schema', '')}) "
                    "executed by the deterministic Zemax worker"
                    if self.max_rounds > 1 else
                    "Phase 3 Agent plan executed by the deterministic Zemax worker"),
            strategy_id=self.run_id, optimization_run_id=self.run_id)
        mgr.link_task(cand["candidate_id"], self.task_id)
        self.candidate_id = cand["candidate_id"]
        self.seed_candidate_id = seed_cid
        self.state["candidate"].update({
            "candidate_id": cand["candidate_id"],
            "round": self.round,
            "candidate_sha256": cand["candidate_zmx_sha256"],
            "candidate_zmx": str(Path(cand["candidate_zmx"]).resolve()),
            "parent_candidate_id": seed_cid,
            "lineage": cand.get("lineage", []),
            "changed_variables": report.get("changed_variables", {}),
            "n_changed_variables": report.get("n_changed_variables", 0),
            "worker_report": str(report_path.resolve()),
            "plan_validated_by_worker": True,
            "plan_profile": (self.state.get("candidate") or {}).get("plan_profile"),
            "merit_initial": report.get("merit_initial"),
            "merit_final": report.get("merit_final"),
            "optimizer_partial": bool(report.get("optimizer_partial")),
            "design_scope": report.get("design_scope", "seed_based_optimization"),
            "merit_overrides": (report.get("applied_plan") or {}).get("merit_overrides", {}),
            "merit_applied": report.get("merit_applied", {}),
            "applied_plan": report.get("applied_plan", {}),
        })
        self._copy(report_path, self.evidence / "candidate_report.json")
        self._copy(candidate, self.evidence / "candidate.zmx")
        self._record_files(self.evidence)
        self._set("CANDIDATE_READY", "CANDIDATE")
        self._collect_artifacts()
        if self.stop_after == "candidate":
            self._finish("CANDIDATE_READY")
            return
        self._start_evaluation(cand)

    def _ensure_seed_candidate(self, mgr: CandidateManager) -> str:
        existing = [c for c in mgr.list()
                    if c.get("creation_method") == "agent_design_seed"
                    and c.get("candidate_zmx_sha256") == self.seed_sha
                    and c.get("task_id") == self.task_id]
        if existing:
            return existing[-1]["candidate_id"]
        rec = mgr.create_from_zmx(
            self.seed, method="agent_design_seed",
            reason="Phase 3 baseline seed before Agent design",
            task_id=self.task_id, contract=self.contract,
            seed_contract_check=self.task.get("seed_check") or {})
        mgr.link_task(rec["candidate_id"], self.task_id)
        mgr.mark_baseline(rec["candidate_id"], "Phase 3 baseline seed")
        return rec["candidate_id"]

    # ------------------------------------------------------------------ #
    def _start_evaluation(self, cand: dict) -> None:
        self._set("EVALUATING", "EVALUATION")
        try:
            self.eval_rid = self.budget.reserve(
                "evaluations", 1,
                key=f"{self.run_id}:round_{self.round}:eval",
                run_id=self.run_id)
        except Exception as exc:  # noqa: BLE001
            self._fail("EVALUATION", f"评价预算不足：{exc}")
            return
        cancel = self.host / "cancel.requested"
        target = self._eval_with if self.evaluation_runner is not None else self._eval_real
        self._eval_started = False
        try:
            self.budget.mark_launched(self.eval_rid, detail="evaluation thread")
            t = threading.Thread(target=target, args=(cand, cancel), daemon=True,
                                 name="p3-eval")
            t.start()
            self._eval_started = True
        except Exception as exc:  # noqa: BLE001
            if self.eval_rid:
                self.budget.release(self.eval_rid, reason=f"eval_start_failed:{exc}")
                self.eval_rid = ""
            self._fail("EVALUATION", f"评价线程启动失败：{exc}")
            return

    def _eval_real(self, cand: dict, cancel: Path) -> None:
        try:
            py = self.env.python_exe()
            copilot = self.env.copilot_root()
            opti_py = (self.optiland_python
                       or str(self.settings.get("evaluation.optiland_python", "") or "")
                       or str(OPTILAND_VENV))
            opti_script = (self.optiland_script
                           or str(self.settings.get("evaluation.optiland_script", "") or "")
                           or str(TOOLS_DIR / "optiland_eval.py"))
            if not (py and copilot and Path(opti_py).exists()):
                raise RuntimeError("评价环境不完整：需要 OpticStudio Python、"
                                   "copilot root 与 Optiland venv")
            mtf_freq = None
            cell = (self.contract.get("parameters") or {}).get("mtf_freq_lp_mm")
            if isinstance(cell, dict):
                try:
                    mtf_freq = float(cell.get("value"))
                except (TypeError, ValueError):
                    mtf_freq = None
            ingest, opti = make_real_runners(
                python_exe=py, copilot_root=copilot,
                optiland_python=opti_py, optiland_script=opti_script,
                mtf_freq_lp_mm=mtf_freq, mtf_sample="S_256x256",
                cancel_check=lambda: cancel.exists())
            svc = EvaluationService(self.project.path, ingest_runner=ingest,
                                    optiland_runner=opti, baseline=None,
                                    cancel_check=lambda: cancel.exists())
            rec = svc.evaluate(cand["candidate_zmx"],
                               candidate_id=cand["candidate_id"],
                               contract=self.contract,
                               acceptance=self.contract.get("acceptance"))
            self.evaluationDone.emit(cand["candidate_id"],
                                     json.dumps(rec, ensure_ascii=False))
        except Exception as exc:  # noqa: BLE001
            self.evaluationDone.emit(cand["candidate_id"],
                                     json.dumps({"error": f"{type(exc).__name__}: {exc}"},
                                                ensure_ascii=False))

    def _eval_with(self, cand: dict, cancel: Path) -> None:
        try:
            rec = self.evaluation_runner(cand["candidate_zmx"], cand["candidate_id"],
                                         cancel)
            self.evaluationDone.emit(cand["candidate_id"],
                                     json.dumps(rec, ensure_ascii=False))
        except Exception as exc:  # noqa: BLE001
            self.evaluationDone.emit(cand["candidate_id"],
                                     json.dumps({"error": f"{type(exc).__name__}: {exc}"},
                                                ensure_ascii=False))

    def _on_evaluation_done(self, candidate_id: str, payload: str) -> None:
        if self.eval_rid:
            self.budget.commit(self.eval_rid, 1, outcome="evaluation_finished",
                               detail=f"candidate={candidate_id}")
            self.eval_rid = ""
        self._eval_started = False
        try:
            rec = json.loads(payload)
        except ValueError:
            rec = {"error": "评价结果不是 JSON"}
        error = rec.get("error", "")
        if not error and rec.get("candidate_id") != candidate_id:
            error = "评价记录 candidate_id 不一致"
        # ---- supervisor decision ------------------------------------- #
        seed_measured = {}
        mtf_freq = None
        cell = (self.contract.get("parameters") or {}).get("mtf_freq_lp_mm")
        if isinstance(cell, dict):
            try:
                mtf_freq = float(cell.get("value"))
            except (TypeError, ValueError):
                mtf_freq = None
        try:
            seed_measured = DS.seed_measured_from_bundle(self.round_bundle,
                                                         mtf_freq=mtf_freq)
        except Exception:  # noqa: BLE001 — comparison is optional evidence
            seed_measured = {}
        remaining = 0
        try:
            limits = self.budget.limits or {}
            used = self.budget.status()["used"]
            left = [max(0, int(limits.get(k, 0)) - int(used.get(k, 0)))
                    for k in ("llm_requests", "optimizations", "evaluations")
                    if k in limits]
            remaining = min(left) if left else 0
        except Exception:  # noqa: BLE001
            remaining = 0
        decision = DS.decide(
            run_id=self.run_id, task_id=self.task_id,
            candidate_id=candidate_id, contract=self.contract,
            evaluation=None if error else rec,
            seed={"sha256": self.seed_sha, "measured": seed_measured},
            candidate={"sha256": (self.state.get("candidate") or {}).get(
                "candidate_sha256", ""),
                "changed_variables": (self.state.get("candidate") or {}).get(
                    "changed_variables", {})},
            evaluation_error=error, budget_remaining=remaining)
        decision["round"] = self.round
        decision["max_rounds"] = self.max_rounds
        self.decision = decision
        DS.write_decision(self._decision_root(), decision)
        self.state["decision"] = decision

        if error:
            self._fail("EVALUATION", f"真实 Zemax 评价失败：{error}")
            return

        self.eval_record = rec
        u = rec.get("unified") or {}
        mgr = CandidateManager(self.project.path)
        evaluation_path = (Path(self.project.path) / "Evaluations"
                           / rec["evaluation_id"] / "evaluation.json").resolve()
        if not evaluation_path.exists():
            # The service normally writes this; an injected runner may not.
            # Persisting the returned record keeps the same hash binding.
            evaluation_path.parent.mkdir(parents=True, exist_ok=True)
            _atomic(evaluation_path, rec)
        mgr.link_evaluation(
            candidate_id, evaluation_id=rec["evaluation_id"],
            evaluation_path=str(evaluation_path),
            constraints_pass=bool((u.get("hard_constraints") or {}).get("passed")),
            mtf_status=u.get("mtf_status", "UNKNOWN"),
            metrics={k: v.get("value") for k, v in (u.get("metrics") or {}).items()},
            contract_rev=int(self.contract.get("version") or 0),
            contract_sha256=u.get("hard_constraints", {}).get("contract_sha256", ""))
        version = self._register_version(rec)
        if version:
            mgr.link_version(candidate_id, version_id=version["version_id"],
                             version_path=version["path"])
        self.state["evaluation"] = {
            "evaluation_id": rec["evaluation_id"], "path": str(evaluation_path),
            "unified": u, "bundle": rec.get("bundle", ""),
        }
        self.state["version"] = version or {}
        action = decision.get("action")
        if action == DS.ACTION_ACCEPT:
            try:
                mgr.accept(candidate_id, current_contract_sha256=u.get(
                    "hard_constraints", {}).get("contract_sha256", ""))
            except Exception as exc:  # noqa: BLE001
                decision["reasons"].append(f"ACCEPT 被候选管理器拒绝：{exc}")
                decision["action"] = DS.ACTION_REJECT
                action = DS.ACTION_REJECT
                DS.write_decision(self._decision_root(), decision)
        elif action in (DS.ACTION_REJECT, DS.ACTION_CONTINUE):
            mgr.reject(candidate_id, decision.get("reasons", [""])[0])
        self._copy(evaluation_path, self._decision_root() / "evaluation.json")
        self._collect_artifacts()

        # ---- persist round summary and decide whether to continue ---- #
        checks = (u.get("hard_constraints") or {}).get("checks") or []
        failed_checks = [
            {"key": c.get("key"), "label": c.get("label"),
             "measured": c.get("measured"), "target": c.get("target"),
             "unit": c.get("unit"), "status": c.get("status"),
             "detail": c.get("detail", "")}
            for c in checks if c.get("status") != "PASS"
        ]
        cand_state = self.state.get("candidate") or {}
        round_summary = {
            "round": self.round,
            "run_id": self.run_id,
            "parent_candidate_id": self.parent_candidate_id,
            "seed_sha256": self.seed_sha,
            "candidate_id": self.candidate_id,
            "candidate_sha256": cand_state.get("candidate_sha256", ""),
            "candidate_zmx": cand_state.get("candidate_zmx", ""),
            "lineage": cand_state.get("lineage", []),
            "plan_profile": cand_state.get("plan_profile", ""),
            "n_changed_variables": cand_state.get("n_changed_variables", 0),
            "merit_initial": cand_state.get("merit_initial"),
            "merit_final": cand_state.get("merit_final"),
            "evaluation_id": rec["evaluation_id"],
            "evaluation_path": str(evaluation_path),
            "bundle": rec.get("bundle", ""),
            "contract_status": (u.get("hard_constraints") or {}).get("status", ""),
            "decision_action": action,
            "design_status": decision.get("design_status", ""),
            "workflow_status": decision.get("workflow_status", ""),
            "reasons": decision.get("reasons", [])[:10],
            "failed_checks": failed_checks,
            "measured": decision.get("measured", {}),
            "evaluated_at": _now(),
        }
        self.state["rounds"].append(round_summary)
        self._update_best_candidate()

        can_continue = (
            action in (DS.ACTION_REJECT, DS.ACTION_CONTINUE)
            and bool(decision.get("next_round_recommended"))
            and self.round < self.max_rounds and remaining > 0
        )
        if can_continue:
            cand_zmx = cand_state.get("candidate_zmx", "")
            bundle = rec.get("bundle", "")
            if cand_zmx and Path(cand_zmx).exists():
                prev = {
                    "round": self.round,
                    "decision_action": action,
                    "design_status": decision.get("design_status", ""),
                    "workflow_status": decision.get("workflow_status", ""),
                    "reasons": decision.get("reasons", [])[:8],
                    "failed_checks": failed_checks[:12],
                    "measured": decision.get("measured", {}),
                    "candidate_id": self.candidate_id,
                    "candidate_sha256": cand_state.get("candidate_sha256", ""),
                    "seed_sha256": self.seed_sha,
                    "candidate_is_new_file": bool(
                        cand_state.get("candidate_sha256") and
                        cand_state.get("candidate_sha256") != self.seed_sha),
                    "plan_profile": cand_state.get("plan_profile", ""),
                    "merit_initial": cand_state.get("merit_initial"),
                    "merit_final": cand_state.get("merit_final"),
                    "evaluation_id": rec.get("evaluation_id", ""),
                    "changed_variables_count": cand_state.get("n_changed_variables", 0),
                    "note": ("candidate_id 中的 8 位是时间戳后候选哈希前缀，不是 Seed 哈希；"
                             "比较 candidate_sha256 与 seed_sha256 判断候选是否为新文件。"
                             "本轮输入 Seed 即上一轮候选（其处方见初始处方表）。"),
                }
                self._next_round_payload = (cand_zmx, bundle, self.candidate_id, prev)
                if self.pause_requested:
                    self.state["paused"] = True
                    self._finish("PAUSED")
                    return
                self._set("NEXT_ROUND", "NEXT_ROUND")
                QTimer.singleShot(300, self._advance_round)
                return
        self._finalize_artifacts()
        self._set("DECIDED", "DECISION")
        self._finish("DECIDED")

    def _advance_round(self) -> None:
        payload = self._next_round_payload
        if not payload:
            return
        cand_zmx, bundle, parent_cid, prev = payload
        if not cand_zmx or not Path(cand_zmx).exists():
            self._fail("ROUND", f"下一轮候选 ZMX 不存在：{cand_zmx}")
            return
        self._begin_round(Path(cand_zmx),
                          Path(bundle) if bundle and Path(bundle).exists() else None,
                          parent_cid, prev)
        self._launch_round()

    def _remaining_rounds_budget(self) -> int:
        try:
            limits = self.budget.limits or {}
            used = self.budget.status()["used"]
            left = [max(0, int(limits.get(k, 0)) - int(used.get(k, 0)))
                    for k in ("llm_requests", "optimizations", "evaluations")
                    if k in limits]
            return min(left) if left else 0
        except Exception:  # noqa: BLE001
            return 0

    def _update_best_candidate(self) -> None:
        rounds = self.state.get("rounds") or []
        accepted = [r for r in rounds if r.get("decision_action") == DS.ACTION_ACCEPT]
        pool = accepted or [r for r in rounds if r.get("candidate_sha256")]
        if not pool:
            self.state["best_candidate"] = {}
            return
        if accepted:
            chosen = accepted[-1]
            basis = "accepted_candidate"
        else:
            def _score(r):
                m = r.get("measured") or {}
                rms = (m.get("rms_worst_um") or {}).get("value")
                mtf = (m.get("mtf_at_req_T_worst") or {}).get("value")
                return (rms if rms is not None else 1e9,
                        -(mtf if mtf is not None else 0.0))
            chosen = min(pool, key=_score)
            basis = "lowest_rms_among_evaluated" if any(
                (r.get("measured") or {}).get("rms_worst_um") for r in pool
            ) else "latest_evaluated"
        self.state["best_candidate"] = {
            "basis": basis,
            "round": chosen.get("round"),
            "candidate_id": chosen.get("candidate_id"),
            "candidate_zmx": chosen.get("candidate_zmx"),
            "candidate_sha256": chosen.get("candidate_sha256"),
            "contract_status": chosen.get("contract_status"),
            "design_status": chosen.get("design_status"),
            "evaluation_id": chosen.get("evaluation_id"),
        }

    def _register_version(self, rec: dict) -> dict | None:
        bundle = Path(rec.get("bundle") or "")
        if not bundle.exists() or not (bundle / "metrics.json").exists():
            return None
        vid = (f"{self.run_id}_cand" if self.max_rounds <= 1
               else f"{self.run_id}_r{self.round}_cand")
        analyses = (Path(self.project.path) / "analyses").resolve()
        analyses.mkdir(parents=True, exist_ok=True)
        dest = analyses / vid
        if dest.exists():
            n = 2
            while (analyses / f"{vid}_{n}").exists():
                n += 1
            vid = f"{vid}_{n}"
            dest = analyses / vid
        shutil.copytree(bundle, dest)
        return {"version_id": vid, "path": str(dest),
                "source_bundle": str(bundle),
                "note": "copied from independent Zemax ingest bundle"}

    # ------------------------------------------------------------------ #
    # required artifact set (single-round version management)
    # ------------------------------------------------------------------ #
    def _collect_artifacts(self) -> None:
        """Keep the six required artifacts, each with a hash, in one folder."""
        root = self._decision_root()
        root.mkdir(parents=True, exist_ok=True)
        rows: list[dict] = []

        def keep(name: str, src: Path, note: str) -> None:
            if not src or not Path(src).exists():
                return
            dst = root / name
            if dst.exists() and _sha(dst) != _sha(Path(src)):
                rows.append({"name": name, "path": str(dst), "status": "CONFLICT",
                             "note": "目标已存在且内容不同；未覆盖"})
                return
            if not dst.exists():
                shutil.copy2(src, dst)
            rows.append({"name": name, "path": str(dst),
                         "sha256": _sha(dst), "bytes": dst.stat().st_size,
                         "note": note})

        keep("original_seed.zmx", self.original_seed, "任务原始 Seed 的副本（未修改）")
        if self.round > 1 and self.seed != self.original_seed:
            keep("round_seed.zmx", self.seed,
                 f"第 {self.round} 轮输入 Seed（上一轮候选，未修改）")
        cand = self.state.get("candidate") or {}
        if cand.get("candidate_zmx"):
            keep("generated_candidate.zmx", Path(cand["candidate_zmx"]),
                 "Worker 由 Agent 计划生成的新 ZMX")
        if (root / "decision.json").exists():
            dec = json.loads((root / "decision.json").read_text(encoding="utf-8"))
            best = {
                "schema": "oda.best_feasible/1",
                "run_id": self.run_id, "task_id": self.task_id,
                "round": self.round,
                "selection": ("candidate" if dec.get("action") == DS.ACTION_ACCEPT
                              else "seed"),
                "candidate_id": (self.candidate_id if dec.get("action") == DS.ACTION_ACCEPT
                                 else self.seed_candidate_id),
                "sha256": (cand.get("candidate_sha256")
                           if dec.get("action") == DS.ACTION_ACCEPT else self.seed_sha),
                "reason": dec.get("reasons", [""])[0] if dec.get("reasons") else "",
                "design_status": dec.get("design_status"),
                "workflow_status": dec.get("workflow_status"),
                "decided_at": dec.get("decided_at", ""),
                "note": ("候选通过合同检查，成为当前最优可行版本" if
                         dec.get("action") == DS.ACTION_ACCEPT else
                         "候选未被接受；Seed 仍是最优可行版本（不伪造改进）"),
            }
            _atomic(root / "best_feasible.json", best)
        files = []
        for p in sorted(root.iterdir()):
            if p.is_file() and p.name != "artifact_manifest.json":
                files.append({"path": p.name, "bytes": p.stat().st_size,
                              "sha256": _sha(p)})
        manifest = {
            "schema": "oda.artifact_manifest/1",
            "run_id": self.run_id, "task_id": self.task_id,
            "round": self.round, "max_rounds": self.max_rounds,
            "generated_at": _now(),
            "provenance": {
                "seed_sha256": self.seed_sha,
                "original_seed_sha256": self.original_seed_sha,
                "parent_candidate_id": self.parent_candidate_id,
                "contract_revision": int(self.task["contract"].get("revision") or 0),
                "contract_sha256": self.state.get("contract_sha256", ""),
                "prompt_sha256": (self.state.get("prompt") or {}).get("sha256", ""),
                "agent_task_id": self.run_id,
                "cli_version": (self.state.get("cli") or {}).get("version", ""),
                "worker": str(self.candidate_worker),
                "plan_sha256": (self.state.get("candidate") or {}).get(
                    "plan_sha256", ""),
            },
            "files": files,
            "required": ["original_seed.zmx", "generated_candidate.zmx",
                         "best_feasible.json", "evaluation.json",
                         "decision.json", "artifact_manifest.json"],
            "note": "manifest 只记录产物与哈希，不等于设计验收通过",
        }
        _atomic(root / "artifact_manifest.json", manifest)
        if self.max_rounds <= 1:
            self.state["artifacts"] = {"dir": str(root),
                                       "names": [f["path"] for f in files],
                                       "manifest": str(root / "artifact_manifest.json")}

    def _finalize_artifacts(self) -> None:
        """Assemble task-level final delivery across all rounds."""
        if self.max_rounds <= 1:
            return
        root = self.artifacts
        root.mkdir(parents=True, exist_ok=True)
        rounds = self.state.get("rounds") or []
        best = self.state.get("best_candidate") or {}
        round_dir = (self.artifacts / f"round_{best.get('round')}"
                     if best.get("round") else self._decision_root())
        copies = [
            ("original_seed.zmx", self.original_seed, "原始 Seed（未修改）"),
            ("decision.json", self._decision_root() / "decision.json",
             "最后一轮 Supervisor 决策"),
            ("evaluation.json", round_dir / "evaluation.json",
             "最佳候选的独立评价记录"),
            ("generated_candidate.zmx",
             Path(best.get("candidate_zmx") or self.state.get("candidate", {}).get("candidate_zmx", "")),
             "最佳候选 ZMX（按合同验收优先，否则按实测 RMS）"),
        ]
        file_rows = []
        for name, src, note in copies:
            src = Path(src) if src else Path("")
            if src and src.exists():
                dst = root / name
                shutil.copy2(src, dst)
                file_rows.append({"path": name, "bytes": dst.stat().st_size,
                                  "sha256": _sha(dst), "note": note})
        final_dec = self.state.get("decision") or {}
        best_feasible = {
            "schema": "oda.best_feasible/2",
            "run_id": self.run_id, "task_id": self.task_id,
            "selection": ("candidate" if final_dec.get("action") == DS.ACTION_ACCEPT
                          else "seed"),
            "candidate_id": (self.candidate_id if final_dec.get("action") == DS.ACTION_ACCEPT
                             else self.seed_candidate_id),
            "sha256": ((self.state.get("candidate") or {}).get("candidate_sha256")
                       if final_dec.get("action") == DS.ACTION_ACCEPT
                       else self.original_seed_sha),
            "design_status": final_dec.get("design_status"),
            "workflow_status": final_dec.get("workflow_status"),
            "reason": (final_dec.get("reasons") or [""])[0],
            "best_evaluated_candidate": best,
            "rounds": [{
                "round": r.get("round"), "candidate_id": r.get("candidate_id"),
                "decision_action": r.get("decision_action"),
                "design_status": r.get("design_status"),
                "contract_status": r.get("contract_status"),
                "evaluation_id": r.get("evaluation_id"),
                "merit_initial": r.get("merit_initial"),
                "merit_final": r.get("merit_final"),
            } for r in rounds],
            "note": ("合同 ACCEPT 优先；若全部轮次未达合同全部项，best_evaluated_candidate "
                     "记录实测像质最优候选，best_feasible 仍按不伪造规则回退 Seed"),
        }
        _atomic(root / "best_feasible.json", best_feasible)
        all_files = []
        for p in sorted(root.rglob("*")):
            if p.is_file() and p.name != "artifact_manifest.json":
                all_files.append({"path": str(p.relative_to(root)).replace("\\", "/"),
                                  "bytes": p.stat().st_size, "sha256": _sha(p)})
        manifest = {
            "schema": "oda.artifact_manifest/2",
            "run_id": self.run_id, "task_id": self.task_id,
            "generated_at": _now(),
            "provenance": {
                "original_seed_sha256": self.original_seed_sha,
                "contract_revision": int(self.task["contract"].get("revision") or 0),
                "contract_sha256": self.state.get("contract_sha256", ""),
                "rounds": len(rounds),
            },
            "files": all_files,
            "note": "最终 manifest 覆盖全部轮次产物；哈希仅证明完整性，不等于设计验收通过",
        }
        _atomic(root / "artifact_manifest.json", manifest)
        self.state["artifacts"] = {"dir": str(root),
                                   "names": [f["path"] for f in all_files],
                                   "manifest": str(root / "artifact_manifest.json")}

    # ------------------------------------------------------------------ #
    def pause(self) -> bool:
        if self.state.get("state") in ("PAUSED", "DECIDED", "FAILED", "CANCELLED",
                                       "CLI_SUCCEEDED", "CANDIDATE_READY"):
            return False
        self.pause_requested = True
        self.state["pause_requested"] = True
        self._save()
        return True

    def resume(self) -> bool:
        if self.state.get("state") != "PAUSED" or not self._next_round_payload:
            return False
        self.pause_requested = False
        self.state["paused"] = False
        self.state["pause_requested"] = False
        self._set("RESUMING", "NEXT_ROUND")
        QTimer.singleShot(100, self._advance_round)
        return True

    def cancel(self) -> bool:
        (self.host / "cancel.requested").parent.mkdir(parents=True, exist_ok=True)
        (self.host / "cancel.requested").write_text("cancel", encoding="utf-8")
        ok = False
        if self.gateway and self.gw_task and self.gw_task.final_status not in (
                "SUCCEEDED", "FAILED", "CANCELLED", "TIMED_OUT", "INTERRUPTED"):
            try:
                self.gateway.cancel_task(self.run_id)
                ok = True
            except Exception:
                ok = False
        proc = getattr(self, "_cand_proc", None)
        if proc is not None and proc.state() != QProcess.ProcessState.NotRunning:
            proc.kill()
            ok = True
        self._next_round_payload = None
        if self.llm_rid and not (self.gw_task and getattr(self.gw_task, "pid", 0)):
            self._release_llm("cancelled_before_cli_launch")
        if self.opt_rid:
            proc = getattr(self, "_cand_proc", None)
            running = bool(proc is not None and proc.state() !=
                           QProcess.ProcessState.NotRunning)
            if running:
                self.budget.commit(self.opt_rid, 1, outcome="cancelled",
                                   detail="candidate worker cancelled while running")
            else:
                self.budget.release(self.opt_rid, reason="cancelled_before_worker_launch")
            self.opt_rid = ""
        if self.eval_rid:
            if self._eval_started:
                self.budget.commit(self.eval_rid, 1, outcome="cancelled",
                                   detail="evaluation cancelled while running")
            else:
                self.budget.release(self.eval_rid, reason="cancelled_before_eval_start")
            self.eval_rid = ""
            self._eval_started = False
        if ok or self.state["state"] not in TERMINAL:
            self._set("CANCELLED", "CANCEL")
            self.finished.emit(self.run_id, "CANCELLED")
        return ok

    def _finish(self, state: str) -> None:
        if hasattr(self, "_timer"):
            self._timer.stop()
        if state == "PAUSED":
            self.state["paused"] = True
        self._set(state, self.state.get("stage", ""))
        self.finished.emit(self.run_id, state)

    # ------------------------------------------------------------------ #
    def _copy(self, src: Path, dst: Path) -> None:
        src, dst = Path(src), Path(dst)
        if not src.exists():
            return
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    def _record_files(self, root: Path) -> None:
        rows = []
        for p in sorted(root.rglob("*")):
            if p.is_file():
                rows.append({"path": str(p), "bytes": p.stat().st_size,
                             "sha256": sha256_file(p)})
        self.state["files"] = rows

    def get_state(self) -> dict:
        if not self.state:
            return {}
        out = dict(self.state)
        out["log_tail"] = list(self.log_lines)[-25:]
        try:
            out["budget"] = self.budget.status()
        except Exception:
            out["budget"] = {}
        out["remaining_rounds_budget"] = self._remaining_rounds_budget()
        out["can_resume"] = bool(self.state.get("state") == "PAUSED"
                                 and self._next_round_payload)
        return out
