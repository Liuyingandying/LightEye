# -*- coding: utf-8 -*-
"""Z Code Harness service — ODA as project/session/log/result workbench.

ODA does NOT orchestrate optical design here.  A design task is one continuous
Z Code CLI session running inside an isolated per-task workspace.  The harness
gets full native tools (Shell/Bash, Python, file read/write/edit, etc.),
project context, knowledge base access, and existing ZOS-API/OpticStudio tools;
it decides how to design, modify, optimize, measure and iterate.

ODA responsibilities kept in this module:
  * create/inspect the task workspace and protect original assets;
  * prepare isolated provider profile + launch/resume/stop the Z Code CLI;
  * stream logs and real model/tool trace (from CLI rollout/log files);
  * collect generated ZMX/JSON/Markdown artifacts and parse the result JSON;
  * persist task state and recover interrupted runs after app restart.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import sys
import threading
import time
import uuid
from collections import deque
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

from . import config, design_contract, model_meter
from . import optical_engines
from .agent_gateway import CliResolver, build_child_environment, kill_process_tree
from .harness_prompt import (build_followup_prompt, build_initial_prompt,
                             build_resume_prompt)
from .harness_execution import ExecutionTimeline, build_timeline
from .provider import OdaProvider
from .provider_store import ProviderStore
from .zcode_profiles import ZCodeProfileManager
from .zcode_protocol import ZCodeAppServer

TASK_SCHEMA = "oda.harness_task/1"
RUN_SCHEMA = "oda.harness_run/1"
ACTIVE_SCHEMA = "oda.harness_active/1"
ACTIVE = {"QUEUED", "RUNNING", "PAUSING"}
TERMINAL = {"SUCCEEDED", "FAILED", "STOPPED", "INTERRUPTED"}
PAUSED = "PAUSED"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha_text(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _atomic_json(path: Path, data: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def _read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def _tail_file(path: Path, n: int = 120) -> list[str]:
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return lines[-n:]


def _tool_call_summary(name: str, inp: dict) -> str:
    if not isinstance(inp, dict):
        return f"{name} {str(inp)[:200]}"
    if name in ("Bash", "shell", "terminal"):
        return f"Bash: {str(inp.get('command') or inp.get('cmd') or '')[:300]}"
    if name in ("Write", "write_file", "create_file"):
        p = inp.get("file_path") or inp.get("path") or ""
        c = inp.get("content") or ""
        return f"Write {p} ({len(c)} chars)"
    if name in ("Edit", "edit_file", "apply_patch"):
        return f"Edit {inp.get('file_path') or inp.get('path') or ''}"
    if name in ("Read", "read_file"):
        return f"Read {inp.get('file_path') or inp.get('path') or ''}"
    if name in ("Glob", "Grep"):
        return f"{name} {inp.get('pattern') or inp.get('query') or ''} {inp.get('path') or ''}".strip()
    return f"{name}: {json.dumps(inp, ensure_ascii=False)[:280]}"


class HarnessService(QObject):
    stateChanged = Signal(str)          # task_id
    logLine = Signal(str, str, str)     # task_id, stream, line
    finished = Signal(str, str)         # task_id, status
    scanUpdated = Signal(str)           # task_id (artifact scan finished)

    def __init__(self, settings, env, parent=None, *, cli_spec=None,
                 profile_root: Path | None = None):
        super().__init__(parent)
        self.settings = settings
        self.env = env
        self._cli_spec = cli_spec
        self._resolved_cli_spec = None
        self._profile_root_override = Path(profile_root) if profile_root else None
        self._procs: dict[str, QProcess] = {}
        # Resident native app-server sessions keyed by task_id.  Unlike the
        # legacy one-shot CLI processes these survive PAUSE so resume is just
        # another session/send on the persisted session.
        self._proto: dict[str, dict] = {}
        self._tasks: dict[str, dict] = {}
        self._logs: dict[str, deque] = {}
        self._watchers: dict[str, dict] = {}
        self._stopping: set[str] = set()
        self._timed_out: set[str] = set()
        self._pausing: set[str] = set()
        self._fallback_scanned: set[str] = set()
        self._scan_cache: dict[str, dict] = {}
        self._scan_busy: set[str] = set()
        self._scan_lock = threading.Lock()
        self._scan_results_lock = threading.Lock()
        self._scan_threads: list[threading.Thread] = []
        self._exec_timelines: dict[str, ExecutionTimeline] = {}
        self._shutdown = False
        self.provider_store = ProviderStore(settings)
        self.scanUpdated.connect(self._on_scan_updated)
        self._timer = QTimer(self)
        self._timer.setInterval(700)
        self._timer.timeout.connect(self._poll_traces)
        self._timer.start()

    def _on_scan_updated(self, task_id: str) -> None:
        task = self._tasks.get(task_id)
        if task is not None:
            try:
                self.stateChanged.emit(task_id)
            except Exception:
                pass

    def _resolve_cli_spec(self):
        if self._cli_spec is not None:
            return self._cli_spec
        if self._resolved_cli_spec is None:
            self._resolved_cli_spec = CliResolver.resolve(self._settings_data())
        return self._resolved_cli_spec

    def _active_provider(self) -> dict | None:
        try:
            cfg = self.provider_store.active_config()
            if not cfg or not cfg.get("api_key"):
                return None
            return cfg
        except Exception:
            return None

    # ------------------------------------------------------------------ #
    # helpers
    # ------------------------------------------------------------------ #
    def _settings_data(self) -> dict:
        data = getattr(self.settings, "data", None)
        if isinstance(data, dict):
            return data
        try:
            return dict(self.settings) if hasattr(self.settings, "get") else {}
        except Exception:
            return {}

    def _project_dir(self, project) -> Path:
        if project is None:
            raise ValueError("没有当前项目")
        return Path(project.path).resolve()

    def _tasks_root(self, project) -> Path:
        return self._project_dir(project) / "Harness"

    def _task_dir(self, project, task_id: str) -> Path:
        return self._tasks_root(project) / task_id

    def _active_path(self, project) -> Path:
        return self._tasks_root(project) / "active_session.json"

    @staticmethod
    def _project_id(project) -> str:
        return str(getattr(project, "project_id", "") or "")

    def _task_belongs_to_project(self, task: dict, project) -> bool:
        if not isinstance(task, dict) or project is None:
            return False
        try:
            if Path(task.get("project_path") or "").resolve() == \
                    Path(project.path).resolve():
                return True
        except Exception:
            pass
        return str(task.get("project_id") or "") == self._project_id(project)

    def _read_active_raw(self, project):
        data = _read_json(self._active_path(project))
        if not isinstance(data, dict):
            return None
        return {
            "task_id": str(data.get("active_task_id") or data.get("task_id") or ""),
            "draft": str(data.get("draft") or ""),
        }

    def _read_active(self, project) -> dict:
        data = self._read_active_raw(project)
        if data is None:
            return {"task_id": "", "draft": "", "missing": True}
        data["missing"] = False
        return data

    def _write_active(self, project, *, task_id=None, draft=None) -> dict:
        cur = self._read_active(project)
        tid = cur["task_id"] if task_id is None else str(task_id or "")
        dr = cur["draft"] if draft is None else str(draft or "")[:20000]
        payload = {
            "schema": ACTIVE_SCHEMA,
            "project_id": self._project_id(project),
            "active_task_id": tid,
            "draft": dr,
            "updated_at": _now(),
        }
        _atomic_json(self._active_path(project), payload)
        return {"task_id": tid, "draft": dr, "missing": False}

    def _profile_root(self, task_id: str) -> Path:
        if self._profile_root_override is not None:
            return self._profile_root_override
        return Path(config.LOCAL_APP_DIR) / "harness_runs" / task_id

    def _session_from_profile(self, task: dict) -> str:
        """Recover session id from the isolated profile rollout if CLI failed
        before emitting its final --json summary."""
        try:
            root = self._profile_root(task["task_id"])
            group = task.get("profile_group") or ""
            home = ZCodeProfileManager(root).profile(group).home
            rdir = home / ".zcode" / "cli" / "rollout"
            if rdir.exists():
                files = sorted(rdir.glob("model-io-sess_*.jsonl"),
                               key=lambda p: p.stat().st_mtime)
                if files:
                    m = re.search(r"(sess_[0-9a-fA-F\-]+)", files[-1].name)
                    if m:
                        return m.group(1)
                    try:
                        first = files[-1].read_text(
                            encoding="utf-8", errors="replace").splitlines()[0]
                        sid = json.loads(first).get("sessionId")
                        if sid:
                            return str(sid)
                    except Exception:
                        pass
            # fall back to the newest CLI log record with sessionId
            ldir = home / ".zcode" / "cli" / "log"
            if ldir.exists():
                logs = sorted(ldir.glob("zcode-*.jsonl"),
                              key=lambda p: p.stat().st_mtime)
                if logs:
                    for line in reversed(logs[-1].read_text(
                            encoding="utf-8", errors="replace").splitlines()):
                        try:
                            sid = json.loads(line).get("sessionId")
                            if isinstance(sid, str) and sid.startswith("sess_"):
                                # CLI bootstrap sessionId is not necessarily the
                                # persisted conversation id; prefer rollout file.
                                if "turn.started" in line or "session.persistence" in line:
                                    return sid
                        except Exception:
                            continue
        except Exception:
            pass
        return ""

    def _append_activity(self, task: dict, stream: str, line: str) -> None:
        task_id = task["task_id"]
        text = f"[{stream}] {line}" if stream else line
        dq = self._logs.setdefault(task_id, deque(maxlen=220))
        dq.append(text)
        try:
            p = Path(task["task_dir"]) / "logs" / "activity.log"
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(text + "\n")
        except OSError:
            pass
        self.logLine.emit(task_id, stream, line)

    def _state_view(self, task: dict) -> dict:
        out = dict(task)
        out["turns"] = [{k:v for k,v in t.items() if k != "meter_requests"} for t in task.get("turns", [])]
        out["logs_tail"] = list(self._logs.get(task["task_id"], []))[-120:]
        if not out["logs_tail"]:
            out["logs_tail"] = _tail_file(
                Path(task["task_dir"]) / "logs" / "activity.log", 120)
        out["blocker"] = dict(task.get("blocker") or {})
        out["pause_reason"] = task.get("pause_reason") or ""
        out["paused_at"] = task.get("paused_at") or ""
        out["live_tools"] = list(task.get("live_tools") or [])[-3:]
        out["live_text"] = task.get("live_text") or ""
        out["project_id"] = task.get("project_id") or ""
        tid = task["task_id"]
        watcher = self._watchers.get(tid)
        engine = self._proto.get(tid)
        if engine is not None:
            names = sorted({str(v.get("name") or "tool")
                            for v in (engine.get("active_tools") or {}).values()
                            if isinstance(v, dict)})
            out["active_tool_names"] = names
            # Native session/stop interrupts immediately; there is no long
            # "safe point" wait.  This flag stays for backward UI compatibility.
            out["waiting_safe_point"] = False
        elif watcher:
            names = []
            for item in (watcher.get("active_tool_calls") or {}).values():
                if isinstance(item, dict) and item.get("name"):
                    names.append(str(item["name"]))
            out["active_tool_names"] = sorted(set(names))
            out["waiting_safe_point"] = bool(
                task.get("status") == "PAUSING" and (
                    watcher.get("active_tool_calls") or watcher.get("active_bash")
                    or not (task.get("session_id") or watcher.get("session_id"))))
        else:
            out["active_tool_names"] = list(task.get("active_tool_names") or [])
            out["waiting_safe_point"] = False
        return out

    def _persist(self, task: dict) -> None:
        task["updated_at"] = _now()
        _atomic_json(Path(task["task_dir"]) / "task.json", task)

    def _load_task_from_dir(self, task_dir: Path) -> dict | None:
        data = _read_json(task_dir / "task.json")
        if not isinstance(data, dict) or data.get("schema") != TASK_SCHEMA:
            return None
        data["task_dir"] = str(task_dir)
        config.migrate_path_fields(data, "workspace", "project_path", "profile_root")
        config.migrate_path_fields(data.get("seed_info"), "project_path", "seed_source_zmx",
                                   "seed_zmx", "seed_dir")
        for item in data.get("protected_assets") or []:
            config.migrate_path_fields(item, "path")
        return data

    def _env_dict(self, project, workspace: Path) -> dict:
        python_exe = ""
        copilot_root = ""
        try:
            python_exe = str(self.env.python_exe() or "")
        except Exception:
            python_exe = ""
        try:
            copilot_root = str(self.env.copilot_root() or "")
        except Exception:
            copilot_root = ""
        if not copilot_root:
            copilot_root = str(config.RESOURCE_DIR / "copilot")
        tools_dir = str(Path(getattr(config, "TOOLS_DIR", Path(copilot_root).parent / "tools")))
        resources_copilot = str(Path(copilot_root))
        knowledge_root = str(Path(copilot_root) / "knowledge" / "kb")
        engines = optical_engines.engine_status(self.settings)
        zemax_dir = str(engines.get("zemax", {}).get("install") or "") \
            if engines.get("zemax", {}).get("available") else ""
        optiland_python = str(optical_engines.find_optiland_python(self.settings)
                              or getattr(config, "OPTILAND_PYTHON", ""))
        optiland_script = str(Path(tools_dir) / "optiland_eval.py")
        optiland_backend = str(Path(tools_dir) / "optiland_backend.py")
        return {
            "design_studio": str(config.RESOURCE_DIR / "copilot" / "design_studio.py"),
            "platform": "windows",
            "project_path": str(self._project_dir(project)),
            "workspace": str(workspace),
            "python_exe": python_exe,
            "conda_python": python_exe,
            "copilot_root": resources_copilot,
            "resources_copilot": resources_copilot,
            "tools_dir": tools_dir,
            "knowledge_root": knowledge_root,
            "zemax_dir": zemax_dir,
            "optiland_python": optiland_python,
            "optiland_script": optiland_script,
            "optiland_backend": optiland_backend,
            "optiland_available": bool(engines.get("optiland", {}).get("available")),
            "zemax_available": bool(engines.get("zemax", {}).get("available")),
            "engine_recommended": engines.get("recommended", "none"),
            "engines": engines,
            "r7_merit_export": str(Path(tools_dir) / "r7_merit_export.py"),
            "r4_optimize_worker": str(Path(tools_dir) / "r4_optimize_worker.py"),
            "harness_optical_ops": str(Path(tools_dir) / "harness_optical_ops.py"),
            "sequential_opt_worker": str(Path(tools_dir) / "sequential_opt_worker.py"),
            "copilot_cli": str(Path(resources_copilot) / "core" / "cli.py"),
            "zos_session": str(Path(resources_copilot) / "core" / "zos_session.py"),
        }

    def _toolkit_markdown(self, env: dict, seed_info: dict) -> str:
        engines = env.get("engines") or {}
        z = engines.get("zemax") or {}
        o = engines.get("optiland") or {}
        engine_block = (
            "## 引擎选择（按真实可用性，结果必须标明 engine/provenance）\n"
            f"- 推荐引擎：**{engines.get('recommended', 'none')}**\n"
            f"- Zemax/ZOS-API：available={bool(env.get('zemax_available'))}"
            f"{' · ' + str(z.get('version') or '') if z.get('version') else ''}"
            f"{' · ' + str(z.get('reason')) if z.get('reason') else ''}\n"
            f"- Optiland 开源后端：available={bool(env.get('optiland_available'))}"
            f"{' · v' + str(o.get('version')) if o.get('version') else ''}"
            f"（MIT，无需商业许可；脚本 `{env.get('optiland_backend', '')}`，解释器 `{env.get('optiland_python', '')}`）\n"
            "- 若 Zemax 可用且授权正常：优先使用真实 ZOS-API/OpticStudio。\n"
            "- 若 Zemax 不可用、授权失败/被禁用：不要反复启动 OpticStudio 或等待授权窗口；"
            "改用真实 Optiland 开源后端完成设计，并在结果中标注 engine=Optiland、"
            "provenance.zemax_verified=false；不得把 Optiland 结果说成 Zemax 验证。\n"
            "- Optiland 后端示例（真实计算）：\n"
            f"  `{env.get('optiland_python', '')} {env.get('optiland_backend', '')} create --spec work/lens_spec.json --out work/start.zmx`\n"
            f"  `{env.get('optiland_python', '')} {env.get('optiland_backend', '')} edit --input work/start.zmx --ops work/ops.json --out work/edited.zmx`\n"
            f"  `{env.get('optiland_python', '')} {env.get('optiland_backend', '')} analyze --input work/start.zmx --out work/metrics.json --contract input/requirement.json`\n"
            f"  `{env.get('optiland_python', '')} {env.get('optiland_backend', '')} optimize --input work/start.zmx --out output/final_design.zmx --metrics output/optiland_metrics.json --contract input/requirement.json --maxiter 40`\n"
            f"  `{env.get('optiland_python', '')} {env.get('optiland_backend', '')} deliver --metrics output/optiland_metrics.json --candidate output/final_design.zmx --out-dir output --contract input/requirement.json`\n\n"
        )
        return f"""# 光学设计 Toolkit（Z Code Harness 可自由使用/扩展）

{engine_block}## 关键路径
- Python（ZOS-API/pythonnet/clr）：`{env.get('python_exe', '')}`
- OpticStudio 安装目录：`{env.get('zemax_dir', '')}`
- 光学知识库：`{env.get('knowledge_root', '')}`
- Copilot/ZOS-API 库：`{env.get('resources_copilot', '')}`
- 现有工具脚本：`{env.get('tools_dir', '')}`
- Optiland 解释器：`{env.get('optiland_python', '')}`（后端 `{env.get('optiland_backend', '')}`；评价脚本 `{env.get('optiland_script', '')}`）
- Seed：`{seed_info.get('seed_zmx', '')}`（SHA256 `{seed_info.get('seed_sha256', '')}`）

## 可复用工具（不是强制流程；你可以写自己的脚本）
- `sequential_opt_worker.py`：真实 ZOS-API 多阶段顺序光学系统优化/评价脚本
  （Zemax RMS Wavefront 默认评价函数 + CTGT/CTLT/MXSD/TTHI/REAY 工程约束 + 真实 FFT-MTF 精修 + 真实 ZOS-API 指标与契约检查），
  不修改原始 Seed，输出 `final_design.zmx`、`zemax_metrics.json`、`opt_report.json`。示例（参数按项目合同/结构确定）：
  `python <tools>/sequential_opt_worker.py --seed input/seed/model.zmx --out-dir output --contract input/requirement.json --wd 30 --fnum 3.8 --stages wavefront,mtf,mtf_refine`
  可选用它，也可以自行编写真实 ZOS-API 脚本；禁止编造或伪造指标。
- `harness_optical_ops.py`：轻量封装（`vars` 生成变量表、`optimize` 调真实 r4 LocalOptimization、`evaluate` 调 Optiland），
  可直接 shell 调用，也可不用它自己写 ZOS-API 脚本；示例：
  `python <tools>/harness_optical_ops.py vars --osd input/seed/osd.json --out work/var_spec.json`
  `python <tools>/harness_optical_ops.py optimize --zmx input/seed/model.zmx --osd input/seed/osd.json --out work/opt.zmx --report work/opt_report.json --timeout 90`
  `python <tools>/harness_optical_ops.py evaluate --zmx output/final_design.zmx --osd input/seed/osd.json --out output/optiland.json --optiland-python <optiland_python> --mtf-freq 20`
- `r7_merit_export.py`：在真实 ZOS-API 上读取/修改 Merit Function 并保存副本；
- `r4_optimize_worker.py`：真实 ZOS-API 上有界 Local Optimization / perturb；
- `optiland_eval.py`：Optiland 独立评价（需 `--zmx`、`--osd`，可用 `--out`、`--mtf-freq`、`--name`）；
- `core/cli.py: ingest`：真实 OpticStudio 采集分析（在其 `--help` 中查看参数；通常用
  `python -m core.cli ingest <zmx> --project <label> --label <label> --no-report --projects-dir <dir> --mtf-sample S_256x256`，
  需要在该目录 cwd 下运行并具备 ZOS-API 授权）；
- `core/zos_session.py`：`sys.path.insert(0, r"{env.get('resources_copilot', '')}")` 后
  `from core import zos_session as Z`，用 `Z.ModelWorkspace(zmx, mode='standalone')` 加载副本、
  `ws.system` 访问 ZOS-API、`ws.save_as(out_zmx)` 保存到新文件。

## 推荐（但可自由调整）的真实工作循环
1. 读取 `input/requirement.json`、`input/project_context.json`、`input/seed/` 和知识库相关条目；
2. 用 Python/ZOS-API 真实读取 Seed 的一阶量/结构/评价；需要时写自己的脚本；
3. 修改结构/玻璃/曲率/厚度或评价函数，执行真实 ZOS-API 优化，保存候选 ZMX；
4. 用真实 OpticStudio/OSD/Optiland 输出检查指标，根据反馈调整并迭代；
5. 将最终候选 ZMX、`output/harness_result.json`、`output/report.md` 与证据文件写入 `output/`。

## 注意
- 原始输入 `input/` 与项目/安装目录中的原始资产不得修改；
- 不得编造 Zemax 输出或把 Mock/模拟结果当真实结果；未达到合同要求时如实写 FAIL/PARTIAL；
- 任何脚本/中间结果写完立即保存到工作区，避免丢失。
"""

    # ------------------------------------------------------------------ #
    # workspace preparation
    # ------------------------------------------------------------------ #
    def _seed_info(self, project, version_id="", expected_sha="") -> dict:
        root = self._project_dir(project)
        pj = _read_json(root / "project.json", {}) or {}
        versions = pj.get("versions") or []
        manifest = []
        for v in versions:
            if isinstance(v, dict):
                manifest.append({
                    "version_id": v.get("version_id"),
                    "label": v.get("label"),
                    "dir": v.get("dir"),
                    "sha256": v.get("sha256"),
                    "n_surfaces": v.get("n_surfaces"),
                    "n_elements": v.get("n_elements"),
                })
        latest = pj.get("latest") or ""
        chosen = None
        for v in versions:
            if isinstance(v, dict) and v.get("version_id") == latest:
                chosen = v
                break
        if chosen is None and versions:
            chosen = versions[-1] if isinstance(versions[-1], dict) else None
        if version_id:
            from .studio import version
            chosen = version(root, version_id, expected_sha)
        # Only the selected/current seed is relevant for a fresh task. Never
        # inject unrelated historical candidates or rejected attempts.
        info = {
            "project_id": pj.get("project_id") or getattr(project, "project_id", ""),
            "project_name": pj.get("title") or getattr(project, "name", ""),
            "project_path": str(root),
            "seed_found": False,
            "seed_source_zmx": "",
            "seed_source_sha256": "",
            "seed_dir": "",
            "seed_zmx": "",
            "seed_sha256": "",
            "bundle_files": [],
            "note": "",
        }
        if isinstance(chosen, dict):
            vdir = root / str(chosen.get("dir") or "")
            if not vdir.exists() and chosen.get("version_id"):
                vdir = root / "versions" / str(chosen["version_id"])
            zmx = vdir / "model.zmx"
            if zmx.exists():
                info.update({
                    "seed_found": True,
                    "seed_source_zmx": str(zmx),
                    "seed_source_sha256": _sha_file(zmx),
                    "seed_version_id": chosen.get("version_id"),
                    "seed_label": chosen.get("label"),
                })
        return info

    def _prepare_workspace(self, project, task_dir: Path, task_id: str,
                           user_request: str, version_id="", expected_sha="") -> dict:
        workspace = task_dir / "workspace"
        for sub in ("input", "input/seed", "work", "scripts", "output", "logs", "prompts"):
            (workspace / sub).mkdir(parents=True, exist_ok=True)
        root = self._project_dir(project)
        contract = design_contract.load_contract(root)
        # requirement/contract snapshots
        req_src = root / "requirement.json"
        if req_src.exists():
            shutil.copyfile(req_src, workspace / "input" / "requirement.json")
        if isinstance(contract, dict):
            _atomic_json(workspace / "input" / "contract.json", contract)
        seed_info = self._seed_info(project, version_id, expected_sha)
        if seed_info.get("seed_found"):
            vdir = Path(seed_info["seed_source_zmx"]).parent
            dest_seed = workspace / "input" / "seed"
            copied = []
            for p in sorted(vdir.rglob("*")):
                if not p.is_file() or p.is_symlink():
                    continue
                try:
                    if p.name not in ("model.zmx", "analyses.json", "metrics.json", "osd.json") and p.stat().st_size > 8 * 1024 * 1024:
                        continue
                except OSError:
                    continue
                rel = p.relative_to(vdir)
                dst = dest_seed / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, dst)
                copied.append(str(rel).replace("\\", "/"))
            src_zmx = Path(seed_info["seed_source_zmx"])
            dst_zmx = dest_seed / "model.zmx"
            if dst_zmx.exists():
                try:
                    dst_zmx.chmod(dst_zmx.stat().st_mode & ~stat.S_IWRITE)
                except OSError:
                    pass
                seed_info["seed_zmx"] = str(dst_zmx)
                seed_info["seed_sha256"] = _sha_file(dst_zmx)
            if version_id and seed_info["seed_sha256"] != seed_info["seed_source_sha256"]:
                raise ValueError("快照与所选版本不一致")
            seed_info["seed_dir"] = str(dest_seed)
            seed_info["bundle_files"] = copied
        else:
            seed_info["note"] = "项目中没有可复制的既有 ZMX Seed；可按用户需求从知识库案例或新结构开始。"
        env = self._env_dict(project, workspace)
        _atomic_json(workspace / "input" / "environment.json", env)
        (workspace / "input" / "TOOLKIT.md").write_text(
            self._toolkit_markdown(env, seed_info), encoding="utf-8", newline="\n")
        studio = (config.RESOURCE_DIR / "copilot" / "STUDIO.md").read_text(encoding="utf8")
        (workspace / "input" / "STUDIO.md").write_text(studio, encoding="utf8")
        ctx = {
            "schema": "oda.harness_project_context/1",
            "generated_at": _now(),
            "project": {
                "id": getattr(project, "project_id", ""),
                "name": getattr(project, "name", ""),
                "kind": getattr(project, "kind", ""),
                "path": str(root),
            },
            "user_request": user_request,
            "contract_revision": (contract or {}).get("version", 0),
            "contract_sha256": design_contract.contract_sha256(contract) if contract else "",
            "seed": seed_info,
            "original_project_assets_are_read_only_reference": True,
        }
        _atomic_json(workspace / "input" / "project_context.json", ctx)
        _atomic_json(workspace / "input" / "seed_info.json", seed_info)
        # native Z Code project skill (optional for harness discovery)
        skill_dir = workspace / ".agents" / "skills" / "oda-optical-design"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: oda-optical-design\ndescription: 在真实 OpticStudio/ZOS-API 与 "
            "Optiland 环境中完成自主光学设计、优化、评价与交付。\n---\n\n"
            + studio + "\n" + self._toolkit_markdown(env, seed_info), encoding="utf-8", newline="\n")
        protected = []
        for label, src in (
            ("project_requirement", req_src),
            ("project_seed_zmx", Path(seed_info.get("seed_source_zmx") or "")),
        ):
            if src and src.is_file():
                protected.append({"label": label, "path": str(src),
                                  "sha256": _sha_file(src)})
        for label, p in (
            ("workspace_requirement", workspace / "input" / "requirement.json"),
            ("workspace_contract", workspace / "input" / "contract.json"),
            ("workspace_seed_zmx", Path(seed_info.get("seed_zmx") or "")),
        ):
            if p and p.is_file():
                protected.append({"label": label, "path": str(p),
                                  "sha256": _sha_file(p)})
        return {"workspace": workspace, "contract": contract, "seed_info": seed_info,
                "environment": env, "protected": protected}

    # ------------------------------------------------------------------ #
    # public API
    # ------------------------------------------------------------------ #
    def start_task(self, project, prompt: str, title: str = "", *, version_id="", expected_sha="") -> dict:
        try:
            text = str(prompt or "").strip()
            if not text:
                return {"ok": False, "error": "请先描述完整的光学设计任务"}
            if self._active_provider() is None:
                return {"ok": False,
                        "error": "当前 AI 供应商/模型未配置或未启用：请在对话工作台配置供应商与 API Key"}
            spec = self._resolve_cli_spec()
            if spec is None:
                return {"ok": False, "error": "Z Code CLI 不可用（未找到 node/zcode.cjs）"}
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            task_id = f"h_{stamp}_{uuid.uuid4().hex[:6]}"
            task_dir = self._task_dir(project, task_id)
            task_dir.mkdir(parents=True, exist_ok=False)
            (task_dir / "prompts").mkdir(parents=True, exist_ok=True)
            (task_dir / "logs").mkdir(parents=True, exist_ok=True)
            prepared = self._prepare_workspace(project, task_dir, task_id, text, version_id, expected_sha)
            contract = prepared["contract"]
            seed_info = prepared["seed_info"]
            env = prepared["environment"]
            initial_prompt = build_initial_prompt(
                project_name=getattr(project, "name", "") or "",
                project_id=getattr(project, "project_id", "") or "",
                project_path=str(self._project_dir(project)),
                workspace=str(prepared["workspace"]),
                user_request=text,
                contract=contract,
                environment=env,
                seed_info=seed_info,
            )
            task = {
                "schema": TASK_SCHEMA,
                "task_id": task_id,
                "project_id": getattr(project, "project_id", ""),
                "project_path": str(self._project_dir(project)),
                "task_dir": str(task_dir),
                "workspace": str(prepared["workspace"]),
                "title": str(title or text[:60]),
                "user_request": text,
                "status": "QUEUED",
                "stage": "PREPARING",
                "created_at": _now(),
                "updated_at": _now(),
                "session_id": "",
                "profile_group": f"H_{task_id}"[:32],
                "profile_root": str(self._profile_root(task_id)),
                "turns": [],
                "pending_instructions": [],
                "error": {},
                "artifacts": {},
                "result": {},
                "integrity": {},
                "environment": env,
                "seed_info": seed_info,
                "protected_assets": prepared["protected"],
                "model": {},
                "usage_total": {"modelRequestCount": 0, "inputTokens": 0,
                                "outputTokens": 0, "totalTokens": 0},
                "pause_requested": False,
                "pause_reason": "",
                "paused_at": "",
                "blocker": {},
                "live_tools": [],
                "live_text": "",
            }
            self._tasks[task_id] = task
            self._logs[task_id] = deque(maxlen=220)
            self._persist(task)
            self._write_active(project, task_id=task_id, draft="")
            self._append_activity(task, "system", f"任务已创建：{task_id}")
            self._start_turn(task, initial_prompt, "initial",
                             resume_session_id="", use_continue=False,
                             user_text=text)
            return {"ok": True, "task_id": task_id,
                    "state": self._state_view(task)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:500]}

    def _start_turn(self, task: dict, prompt_text: str, kind: str,
                    resume_session_id: str = "", use_continue: bool = False,
                    user_text: str = "") -> None:
        task_id = task["task_id"]
        task_dir = Path(task["task_dir"])
        workspace = Path(task["workspace"])
        turn_no = int(task.get("turn_count", 0)) + 1
        task["turn_count"] = turn_no
        prompt_file = task_dir / "prompts" / f"turn_{turn_no}.md"
        prompt_file.write_text(prompt_text, encoding="utf-8", newline="\n")
        prompt_sha = _sha_text(prompt_text)
        cfg = self._active_provider()
        if cfg is None:
            task["status"] = "FAILED"
            task["error"] = {"stage": "PROVIDER",
                             "message": "当前 AI 供应商/模型未配置或未启用"}
            self._persist(task)
            self.stateChanged.emit(task_id)
            return
        previous = (task.get("turns") or [None])[-1]
        if previous and previous.get("model_id") and model_meter.identity(previous) != model_meter.identity(cfg):
            self._close_proto_engine(task_id, cleanup=False)
            resume_session_id, use_continue = "", False
            task["session_id"] = ""
            self._append_activity(task, "system", "供应商、协议或模型已更换，保留本任务文件并建立新会话")
        provider = OdaProvider(
            provider_id=cfg["provider_id"],
            protocol=cfg.get("api_format") or "openai-chat-completions",
            base_url=cfg["base_url"], model_id=cfg["model_id"],
            credential_ref=f"keyring:{config.APP_ID}/provider:{cfg['provider_id']}")
        api_key = cfg["api_key"]
        api_format = cfg.get("api_format") or "openai-chat-completions"
        spec = self._resolve_cli_spec()
        if spec is None:
            task["status"] = "FAILED"
            task["error"] = {"stage": "CLI", "message": "无法解析 Z Code CLI"}
            self._persist(task)
            self.stateChanged.emit(task_id)
            return
        manager = ZCodeProfileManager(self._profile_root(task_id))
        group = task.get("profile_group") or f"H_{task_id}"[:32]
        try:
            profile = manager.prepare_for_run(
                group, provider, api_key,
                provider_display_name=cfg.get("provider_name") or provider.provider_id,
                api_format=api_format)
        except Exception as exc:  # noqa: BLE001
            task["status"] = "FAILED"
            task["error"] = {"stage": "PROFILE", "message": f"Profile 准备失败：{exc}"[:400]}
            self._persist(task)
            self.stateChanged.emit(task_id)
            return
        if not getattr(spec, "supports_protocol", False) and model_meter.preferences(
                Path(task["project_path"]).parent.parent, cfg).get("choice"):
            task["status"] = "FAILED"
            manager.cleanup(group)
            task["error"] = {"stage":"CLI", "message":"当前命令行不支持原生思考设置，请选择默认强度"}
            self._persist(task)
            self.stateChanged.emit(task_id)
            return
        if getattr(spec, "supports_protocol", False):
            self._start_turn_protocol(
                task, prompt_text, kind, resume_session_id, use_continue,
                user_text, provider, profile, group, task_dir, workspace,
                turn_no, prompt_file, prompt_sha, cfg, spec)
            return
        args = [*spec.base_args]
        if resume_session_id:
            args += ["--resume", resume_session_id]
        elif use_continue:
            args += ["-c"]
        args += ["-p", prompt_text, "--cwd", str(workspace),
                 "--mode", "yolo", "--json"]
        argv_public = [
            (f"<prompt:{len(prompt_text)} chars sha256={prompt_sha}>"
             if a == prompt_text else a) for a in args
        ]
        timeout_seconds = 3600
        try:
            raw_t = self.settings.get("harness.timeout_seconds", 3600)
            if raw_t not in (None, ""):
                timeout_seconds = max(120, min(7200, int(raw_t)))
        except Exception:
            timeout_seconds = 3600
        dispatch = {
            "schema": "oda.harness_dispatch/1",
            "task_id": task_id, "turn": turn_no, "kind": kind,
            "exe": spec.exe, "cli_version": spec.version,
            "cli_entry_sha256": spec.entry_sha256,
            "argv_public": argv_public, "cwd": str(workspace),
            "mode": "yolo", "resume_session_id": resume_session_id,
            "use_continue": bool(use_continue),
            "prompt_path": str(prompt_file), "prompt_sha256": prompt_sha,
            "timeout_seconds": timeout_seconds, "started_at": _now(),
            "provider": provider.to_json(), "api_format": api_format,
            "model_id": provider.model_id,
        }
        _atomic_json(task_dir / "logs" / f"dispatch_turn_{turn_no}.json", dispatch)
        turn = {
            "turn": turn_no, "kind": kind, "prompt_path": str(prompt_file),
            "prompt_sha256": prompt_sha, "started_at": _now(),
            "finished_at": "", "status": "RUNNING", "exit_code": None,
            "pid": 0, "session_id": resume_session_id,
            "stdout_log": str(task_dir / "logs" / f"turn_{turn_no}.stdout.log"),
            "stderr_log": str(task_dir / "logs" / f"turn_{turn_no}.stderr.log"),
            "usage": {}, "response": "", "error": "",
            "user_text": user_text or (task.get("user_request", "")
                                       if kind == "initial" else ""),
            "provider_id": provider.provider_id,
            "model_id": provider.model_id,
            "api_format": api_format,
        }
        task["turns"].append(turn)
        task["status"] = "RUNNING"
        task["stage"] = f"CLI_TURN_{turn_no}"
        task["error"] = {}
        task["pause_requested"] = False
        task["pause_reason"] = ""
        task["paused_at"] = ""
        task["blocker"] = {}
        task["live_tools"] = []
        task["live_text"] = ""
        self._stopping.discard(task_id)
        self._timed_out.discard(task_id)
        self._pausing.discard(task_id)
        self._append_activity(task, "system",
                              f"启动第 {turn_no} 轮 Z Code CLI（{kind}，mode=yolo）")
        proc = QProcess(self)
        proc.setProgram(spec.exe)
        proc.setArguments(args)
        proc.setWorkingDirectory(str(workspace))
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        qenv = QProcessEnvironment()
        child_env = build_child_environment(profile.env_vars())
        child_env["PYTHONUTF8"] = "1"
        child_env["PYTHONIOENCODING"] = "utf-8"
        # Preserve real user profile paths for Ansys Licensing Client even
        # though the Z Code CLI itself runs in an isolated profile.
        for _k in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "HOME"):
            _v = os.environ.get(f"ODA_REAL_{_k}") or os.environ.get(_k)
            if _v:
                child_env[f"ODA_REAL_{_k}"] = _v
        try:
            from .zos_broker import current_env
            child_env.update(current_env())
        except Exception:
            pass
        for k, v in child_env.items():
            qenv.insert(k, v)
        proc.setProcessEnvironment(qenv)
        self._procs[task_id] = proc
        out_path = Path(turn["stdout_log"])
        err_path = Path(turn["stderr_log"])
        out_fh = open(out_path, "ab")
        err_fh = open(err_path, "ab")
        self._watchers[task_id] = {
            "out_fh": out_fh, "err_fh": err_fh,
            "offsets": {}, "turn": turn_no,
            "rollout_dir": profile.home / ".zcode" / "cli" / "rollout",
            "log_dir": profile.home / ".zcode" / "cli" / "log",
            "profile_home": profile.home,
            "active_tool_calls": {},
            "active_bash": {},
            "session_id": task.get("session_id") or "",
            "last_tool_event": 0.0,
            "last_blocker_check": 0.0,
            "blocker_hint": "",
            "blocker_hint_ts": 0.0,
            "blocker_cache": {},
        }
        for d in (self._watchers[task_id]["rollout_dir"],
                  self._watchers[task_id]["log_dir"]):
            try:
                for f in d.glob("*.jsonl"):
                    self._watchers[task_id]["offsets"][str(f)] = f.stat().st_size
            except OSError:
                pass
        def _on_out():
            try:
                data = bytes(proc.readAllStandardOutput())
                # Raw stdout (Z Code --json payload) is kept in the per-turn
                # log file; do not mirror it into activity/state (large JSON
                # would bloat every UI poll).
                out_fh.write(data); out_fh.flush()
            except Exception:
                pass
        def _on_err():
            try:
                data = bytes(proc.readAllStandardError())
                err_fh.write(data); err_fh.flush()
                for line in data.decode("utf-8", "replace").splitlines():
                    s = line.strip()
                    if not s:
                        continue
                    # Keep raw stderr on disk, but don't flood the activity/UI
                    # feed with multi-hundred-line provider stack dumps.
                    meaningful = (
                        "Error:" in line or "statusCode:" in line
                        or "responseStatus:" in line
                        or ("message:" in line and len(s) < 420)
                        or s.startswith("[QProcess error]")
                    )
                    hint = self._blocker_from_text(line)
                    if hint:
                        watcher = self._watchers.get(task_id)
                        if watcher is not None:
                            watcher["blocker_hint"] = hint
                            watcher["blocker_hint_ts"] = time.time()
                    if meaningful:
                        self._append_activity(task, "stderr", line[:800])
            except Exception:
                pass
        proc.readyReadStandardOutput.connect(_on_out)
        proc.readyReadStandardError.connect(_on_err)
        def _on_finished(code, _status):
            self._finalize_turn(task, turn_no, int(code))
        proc.finished.connect(_on_finished)
        def _on_error(err):
            self._append_activity(task, "system", f"QProcess error: {err}")
            if err == QProcess.ProcessError.FailedToStart and \
                    task.get("status") in ACTIVE:
                self._finalize_turn(task, turn_no, -1,
                                    extra_error="CLI 启动失败（FailedToStart）")
        proc.errorOccurred.connect(_on_error)
        task["profile_group"] = group
        task["profile_root"] = str(self._profile_root(task_id))
        self._persist(task)
        proc.start()
        turn["pid"] = int(proc.processId() or 0)
        task["pid"] = turn["pid"]
        self._persist(task)
        self._append_activity(task, "system",
                              f"CLI PID={turn['pid']} exe={spec.exe} version={spec.version}")
        self.stateChanged.emit(task_id)
        QTimer.singleShot(timeout_seconds * 1000,
                          lambda tid=task_id, tn=turn_no: self._on_timeout(tid, tn))

    # ------------------------------------------------------------------ #
    # native Z Code app-server protocol (fast pause / same-session resume)
    # ------------------------------------------------------------------ #
    @staticmethod
    def _pause_flag_path(task: dict) -> Path:
        return Path(task["task_dir"]) / "control" / "pause.flag"

    def _set_pause_flag(self, task: dict, on: bool) -> None:
        p = self._pause_flag_path(task)
        try:
            if on:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps({"requested_at": _now()}), encoding="utf-8")
            elif p.exists():
                p.unlink()
        except OSError:
            pass

    def _protocol_timeout_seconds(self) -> int:
        try:
            raw_t = self.settings.get("harness.timeout_seconds", 3600)
            if raw_t not in (None, ""):
                return max(120, min(7200, int(raw_t)))
        except Exception:
            pass
        return 3600

    def _is_protocol_task(self, task: dict) -> bool:
        tid = task.get("task_id") or ""
        if tid in self._proto:
            return True
        for t in reversed(task.get("turns") or []):
            if isinstance(t, dict) and t.get("transport") == "zcode_app_server":
                return True
        return False

    def _start_turn_protocol(self, task, prompt_text, kind, resume_session_id,
                             use_continue, user_text, provider, profile, group,
                             task_dir, workspace, turn_no, prompt_file,
                             prompt_sha, cfg, spec):
        task_id = task["task_id"]
        timeout_seconds = self._protocol_timeout_seconds()
        dispatch = {
            "schema": "oda.harness_dispatch/1",
            "task_id": task_id, "turn": turn_no, "kind": kind,
            "transport": "zcode_app_server",
            "exe": spec.exe, "cli_version": spec.version,
            "cli_entry_sha256": spec.entry_sha256,
            "argv_public": [*spec.base_args, "app-server", "--stdio",
                            "--cwd", str(workspace)],
            "prompt_inline": False,
            "cwd": str(workspace), "mode": "yolo",
            "resume_session_id": resume_session_id,
            "use_continue": bool(use_continue),
            "prompt_path": str(prompt_file), "prompt_sha256": prompt_sha,
            "timeout_seconds": timeout_seconds, "started_at": _now(),
            "provider": provider.to_json(),
            "api_format": cfg.get("api_format") or "openai-chat-completions",
            "model_id": provider.model_id,
        }
        _atomic_json(task_dir / "logs" / f"dispatch_turn_{turn_no}.json", dispatch)
        turn = {
            "turn": turn_no, "kind": kind,
            "transport": "zcode_app_server",
            "prompt_path": str(prompt_file),
            "prompt_sha256": prompt_sha, "started_at": _now(),
            "finished_at": "", "status": "RUNNING", "exit_code": None,
            "pid": 0, "session_id": resume_session_id,
            "stdout_log": str(task_dir / "logs" / f"turn_{turn_no}.stdout.log"),
            "stderr_log": str(task_dir / "logs" / f"turn_{turn_no}.stderr.log"),
            "protocol_log": str(task_dir / "logs" / f"protocol_turn_{turn_no}.jsonl"),
            "usage": {}, "response": "", "error": "",
            "user_text": user_text or (task.get("user_request", "")
                                       if kind == "initial" else ""),
            "provider_id": provider.provider_id,
            "model_id": provider.model_id,
            "api_format": cfg.get("api_format") or "openai-chat-completions",
        }
        task["turns"].append(turn)
        task["status"] = "RUNNING"
        task["stage"] = f"CLI_TURN_{turn_no}"
        task["error"] = {}
        task["pause_requested"] = False
        task["pause_reason"] = ""
        task["paused_at"] = ""
        task["blocker"] = {}
        task["live_tools"] = []
        task["live_text"] = ""
        self._stopping.discard(task_id)
        self._timed_out.discard(task_id)
        self._pausing.discard(task_id)
        self._set_pause_flag(task, False)
        self._append_activity(task, "system",
                              f"启动第 {turn_no} 轮 Z Code 原生会话（{kind}，app-server）")

        engine = self._proto.get(task_id)
        if engine is not None:
            srv = engine.get("server")
            same_session = bool(
                srv is not None and srv.is_running
                and ((resume_session_id and engine.get("session_id") == resume_session_id)
                     or (not resume_session_id and not engine.get("session_id"))))
            if not same_session:
                self._close_proto_engine(task_id, cleanup=False)

        engine = self._proto.get(task_id)
        if engine is not None:
            engine.update({
                "turn_no": turn_no, "prompt": prompt_text, "thought_set": False,
                "prompt_submitted": False, "send_accepted": False,
                "turn_active": False, "active_turn_id": "",
                "active_tools": {}, "active_pids": set(),
                "stream_text": "", "stop_sent_at": 0.0,
                "pause_stop_pending": False,
            })
            task["pid"] = int(engine["server"].pid or 0)
            self._persist(task)
            self.stateChanged.emit(task_id)
            QTimer.singleShot(0, lambda tid=task_id, tn=turn_no:
                              self._proto_resume_ready(tid, tn))
            return

        engine = {
            "server": None, "profile": profile, "group": group,
            "manager": ZCodeProfileManager(self._profile_root(task_id)),
            "session_id": resume_session_id or "",
            "turn_no": turn_no, "prompt": prompt_text, "thought_set": False,
            "prompt_submitted": False, "send_accepted": False,
            "session_ready": bool(resume_session_id),
            "turn_active": False, "active_turn_id": "",
            "active_tools": {}, "active_pids": set(),
            "stream_text": "", "stop_sent_at": 0.0,
            "pause_stop_pending": False, "resume_fallback": False,
            "closing": False, "final_turn": 0,
            "stderr_count": 0, "live_log_ts": 0.0,
        }
        self._proto[task_id] = engine
        log_path = task_dir / "logs" / f"protocol_turn_{turn_no}.jsonl"
        env = build_child_environment(profile.env_vars())
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["ODA_PAUSE_FLAG"] = str(self._pause_flag_path(task))
        # Preserve real user profile paths for Ansys Licensing Client even
        # though the Z Code CLI itself runs in an isolated profile.
        for _k in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "HOME"):
            _v = os.environ.get(f"ODA_REAL_{_k}") or os.environ.get(_k)
            if _v:
                env[f"ODA_REAL_{_k}"] = _v
        try:
            from .zos_broker import current_env
            env.update(current_env())
        except Exception:
            pass
        server = ZCodeAppServer(spec, workspace, env, log_path=log_path,
                                parent=self)
        engine["server"] = server
        server.started.connect(lambda tid=task_id, tn=turn_no:
                               self._proto_on_started(tid, tn))
        server.eventReceived.connect(lambda ev, tid=task_id:
                                     self._proto_on_event(tid, ev))
        server.lifecycleChanged.connect(lambda ev, tid=task_id:
                                        self._proto_on_lifecycle(tid, ev))
        server.stderrLine.connect(lambda line, tid=task_id:
                                  self._proto_on_stderr(tid, line))
        server.exited.connect(lambda code, tid=task_id:
                              self._proto_on_exit(tid, code))
        server.protocolError.connect(lambda msg, Tid=task_id:
                                     self._append_activity(
                                         self._tasks.get(Tid, task), "system", msg))
        self._persist(task)
        self.stateChanged.emit(task_id)
        QTimer.singleShot(timeout_seconds * 1000,
                          lambda tid=task_id, tn=turn_no:
                          self._proto_on_timeout(tid, tn))
        server.start()

    def _proto_workspace(self, task: dict) -> dict:
        ws = str(Path(task["workspace"]))
        return {"workspacePath": ws, "workspaceKey": ws}

    def _proto_on_started(self, task_id: str, turn_no: int) -> None:
        task = self._tasks.get(task_id)
        engine = self._proto.get(task_id)
        if not task or not engine or int(engine.get("turn_no") or 0) != turn_no:
            return
        pid = int(engine["server"].pid or 0)
        task["pid"] = pid
        turn = next((t for t in task.get("turns") or []
                     if int(t.get("turn") or 0) == turn_no), None)
        if turn is not None:
            turn["pid"] = pid
        self._persist(task)
        self._append_activity(
            task, "system",
            f"app-server PID={pid}（原生会话协议，可即时中断）")
        if task.get("status") in ("PAUSING",):
            # Pause pressed during startup: no prompt has been sent yet.
            self._proto_force_pause(task_id, "已在启动阶段安全暂停")
            return
        self._proto_begin_session(task_id, turn_no)

    def _proto_begin_session(self, task_id: str, turn_no: int) -> None:
        task = self._tasks.get(task_id)
        engine = self._proto.get(task_id)
        if not task or not engine or int(engine.get("turn_no") or 0) != turn_no:
            return
        if task.get("status") in ("PAUSING", "STOPPED"):
            self._proto_force_pause(task_id, "已在安全点暂停")
            return
        srv = engine["server"]
        sid = str(engine.get("session_id") or "")
        if sid:
            def _resumed(result, err):
                self._proto_on_session_result(task_id, turn_no, "resume", sid,
                                              result, err)
            srv.request("session/resume",
                        {"sessionId": sid, "workspace": self._proto_workspace(task)},
                        _resumed, timeout_ms=90000)
        else:
            self._proto_create_session(task_id, turn_no)

    def _proto_create_session(self, task_id: str, turn_no: int) -> None:
        task = self._tasks.get(task_id)
        engine = self._proto.get(task_id)
        if not task or not engine or int(engine.get("turn_no") or 0) != turn_no:
            return
        srv = engine["server"]

        def _created(result, err):
            self._proto_on_session_result(task_id, turn_no, "create", "",
                                          result, err)

        srv.request("session/create",
                    {"workspace": self._proto_workspace(task),
                     "mode": "yolo", "persistence": "immediate"},
                    _created, timeout_ms=90000)

    def _proto_on_session_result(self, task_id, turn_no, phase, expected_sid,
                                 result, err):
        task = self._tasks.get(task_id)
        engine = self._proto.get(task_id)
        if not task or not engine or int(engine.get("turn_no") or 0) != turn_no:
            return
        if task.get("status") in ("PAUSING", "STOPPED"):
            self._proto_force_pause(task_id, "已在安全点暂停")
            return
        if err:
            if phase == "resume" and not engine.get("resume_fallback"):
                engine["resume_fallback"] = True
                self._append_activity(
                    task, "system",
                    f"原会话 {expected_sid} 恢复失败（{err}）；在工作区进度保留的前提下新建会话")
                self._proto_create_session(task_id, turn_no)
                return
            self._proto_fail_turn(task_id, turn_no,
                                  f"Z Code 会话{'恢复' if phase == 'resume' else '创建'}失败：{err}")
            return
        sid = ""
        if isinstance(result, dict):
            sess = result.get("session")
            if isinstance(sess, dict):
                sid = str(sess.get("sessionId") or "")
            if not sid:
                snap = result.get("snapshot")
                if isinstance(snap, dict):
                    ss = snap.get("session")
                    if isinstance(ss, dict):
                        sid = str(ss.get("sessionId") or "")
            if not sid:
                sid = str(result.get("sessionId") or "")
        if not sid and phase == "resume":
            sid = expected_sid
        if not sid:
            self._proto_fail_turn(task_id, turn_no, "Z Code 会话未返回 sessionId")
            return
        engine["session_id"] = sid
        engine["session_ready"] = True
        settings = (result.get("settings") or (result.get("snapshot") or {}).get("settings") or {})
        native = settings.get("thoughtLevel") or {}
        if native:
            engine["native_level"] = native
        task["session_id"] = sid
        turn = next((t for t in task.get("turns") or []
                     if int(t.get("turn") or 0) == turn_no), None)
        if turn is not None:
            turn["session_id"] = sid
        self._persist(task)
        self._append_activity(task, "system",
                              f"Z Code 会话{'已恢复' if phase == 'resume' else '已创建'}：{sid}")
        self.stateChanged.emit(task_id)
        # Force yolo mode on both fresh and resumed sessions; ignore errors
        # for older CLI builds without session/setMode.
        engine["server"].request(
            "session/setMode",
            {"sessionId": sid, "mode": "yolo"},
            lambda _r, _e: None, timeout_ms=5000)

        def _subscribed(_res, sub_err):
            if sub_err:
                self._append_activity(task, "system",
                                      f"事件订阅警告：{sub_err}")
            self._proto_send_prompt(task_id, turn_no)

        engine["server"].request(
            "session/subscribe",
            {"sessionId": sid, "deliveryKind": "desktop-continuous",
             "includeSnapshot": False},
            _subscribed, timeout_ms=15000)

    def _proto_resume_ready(self, task_id: str, turn_no: int) -> None:
        task = self._tasks.get(task_id)
        engine = self._proto.get(task_id)
        if not task or not engine or int(engine.get("turn_no") or 0) != turn_no:
            return
        if task.get("status") in ("PAUSING", "STOPPED"):
            self._proto_force_pause(task_id, "已在安全点暂停")
            return
        if not engine.get("session_ready"):
            self._proto_begin_session(task_id, turn_no)
            return

        def _subscribed(_res, sub_err):
            if sub_err:
                self._append_activity(task, "system",
                                      f"事件订阅警告：{sub_err}")
            self._proto_send_prompt(task_id, turn_no)

        engine["server"].request(
            "session/subscribe",
            {"sessionId": engine.get("session_id"),
             "deliveryKind": "desktop-continuous", "includeSnapshot": False},
            _subscribed, timeout_ms=15000)

    def _proto_send_prompt(self, task_id: str, turn_no: int) -> None:
        task = self._tasks.get(task_id)
        engine = self._proto.get(task_id)
        if not task or not engine or int(engine.get("turn_no") or 0) != turn_no:
            return
        if task.get("status") in ("PAUSING", "STOPPED"):
            self._proto_force_pause(task_id, "已在安全点暂停")
            return
        if engine.get("prompt_submitted"):
            return
        turn = task["turns"][-1]
        root = Path(task["project_path"]).parent.parent
        native = engine.get("native_level")
        prefs = model_meter.preferences(root, turn, native=native)
        desired = prefs["choice"] or prefs["default"]
        turn["thought_requested"] = prefs["choice"] or "default"
        turn["thought_actual"] = (native or {}).get("current")
        if desired and (prefs["choice"] or desired != turn["thought_actual"]) and not engine.get("thought_set"):
            if desired not in prefs["available"]:
                self._proto_fail_turn(task_id, turn_no, "当前模型不支持所选思考强度，请切换到默认")
                return
            def configured(reply, error):
                if self._proto.get(task_id) is not engine or engine.get("turn_no") != turn_no:
                    return
                state = ((reply or {}).get("settings") or {}).get("thoughtLevel") or {}
                if error or state.get("current") != desired:
                    self._proto_fail_turn(task_id, turn_no, "Z Code 未确认思考强度，未发送请求")
                    return
                engine.update(thought_set=True, native_level=state)
                self._proto_send_prompt(task_id, turn_no)
            engine["server"].request("session/setThoughtLevel", {
                "sessionId": engine.get("session_id"), "thoughtLevel": desired,
                "persistAsWorkspaceLastUsed": False}, configured, timeout_ms=15000)
            return
        self._set_pause_flag(task, False)
        engine["prompt_submitted"] = True
        sid = str(engine.get("session_id") or "")

        def _sent(result, err):
            if err:
                if task.get("status") in ("PAUSING",):
                    self._proto_force_pause(task_id, "暂停请求已生效")
                else:
                    self._proto_fail_turn(task_id, turn_no, f"提交提示词失败：{err}")
                return
            engine["send_accepted"] = True
            if isinstance(result, dict):
                rsid = str(result.get("sessionId") or "")
                if rsid:
                    engine["session_id"] = rsid
                    task["session_id"] = rsid
            turn = next((t for t in task.get("turns") or []
                         if int(t.get("turn") or 0) == turn_no), None)
            if turn is not None:
                turn["session_id"] = engine.get("session_id") or ""
            self._persist(task)
            self._append_activity(task, "system", "提示词已提交，模型/工具执行中")
            self.stateChanged.emit(task_id)
            if task.get("status") == "PAUSING":
                # activeAbortController exists as soon as session/send is
                # accepted; native stop does not need to wait for turn.started.
                self._proto_send_stop(task_id)

        engine["server"].request(
            "session/send", {"sessionId": sid, "content": engine.get("prompt") or ""},
            _sent, timeout_ms=30000)

    def _proto_send_stop(self, task_id: str) -> None:
        task = self._tasks.get(task_id)
        engine = self._proto.get(task_id)
        if not task or not engine:
            return
        if engine.get("stop_sent_at"):
            return
        srv = engine.get("server")
        sid = str(engine.get("session_id") or "")
        if srv is None or not srv.is_running or not sid:
            return
        engine["stop_sent_at"] = time.monotonic()
        task["pause_reason"] = "正在中断当前模型请求/工具操作（原生 session/stop）…"
        self._persist(task)
        self.stateChanged.emit(task_id)
        self._append_activity(task, "system", "发送原生 session/stop 中断请求")

        def _stopped(_res, err):
            if err:
                self._append_activity(task, "system", f"session/stop 返回：{err}")

        srv.request("session/stop", {"sessionId": sid}, _stopped, timeout_ms=3000)

    def _proto_on_lifecycle(self, task_id: str, params: dict) -> None:
        task = self._tasks.get(task_id)
        engine = self._proto.get(task_id)
        if not task or not engine:
            return
        state = str(params.get("state") or "")
        if state == "faulted":
            self._append_activity(task, "system",
                                  f"Z Code 会话生命周期异常：{params.get('lastError') or ''}")
        if params.get("sessionId"):
            engine["lifecycle_session_id"] = str(params.get("sessionId"))

    def _proto_on_stderr(self, task_id: str, line: str) -> None:
        task = self._tasks.get(task_id)
        engine = self._proto.get(task_id)
        if not task or not engine:
            return
        engine["stderr_count"] = int(engine.get("stderr_count") or 0) + 1
        if engine["stderr_count"] <= 120:
            self._append_activity(task, "stderr", line[:600])
        hint = self._blocker_from_text(line)
        if hint and not task.get("blocker"):
            task["blocker"] = {"kind": "cli_output", "message": hint, "at": _now()}
            try:
                self._persist(task)
                self.stateChanged.emit(task_id)
            except Exception:
                pass

    def _proto_on_event(self, task_id: str, ev: dict) -> None:
        task = self._tasks.get(task_id)
        engine = self._proto.get(task_id)
        if not task or not engine or not isinstance(ev, dict):
            return
        turn_no = int(engine.get("turn_no") or 0)
        turn = next((t for t in task.get("turns") or []
                     if int(t.get("turn") or 0) == turn_no), None)
        if turn is None or turn.get("finished"):
            return
        typ = str(ev.get("type") or "")
        payload = ev.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        if typ == "oda.request.usage":
            if model_meter.record(turn, payload):
                task["usage_total"] = model_meter.total(task)
                self._persist(task)
            return
        if engine.get("session_id") and ev.get("sessionId") not in (None, "", engine["session_id"]):
            return
        if typ != "turn.started" and turn.get("turn_id") and ev.get("turnId") not in (None, "", turn["turn_id"]):
            return
        if typ == "turn.started":
            engine["turn_active"] = True
            engine["active_turn_id"] = str(ev.get("turnId") or "")
            turn["turn_id"] = engine["active_turn_id"]
            engine["active_tools"] = {}
            self._append_activity(task, "trace", "turn.started")
            if task.get("status") == "PAUSING":
                if engine.get("send_accepted") or engine.get("prompt_submitted"):
                    if engine.get("stop_sent_at"):
                        pass
                    else:
                        self._proto_send_stop(task_id)
                else:
                    engine["pause_stop_pending"] = True
            return
        if typ == "tool.updated":
            kind = str(payload.get("kind") or "")
            tid = str(payload.get("toolCallId") or "")
            name = str(payload.get("toolName") or "")
            tools = engine.setdefault("active_tools", {})
            if kind == "scheduled":
                if tid:
                    tools[tid] = {"name": name or "tool", "started_at": _now()}
                inp = payload.get("input")
                summary = _tool_call_summary(name or "tool",
                                             inp if isinstance(inp, dict) else {})
                task["live_tools"] = (list(task.get("live_tools") or []) +
                                      [summary])[-3:]
                self._append_activity(task, "trace", "tool: " + summary)
            elif kind == "started":
                if tid:
                    cur = tools.get(tid) or {"name": name or "tool"}
                    cur.update({"name": name or cur.get("name") or "tool",
                                "started_at": _now()})
                    tools[tid] = cur
            elif kind == "progress":
                pid = payload.get("pid")
                if pid:
                    engine.setdefault("active_pids", set()).add(int(pid))
                tail = str(payload.get("stdoutTail") or payload.get("outputPreview") or "")
                if tail:
                    task["live_text"] = tail.replace("\n", " ")[-200:]
            elif kind in ("result", "error", "batch"):
                if kind == "batch":
                    for tcid in payload.get("toolCallIds") or []:
                        tools.pop(str(tcid), None)
                elif tid:
                    tools.pop(tid, None)
                    if name:
                        task["live_tools"] = (list(task.get("live_tools") or []) +
                                              [f"{name} 完成"])[-3:]
            return
        if typ == "model.streaming":
            delta = str(payload.get("delta") or "")
            kind = str(payload.get("kind") or "")
            if delta and kind in ("text_delta", "reasoning_delta"):
                engine["stream_text"] = (str(engine.get("stream_text") or "") +
                                         delta)[-4000:]
                task["live_text"] = engine["stream_text"].replace("\n", " ")[-200:]
            return
        if typ == "permission.requested":
            task["blocker"] = {
                "kind": "permission",
                "message": f"等待权限交互：{payload.get('toolName') or ''}",
                "at": _now(),
            }
            try:
                self._persist(task)
                self.stateChanged.emit(task_id)
            except Exception:
                pass
            return
        if typ == "turn.completed":
            result_type = str(payload.get("resultType") or "")
            if task.get("status") == "PAUSING" or task_id in self._pausing:
                self._finalize_protocol_turn(
                    task, turn_no, "paused",
                    response=str(payload.get("response") or ""),
                    usage=payload.get("usage") or {},
                    result_type=result_type,
                    duration=payload.get("duration") or 0)
            elif result_type == "success":
                self._finalize_protocol_turn(
                    task, turn_no, "completed",
                    response=str(payload.get("response") or ""),
                    usage=payload.get("usage") or {},
                    result_type=result_type,
                    duration=payload.get("duration") or 0)
            elif result_type == "cancelled":
                self._finalize_protocol_turn(
                    task, turn_no, "cancelled",
                    response=str(payload.get("response") or ""),
                    usage=payload.get("usage") or {},
                    result_type=result_type,
                    duration=payload.get("duration") or 0)
            else:
                self._finalize_protocol_turn(
                    task, turn_no, "failed",
                    response=str(payload.get("response") or ""),
                    usage=payload.get("usage") or {},
                    error=f"Z Code turn 结束：{result_type or 'unknown error'}",
                    result_type=result_type,
                    duration=payload.get("duration") or 0)
            return
        if typ == "turn.failed":
            e = payload.get("error") or {}
            msg = str(e.get("message") or e.get("underlyingErrorMessage") or
                      payload.get("turnPhase") or "Z Code turn failed")
            if task.get("status") == "PAUSING" or task_id in self._pausing or task_id in self._stopping:
                self._finalize_protocol_turn(task, turn_no, "paused",
                                             error=msg, result_type="cancelled")
            else:
                self._finalize_protocol_turn(task, turn_no, "failed", error=msg,
                                             result_type="failed")
            return

    def _proto_fail_turn(self, task_id: str, turn_no: int, message: str) -> None:
        task = self._tasks.get(task_id)
        if not task:
            return
        if task.get("status") == "PAUSING":
            self._proto_force_pause(task_id, "暂停请求已生效")
            return
        self._finalize_protocol_turn(task, turn_no, "failed",
                                     error=str(message or "Z Code 错误")[:1000])

    def _proto_on_exit(self, task_id: str, code: int) -> None:
        task = self._tasks.get(task_id)
        engine = self._proto.get(task_id)
        if not task or not engine or engine.get("closing"):
            return
        turn_no = int(engine.get("turn_no") or 0)
        if task.get("status") in ("PAUSING",):
            self._close_proto_engine(task_id, cleanup=True)
            self._finalize_protocol_turn(task, turn_no, "paused",
                                         result_type="cancelled",
                                         error="Z Code app-server 已退出")
            return
        if task.get("status") in ACTIVE:
            self._close_proto_engine(task_id, cleanup=True)
            self._finalize_protocol_turn(task, turn_no, "failed",
                                         error=f"Z Code app-server 意外退出（{code}）")

    def _proto_on_timeout(self, task_id: str, turn_no: int) -> None:
        task = self._tasks.get(task_id)
        engine = self._proto.get(task_id)
        if not task or not engine or int(engine.get("turn_no") or 0) != turn_no:
            return
        if task.get("status") not in ("RUNNING", "PAUSING"):
            return
        self._timed_out.add(task_id)
        self._close_proto_engine(task_id, cleanup=True)
        self._finalize_protocol_turn(
            task, turn_no, "failed", result_type="timeout",
            error=f"Z Code 会话超过单轮上限（{self._protocol_timeout_seconds()}s）被终止")

    def _close_proto_engine(self, task_id: str, cleanup: bool = False) -> None:
        engine = self._proto.pop(task_id, None)
        if not engine:
            return
        engine["closing"] = True
        srv = engine.get("server")
        if srv is not None:
            try:
                srv.shutdown(kill_process_tree)
            except Exception:
                pass
        if cleanup:
            try:
                manager = engine.get("manager")
                if manager is not None:
                    manager.cleanup(engine.get("group") or "")
            except Exception:
                pass

    def _proto_force_pause(self, task_id: str, reason: str = "") -> None:
        task = self._tasks.get(task_id)
        if not task:
            return
        task = self._tasks.get(task_id)
        engine = self._proto.get(task_id)
        turn_no = int((engine or {}).get("turn_no") or
                      (task.get("turns") or [{}])[-1].get("turn") or 0)
        if reason and task.get("pause_reason") != reason:
            task["pause_reason"] = reason
        self._close_proto_engine(task_id, cleanup=False)
        self._finalize_protocol_turn(task, turn_no, "paused",
                                     result_type="cancelled")

    def _proto_pause_watchdog(self, task_id: str, force: bool = False) -> None:
        task = self._tasks.get(task_id)
        if not task or task.get("status") != "PAUSING":
            return
        engine = self._proto.get(task_id)
        if engine is None:
            self._proto_force_pause(task_id, "已暂停（会话已保留）")
            return
        turn_no = int(engine.get("turn_no") or 0)
        turn = next((t for t in task.get("turns") or []
                     if int(t.get("turn") or 0) == turn_no), None)
        if turn is not None and turn.get("finished"):
            return
        sent_at = float(engine.get("stop_sent_at") or 0.0)
        if engine.get("prompt_submitted") and not engine.get("send_accepted") and not sent_at:
            # The send request may still be in the CLI queue; wait briefly
            # until it is accepted and then issue session/stop immediately.
            elapsed_pending = time.monotonic() - float(engine.get("pause_requested_at") or time.monotonic())
            if elapsed_pending < 2.8:
                return
            force = True
        if sent_at:
            elapsed = time.monotonic() - sent_at
            if elapsed < 2.6 and not force:
                return
            self._append_activity(
                task, "system",
                "原生中断未在 2.6s 内返回，已终止本任务 Z Code/工具进程树（不改动用户独立打开的 OpticStudio）")
        self._set_pause_flag(task, False)
        self._proto_force_pause(task_id, "已暂停（已安全终止当前操作）")

    def _finalize_protocol_turn(self, task, turn_no, outcome, *, response="",
                                usage=None, error="", result_type="",
                                duration=0):
        task_id = task["task_id"]
        engine = self._proto.get(task_id)
        if engine is not None and int(engine.get("final_turn") or 0) == turn_no:
            return
        if engine is not None:
            engine["final_turn"] = turn_no
            engine["turn_active"] = False
            engine["active_tools"] = {}
            engine["active_pids"] = set()
            engine["prompt_submitted"] = False
            engine["send_accepted"] = False
        turn = next((t for t in task.get("turns") or []
                     if int(t.get("turn") or 0) == turn_no), None)
        if turn is not None and turn.get("finished"):
            return
        if turn is not None:
            turn["finished"] = True
            turn["finished_at"] = _now()
            turn["response"] = str(response or "")[:12000]
            turn["usage"] = usage if isinstance(usage, dict) else {}
            turn["result_type"] = result_type
            turn["duration_ms"] = duration
            if response:
                task["live_text"] = str(response).replace("\n", " ")[:200]
            task["usage_total"] = model_meter.total(task)
        task["active_tool_names"] = []
        task["blocker"] = {}
        self._set_pause_flag(task, False)
        paused = bool(task_id in self._pausing or task.get("pause_requested")
                      or task.get("status") == "PAUSING" or outcome == "paused")
        stopped = bool(task_id in self._stopping or task.get("status") == "STOPPED")
        if paused and not stopped:
            outcome = "paused"
        elif stopped:
            outcome = "stopped"

        # Refresh real model evidence from the isolated profile rollout.
        try:
            if engine is not None:
                manager = engine.get("manager") or ZCodeProfileManager(
                    self._profile_root(task_id))
                group = engine.get("group") or task.get("profile_group") or ""
                actual = manager.read_model_from_rollout(group)
                if actual.get("available"):
                    task["model"] = {
                        "provider_id": actual.get("provider_id"),
                        "model_id": actual.get("model_id"),
                        "upstream_model_id": actual.get("upstream_model_id"),
                        "request_count": actual.get("request_count"),
                        "usage": actual.get("usage"),
                        "last_session_file": actual.get("session"),
                    }
                    exp_pid = (turn or {}).get("provider_id") or task["model"].get("provider_id")
                    exp_mid = (turn or {}).get("model_id") or task["model"].get("model_id")
                    if turn is not None:
                        turn["model_check"] = manager.check_model(exp_pid, exp_mid, actual)
        except Exception:
            pass

        if not task.get("session_id") and engine is not None:
            sid = str(engine.get("session_id") or "")
            if sid:
                task["session_id"] = sid
                if turn is not None:
                    turn["session_id"] = sid

        if outcome == "paused":
            self._pausing.discard(task_id)
            task["status"] = "PAUSED"
            task["stage"] = "PAUSED"
            task["pause_requested"] = False
            task["pause_reason"] = ""
            task["paused_at"] = _now()
            task["error"] = {}
            if turn is not None:
                turn["status"] = "PAUSED"
                turn["error"] = error or "用户暂停（原生会话已保留，可继续）"
            if engine is not None:
                engine["stop_sent_at"] = 0.0
                engine["pause_stop_pending"] = False
                engine["stream_text"] = ""
            self._persist(task)
            self.stateChanged.emit(task_id)
            try:
                self._scan_results(task, force=True, async_mode=False)
            except Exception:
                pass
            self._persist(task)
            self.stateChanged.emit(task_id)
            self.finished.emit(task_id, "PAUSED")
            return

        if outcome == "stopped":
            self._stopping.discard(task_id)
            self._pausing.discard(task_id)
            task["status"] = "STOPPED"
            task["stage"] = "STOPPED"
            task["pause_requested"] = False
            task["pause_reason"] = ""
            task["error"] = {"stage": "STOPPED", "message": "用户停止", "at": _now()}
            if turn is not None:
                turn["status"] = "STOPPED"
                turn["error"] = "用户停止"
            self._close_proto_engine(task_id, cleanup=True)
            self._purge_protocol_cleanup(task_id, engine)
            self._persist(task)
            self.stateChanged.emit(task_id)
            try:
                self._scan_results(task, force=True, async_mode=False)
            except Exception:
                pass
            self._persist(task)
            self.stateChanged.emit(task_id)
            self.finished.emit(task_id, "STOPPED")
            return

        if outcome == "completed":
            self._pausing.discard(task_id)
            task["status"] = "SUCCEEDED"
            task["stage"] = "COMPLETED"
            task["pause_requested"] = False
            task["pause_reason"] = ""
            task["error"] = {}
            if turn is not None:
                turn["status"] = "SUCCEEDED"
                turn["error"] = ""
            keep_engine = bool(task.get("pending_instructions"))
            if not keep_engine:
                self._close_proto_engine(task_id, cleanup=True)
                self._purge_protocol_cleanup(task_id, engine)
            self._persist(task)
            self.stateChanged.emit(task_id)
            try:
                self._scan_results(task, force=True, async_mode=False)
            except Exception as exc:
                self._append_activity(task, "system", f"scan error: {exc}")
            self._persist(task)
            self._append_activity(task, "system",
                                  f"第 {turn_no} 轮结束：SUCCEEDED")
            self.stateChanged.emit(task_id)
            self.finished.emit(task_id, "SUCCEEDED")
            if keep_engine and task.get("pending_instructions"):
                nxt = task["pending_instructions"].pop(0)
                prompt = build_followup_prompt(
                    instruction=nxt, workspace=task["workspace"],
                    seed_info=task.get("seed_info"))
                self._start_turn(task, prompt, "followup",
                                 resume_session_id=task.get("session_id", ""),
                                 use_continue=not bool(task.get("session_id")),
                                 user_text=nxt)
            return

        if outcome == "cancelled":
            # Session interrupted (not by pause/stop): keep native session for
            # a fast continue, but clean the temporary provider config only
            # when the task is later stopped/closed.
            self._pausing.discard(task_id)
            task["status"] = "INTERRUPTED"
            task["stage"] = "INTERRUPTED"
            task["pause_requested"] = False
            task["pause_reason"] = ""
            task["error"] = {"stage": "CANCELLED",
                             "message": "Z Code 会话已中断；可继续同一会话",
                             "at": _now()}
            if turn is not None:
                turn["status"] = "INTERRUPTED"
                turn["error"] = error or "Z Code turn cancelled"
            self._persist(task)
            self.stateChanged.emit(task_id)
            try:
                self._scan_results(task, force=True, async_mode=False)
            except Exception:
                pass
            self._persist(task)
            self.stateChanged.emit(task_id)
            self.finished.emit(task_id, "INTERRUPTED")
            return

        # failed
        self._pausing.discard(task_id)
        self._stopping.discard(task_id)
        task["status"] = "FAILED"
        task["stage"] = "CLI_ERROR"
        task["pause_requested"] = False
        task["pause_reason"] = ""
        msg = str(error or result_type or "Z Code 会话失败")[:1000]
        task["error"] = {"stage": "CLI", "message": msg, "at": _now()}
        if turn is not None:
            turn["status"] = "FAILED"
            turn["error"] = msg
        self._close_proto_engine(task_id, cleanup=True)
        self._purge_protocol_cleanup(task_id, engine)
        self._persist(task)
        self.stateChanged.emit(task_id)
        try:
            self._scan_results(task, force=True, async_mode=False)
        except Exception:
            pass
        self._persist(task)
        self._append_activity(task, "system",
                              f"第 {turn_no} 轮结束：FAILED ({msg[:120]})")
        self.stateChanged.emit(task_id)
        self.finished.emit(task_id, "FAILED")

    def _purge_protocol_cleanup(self, task_id: str, engine) -> None:
        if engine is None:
            try:
                ZCodeProfileManager(self._profile_root(task_id)).cleanup(
                    self._tasks.get(task_id, {}).get("profile_group") or "")
            except Exception:
                pass
            return
        try:
            manager = engine.get("manager")
            if manager is not None:
                manager.cleanup(engine.get("group") or "")
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    # process finalization
    # ------------------------------------------------------------------ #
    def _finalize_turn(self, task: dict, turn_no: int, code: int,
                       extra_error: str = "") -> None:
        task_id = task["task_id"]
        if self._stopping and task.get("status") == "STOPPED":
            return
        if task.get("status") in TERMINAL:
            return
        proc = self._procs.get(task_id)
        watcher = self._watchers.pop(task_id, None)
        if watcher:
            try:
                self._read_new_trace(task, watcher, final=True)
            except Exception:
                pass
            for key in ("out_fh", "err_fh"):
                try:
                    watcher[key].close()
                except Exception:
                    pass
        turn = next((t for t in task.get("turns", [])
                     if int(t.get("turn", 0)) == turn_no), None)
        if turn is None:
            return
        wsid = str((watcher or {}).get("session_id") or "")
        if wsid:
            if not task.get("session_id"):
                task["session_id"] = wsid
            if not turn.get("session_id"):
                turn["session_id"] = wsid
        # parse stdout summary JSON (same format as zcode --json)
        summary = {}
        try:
            raw = Path(turn["stdout_log"]).read_text(encoding="utf-8", errors="replace")
            cands = [raw]
            for i, line in enumerate(raw.splitlines()):
                if line.strip().startswith("{"):
                    cands.append("\n".join(raw.splitlines()[i:]))
            for cand in reversed(cands):
                cand = cand.strip()
                if not cand.startswith("{"):
                    continue
                try:
                    data = json.loads(cand)
                except ValueError:
                    continue
                if isinstance(data, dict) and ("sessionId" in data or "usage" in data
                                               or "response" in data):
                    summary = data
                    break
        except OSError:
            pass
        turn["exit_code"] = int(code)
        turn["finished_at"] = _now()
        turn["finished"] = True
        if summary:
            if summary.get("sessionId"):
                task["session_id"] = str(summary["sessionId"])
                turn["session_id"] = task["session_id"]
            turn["usage"] = summary.get("usage") or {}
            turn["response"] = str(summary.get("response") or "")[:12000]
        task["usage_total"] = model_meter.total(task)
        if not turn.get("response"):
            # fall back to the latest rollout response text
            try:
                texts = []
                rd = (self._profile_root(task_id) / "profiles" / task["profile_group"]
                      / "home" / ".zcode" / "cli" / "rollout")
                if rd.exists():
                    latest = sorted(rd.glob("model-io-*.jsonl"), key=lambda x: x.stat().st_mtime)
                    if latest:
                        for line in latest[-1].read_text(encoding="utf-8", errors="replace").splitlines():
                            try:
                                rec = json.loads(line)
                                txt = (rec.get("response") or {}).get("text")
                                if txt:
                                    texts.append(str(txt))
                            except Exception:
                                pass
                        if texts:
                            turn["response"] = texts[-1][:12000]
            except Exception:
                pass
        # finalize profile & model lock info
        try:
            manager = ZCodeProfileManager(self._profile_root(task_id))
            actual = manager.read_model_from_rollout(task["profile_group"])
            if actual.get("available"):
                task["model"] = {
                    "provider_id": actual.get("provider_id"),
                    "model_id": actual.get("model_id"),
                    "upstream_model_id": actual.get("upstream_model_id"),
                    "request_count": actual.get("request_count"),
                    "usage": actual.get("usage"),
                    "last_session_file": actual.get("session"),
                }
                if task["model"].get("provider_id") and task["model"].get("model_id"):
                    exp_pid = turn.get("provider_id") or task["model"].get("provider_id")
                    exp_mid = turn.get("model_id") or task["model"].get("model_id")
                    turn["model_check"] = manager.check_model(
                        exp_pid, exp_mid, actual)
            cleanup = manager.cleanup(task["profile_group"])
            turn["profile_cleanup"] = cleanup
        except Exception as exc:
            turn["profile_cleanup"] = {"error": str(exc)[:200]}
        if not task.get("session_id"):
            sid = self._session_from_profile(task)
            if sid:
                task["session_id"] = sid
                turn["session_id"] = sid
        stopped = task_id in self._stopping
        timed_out = task_id in self._timed_out
        paused = task_id in self._pausing
        self._stopping.discard(task_id)
        self._timed_out.discard(task_id)
        self._pausing.discard(task_id)
        task["blocker"] = {}
        if stopped:
            task["status"] = "STOPPED"
            task["stage"] = "STOPPED"
            task["pause_requested"] = False
            task["pause_reason"] = ""
            turn["status"] = "STOPPED"
            turn["error"] = "用户停止"
        elif timed_out:
            task["status"] = "FAILED"
            task["stage"] = "TIMEOUT"
            task["pause_requested"] = False
            task["pause_reason"] = ""
            turn["status"] = "FAILED"
            turn["error"] = "Z Code CLI 超时"
            task["error"] = {"stage": "TIMEOUT",
                             "message": f"第 {turn_no} 轮超过单轮上限被停止",
                             "at": _now()}
        elif paused:
            task["status"] = "PAUSED"
            task["stage"] = "PAUSED"
            task["pause_requested"] = False
            task["pause_reason"] = ""
            task["paused_at"] = _now()
            task["error"] = {}
            turn["status"] = "PAUSED"
            turn["error"] = "用户暂停（已保留 Z Code 会话，可继续）"
        elif code == 0 and not extra_error:
            task["status"] = "SUCCEEDED"
            task["stage"] = "COMPLETED"
            turn["status"] = "SUCCEEDED"
            task["error"] = {}
        else:
            task["status"] = "FAILED"
            task["stage"] = "CLI_ERROR"
            turn["status"] = "FAILED"
            tail = _tail_file(Path(turn["stderr_log"]), 8)
            err = extra_error or f"Z Code CLI 退出码 {code}"
            if tail:
                err += "： " + " | ".join(tail)[:600]
            turn["error"] = err[:1000]
            task["error"] = {"stage": "CLI", "message": err[:1000],
                             "at": _now()}
        if task.get("status") != "PAUSED":
            task["pause_requested"] = False
            task["pause_reason"] = ""
        self._procs.pop(task_id, None)
        try:
            self._scan_results(task, force=True, async_mode=False)
        except Exception as exc:
            self._append_activity(task, "system", f"scan error: {exc}")
        self._tasks[task_id] = task
        self._persist(task)
        self._append_activity(task, "system",
                              f"第 {turn_no} 轮结束：{task['status']} (exit={code})")
        self.stateChanged.emit(task_id)
        self.finished.emit(task_id, task["status"])
        # run queued instruction automatically after a successful turn
        if task["status"] == "SUCCEEDED" and task.get("pending_instructions"):
            nxt = task["pending_instructions"].pop(0)
            prompt = build_followup_prompt(instruction=nxt, workspace=task["workspace"],
                                           seed_info=task.get("seed_info"))
            self._start_turn(task, prompt, "followup",
                             resume_session_id=task.get("session_id", ""),
                             use_continue=not bool(task.get("session_id")),
                             user_text=nxt)
            return
        if task["status"] in ("FAILED", "STOPPED", "INTERRUPTED") and \
                task.get("pending_instructions"):
            # keep queued instruction persisted; user can press continue
            pass

    def _on_timeout(self, task_id: str, turn_no: int) -> None:
        task = self._tasks.get(task_id)
        if not task or task.get("status") != "RUNNING":
            return
        last_turn = int((task.get("turns") or [{}])[-1].get("turn") or 0)
        if last_turn != turn_no:
            return  # stale timer from an earlier turn
        proc = self._procs.get(task_id)
        self._timed_out.add(task_id)
        pid = 0
        if proc:
            try:
                pid = int(proc.processId() or 0)
            except Exception:
                pid = 0
        if pid:
            try:
                kill_process_tree(pid)
            except Exception:
                pass
        if proc:
            try:
                proc.kill()
                proc.waitForFinished(3000)
            except Exception:
                pass
        if task.get("status") == "RUNNING":
            self._finalize_turn(task, turn_no, -9)

    # ------------------------------------------------------------------ #
    # live trace polling from rollout/log JSONL
    # ------------------------------------------------------------------ #
    def _poll_traces(self) -> None:
        active = False
        pausing_proto = False
        for task_id, task in list(self._tasks.items()):
            status = task.get("status")
            if status not in ("RUNNING", "PAUSING"):
                continue
            if self._is_protocol_task(task):
                active = True
                if status == "PAUSING":
                    pausing_proto = True
                    self._proto_pause_watchdog(task_id)
                continue
            active = True
            watcher = self._watchers.get(task_id)
            if not watcher:
                if status == "PAUSING":
                    self._check_pause(task_id)
                continue
            try:
                self._read_new_trace(task, watcher, final=False)
            except Exception:
                pass
            if status == "PAUSING":
                self._check_pause(task_id)
            else:
                self._refresh_blocker(task, watcher)
        try:
            self._timer.setInterval(
                160 if pausing_proto else (650 if active else 1500))
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    # pause / external blocker / active conversation helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _blocker_from_text(text: str) -> str:
        raw = str(text or "").strip()
        if not raw:
            return ""
        low = raw.lower()
        if "opticstudio" not in low and "zemax" not in low and "zos" not in low:
            return ""
        keys = ("license", "licence", "授权", "激活", "activation", "sign in",
                "sign-in", "login", "log in", "登录", "许可", "entitlement",
                "security key", "dongle", "not running", "cannot connect",
                "could not start", "无法启动", "无法连接")
        if any(k in low for k in keys):
            one = " ".join(raw.split())[:180]
            return f"等待处理 OpticStudio/授权交互：{one}"
        return ""

    @staticmethod
    def _window_blocker() -> dict:
        if sys.platform != "win32":
            return {}
        try:
            import ctypes
            from ctypes import wintypes
            import psutil
            user32 = ctypes.windll.user32
            found = {}

            @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            def _cb(hwnd, _lparam):
                try:
                    if not user32.IsWindowVisible(hwnd):
                        return True
                    length = int(user32.GetWindowTextLengthW(hwnd))
                    if length <= 0:
                        return True
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    title = str(buf.value or "").strip()
                    if not title:
                        return True
                    cls_buf = ctypes.create_unicode_buffer(256)
                    user32.GetClassNameW(hwnd, cls_buf, 256)
                    cls = str(cls_buf.value or "")
                    pid = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    try:
                        pname = psutil.Process(int(pid.value)).name().lower()
                    except Exception:
                        pname = ""
                    if "opticstudio" not in pname and "zemax" not in pname:
                        return True
                    tl = title.lower()
                    keywords = ("license", "licence", "授权", "激活", "activation",
                                "sign in", "sign-in", "login", "log in", "登录",
                                "许可", "entitlement", "security key", "dongle",
                                "error", "warning", "警告", "错误")
                    if cls == "#32770" or any(k in tl for k in keywords):
                        found.update({
                            "kind": "external_dialog",
                            "process": pname,
                            "window_title": title,
                            "message": f"等待用户处理 {pname} 窗口：{title}",
                            "at": _now(),
                        })
                        return False
                except Exception:
                    pass
                return True

            user32.EnumWindows(_cb, 0)
            return found
        except Exception:
            return {}

    def _refresh_blocker(self, task: dict, watcher: dict) -> None:
        task_id = task["task_id"]
        if task.get("status") not in ("RUNNING", "PAUSING"):
            return
        now = time.time()
        hint = str(watcher.get("blocker_hint") or "")
        if hint and now - float(watcher.get("blocker_hint_ts") or 0) > 45:
            hint = ""
            watcher["blocker_hint"] = ""
        blocker = {}
        if hint:
            blocker = {"kind": "cli_output", "message": hint, "at": _now()}
        else:
            if now - float(watcher.get("last_blocker_check") or 0) >= 1.5:
                watcher["last_blocker_check"] = now
                watcher["blocker_cache"] = self._window_blocker()
            win = watcher.get("blocker_cache") or {}
            if win:
                blocker = dict(win)
        old = task.get("blocker") or {}
        if (bool(blocker) != bool(old)
                or (blocker and blocker.get("message") != old.get("message"))):
            task["blocker"] = blocker
            try:
                self._persist(task)
            except Exception:
                pass
            self.stateChanged.emit(task_id)

    def _update_watcher_from_log(self, task: dict, watcher: dict, rec: dict) -> None:
        sid = rec.get("sessionId")
        if isinstance(sid, str) and sid.startswith("sess_"):
            watcher["session_id"] = sid
            if not task.get("session_id"):
                task["session_id"] = sid
        event = str(rec.get("event") or "")
        ctx = rec.get("context") or {}
        tool_id = str(rec.get("toolCallId") or ctx.get("toolCallId") or "")
        now_ts = time.time()
        if event == "tool.call.started":
            key = tool_id or f"tool-{now_ts}"
            watcher.setdefault("active_tool_calls", {})[key] = {
                "name": str(ctx.get("toolName") or rec.get("toolName") or "tool"),
                "started_at": rec.get("timestamp") or _now(),
            }
            watcher["last_tool_event"] = now_ts
        elif event in ("tool.call.completed", "tool.call.failed",
                       "tool.call.cancelled", "tool.call.cancelled_after_turn_stop"):
            if tool_id:
                watcher.setdefault("active_tool_calls", {}).pop(tool_id, None)
            else:
                active = watcher.setdefault("active_tool_calls", {})
                if active:
                    active.pop(next(iter(active)), None)
            watcher["last_tool_event"] = now_ts
        elif event == "tool.bash.process.started":
            pid = ctx.get("pid") or rec.get("pid") or ""
            if pid != "":
                watcher.setdefault("active_bash", {})[str(pid)] = {
                    "toolCallId": tool_id,
                    "started_at": rec.get("timestamp") or _now(),
                }
            watcher["last_tool_event"] = now_ts
        elif event == "tool.bash.process.exited":
            pid = ctx.get("pid") or rec.get("pid") or ""
            if pid != "":
                watcher.setdefault("active_bash", {}).pop(str(pid), None)
            watcher["last_tool_event"] = now_ts

    def _check_pause(self, task_id: str) -> None:
        task = self._tasks.get(task_id)
        if not task or task.get("status") != "PAUSING":
            return
        proc = self._procs.get(task_id)
        watcher = self._watchers.get(task_id)
        if proc is None:
            # Process already exited; finalize should have handled it. If the
            # status is still PAUSING (e.g. external recovery), settle it.
            task["status"] = "PAUSED"
            task["stage"] = "PAUSED"
            task["pause_requested"] = False
            task["pause_reason"] = ""
            task["paused_at"] = _now()
            task["error"] = {}
            for t in task.get("turns") or []:
                if t.get("status") == "RUNNING":
                    t["status"] = "PAUSED"
                    t["error"] = "用户暂停（已保留 Z Code 会话，可继续）"
                    t["finished_at"] = _now()
            try:
                self._scan_results(task, force=True, async_mode=False)
            except Exception:
                pass
            self._persist(task)
            self.stateChanged.emit(task_id)
            return
        if watcher is not None:
            try:
                self._read_new_trace(task, watcher, final=False)
            except Exception:
                pass
        sid = str(task.get("session_id") or (watcher or {}).get("session_id") or "")
        if sid and not task.get("session_id"):
            task["session_id"] = sid
        active_tools = dict((watcher or {}).get("active_tool_calls") or {})
        active_bash = dict((watcher or {}).get("active_bash") or {})
        names = sorted({str(v.get("name") or "tool")
                        for v in active_tools.values() if isinstance(v, dict)})
        if not sid or active_tools or active_bash:
            if active_tools:
                reason = "正在暂停：等待 " + "、".join(names[:2] or ["当前工具"]) + " 操作完成"
            elif active_bash:
                reason = "正在暂停：等待当前工具/外部进程完成"
            else:
                reason = "正在暂停：等待 Z Code 会话建立完成"
            if (task.get("pause_reason") != reason
                    or list(task.get("active_tool_names") or []) != names):
                task["pause_reason"] = reason
                task["active_tool_names"] = names
                try:
                    self._persist(task)
                except Exception:
                    pass
                self.stateChanged.emit(task_id)
            return
        # Safe checkpoint reached: no active tool/bash process, session persisted.
        self._pausing.add(task_id)
        task["pause_reason"] = "正在暂停：正在保存会话并安全中断 Z Code CLI…"
        task["blocker"] = {}
        self._persist(task)
        self.stateChanged.emit(task_id)
        pid = int(task.get("pid") or 0)
        if not pid:
            try:
                pid = int(proc.processId() or 0)
            except Exception:
                pid = 0
        if pid:
            try:
                kill_process_tree(pid)
            except Exception:
                pass
        try:
            proc.kill()
            proc.waitForFinished(3000)
        except Exception:
            pass
        if task.get("status") == "PAUSING":
            turn_no = int((task.get("turns") or [{}])[-1].get("turn") or 0)
            self._finalize_turn(task, turn_no, -16)

    def _read_new_trace(self, task: dict, watcher: dict, final: bool = False) -> None:
        offsets = watcher.setdefault("offsets", {})
        # 1) rollout files: actual model outputs/tool calls
        rdir = watcher.get("rollout_dir")
        if rdir and Path(rdir).exists():
            files = sorted(Path(rdir).glob("model-io-*.jsonl"),
                           key=lambda p: p.stat().st_mtime)
            for f in files:
                key = str(f)
                try:
                    size = f.stat().st_size
                except OSError:
                    continue
                start = int(offsets.get(key, 0))
                if size <= start:
                    continue
                try:
                    with open(f, "rb") as fh:
                        fh.seek(start)
                        raw = fh.read()
                except OSError:
                    continue
                offsets[key] = start + len(raw)
                for line in raw.decode("utf-8", "replace").splitlines():
                    if not line.strip():
                        continue
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    if rec.get("type") != "model_io":
                        continue
                    resp = rec.get("response") or {}
                    model = rec.get("model") or {}
                    dur = rec.get("durationMs")
                    self._append_activity(
                        task, "trace",
                        f"model {model.get('providerId')}/{model.get('modelId')} "
                        f"-> {resp.get('modelId')} ({dur}ms)")
                    txt = str(resp.get("text") or "").strip()
                    if txt:
                        task["live_text"] = txt.replace("\n", " ")[:200]
                        self._append_activity(task, "trace",
                                              "text: " + txt.replace("\n", " ")[:400])
                    for tc in resp.get("toolCalls") or []:
                        name = str(tc.get("name") or "tool")
                        inp = tc.get("input")
                        if not isinstance(inp, dict):
                            inp = {"value": inp}
                        summary = _tool_call_summary(name, inp)
                        task["live_tools"] = (list(task.get("live_tools") or []) + [summary])[-3:]
                        self._append_activity(task, "trace",
                                              "tool: " + summary)
                    # accumulate live usage/model
                    try:
                        m = task.setdefault("model", {})
                        if resp.get("modelId"):
                            m["upstream_model_id"] = resp.get("modelId")
                        m["provider_id"] = model.get("providerId") or m.get("provider_id")
                        m["model_id"] = model.get("modelId") or m.get("model_id")
                        m["request_count"] = int(m.get("request_count", 0)) + 1
                    except Exception:
                        pass
        # 2) CLI log events (phase/status)
        ldir = watcher.get("log_dir")
        if ldir and Path(ldir).exists():
            files = sorted(Path(ldir).glob("zcode-*.jsonl"),
                           key=lambda p: p.stat().st_mtime)[-1:]
            for f in files:
                key = "log:" + str(f)
                try:
                    size = f.stat().st_size
                except OSError:
                    continue
                start = int(offsets.get(key, 0))
                if size <= start:
                    continue
                try:
                    with open(f, "rb") as fh:
                        fh.seek(start)
                        raw = fh.read()
                except OSError:
                    continue
                offsets[key] = start + len(raw)
                for line in raw.decode("utf-8", "replace").splitlines():
                    if not line.strip():
                        continue
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    self._update_watcher_from_log(task, watcher, rec)
                    event = str(rec.get("event") or "")
                    if event in ("turn.started", "bootstrap.app.startup.completed",
                                 "model.request.started", "model.request.completed",
                                 "turn.phase.started") or "tool" in event:
                        msg = str(rec.get("message") or event)
                        self._append_activity(task, "cli",
                                              f"{event}: {msg}"[:500])
                    hint = self._blocker_from_text(
                        f"{event} {rec.get('message') or ''}")
                    if hint:
                        watcher["blocker_hint"] = hint
                        watcher["blocker_hint_ts"] = time.time()

    # ------------------------------------------------------------------ #
    # results / integrity
    # ------------------------------------------------------------------ #
    @staticmethod
    def _workspace_sig(task: dict) -> tuple:
        """Cheap stat-only signature of artifacts + protected assets."""
        ws = Path(task["workspace"])
        items = []
        for top in ("output", "work", "scripts"):
            base = ws / top
            if not base.exists():
                continue
            for root, dirs, files in os.walk(base):
                dirs[:] = [d for d in dirs
                           if d not in (".git", "__pycache__", "node_modules")]
                relroot = Path(root).relative_to(ws).as_posix()
                for fn in files:
                    fp = Path(root) / fn
                    try:
                        st = fp.stat()
                        items.append((relroot + "/" + fn, st.st_size,
                                      st.st_mtime_ns))
                    except OSError:
                        pass
        try:
            for fp in ws.glob("*.zmx"):
                if fp.is_file():
                    st = fp.stat()
                    items.append((fp.name, st.st_size, st.st_mtime_ns))
        except OSError:
            pass
        items.sort()
        protected = []
        for item in task.get("protected_assets") or []:
            fp = Path(item.get("path") or "")
            try:
                st = fp.stat()
                protected.append((str(fp), st.st_size, st.st_mtime_ns))
            except OSError:
                protected.append((str(fp), -1, -1))
        return (tuple(items), tuple(protected))

    def _scan_results_sync(self, task: dict, sig: tuple | None = None) -> dict:
        with self._scan_results_lock:
            return self._scan_results_sync_unlocked(task, sig)

    def _scan_results_sync_unlocked(self, task: dict, sig: tuple | None = None) -> dict:
        task_id = task["task_id"]
        ws = Path(task["workspace"])
        output = ws / "output"
        if sig is None:
            sig = self._workspace_sig(task)
        with self._scan_lock:
            cache = self._scan_cache.setdefault(task_id, {})
            hash_cache = cache.setdefault("hashes", {})
            old_result_info = cache.get("result_info")
            old_report_info = cache.get("report_info")
            old_result = cache.get("result_raw")
            old_report = cache.get("report_raw", "")
        zmx = []
        files = []
        for top in ("output", "work", "scripts"):
            base = ws / top
            if not base.exists():
                continue
            for root, dirs, fnames in os.walk(base):
                dirs[:] = [d for d in dirs
                           if d not in (".git", "__pycache__", "node_modules")]
                for fn in fnames:
                    fp = Path(root) / fn
                    if not fp.is_file() or fp.is_symlink():
                        continue
                    rel = fp.relative_to(ws).as_posix()
                    try:
                        st = fp.stat()
                    except OSError:
                        continue
                    hkey = (str(fp), st.st_size, st.st_mtime_ns)
                    sha = hash_cache.get(hkey)
                    if sha is None:
                        try:
                            sha = _sha_file(fp)
                        except OSError:
                            continue
                        hash_cache[hkey] = sha
                    if fp.suffix.lower() == ".zmx":
                        zmx.append({
                            "path": str(fp), "relative": rel,
                            "bytes": st.st_size, "sha256": sha,
                            "mtime": datetime.fromtimestamp(
                                st.st_mtime).astimezone().isoformat(
                                    timespec="seconds"),
                        })
                    if rel.startswith("output/") and fp.suffix.lower() in (
                            ".json", ".md", ".txt", ".csv", ".png", ".jpg",
                            ".jpeg", ".svg", ".log", ".zmx"):
                        files.append({"relative": rel, "bytes": st.st_size,
                                      "sha256": sha})
        try:
            for fp in ws.glob("*.zmx"):
                if fp.is_file() and fp.suffix.lower() == ".zmx":
                    st = fp.stat()
                    hkey = (str(fp), st.st_size, st.st_mtime_ns)
                    sha = hash_cache.get(hkey)
                    if sha is None:
                        sha = _sha_file(fp); hash_cache[hkey] = sha
                    zmx.append({
                        "path": str(fp), "relative": fp.name,
                        "bytes": st.st_size, "sha256": sha,
                        "mtime": datetime.fromtimestamp(
                            st.st_mtime).astimezone().isoformat(
                                timespec="seconds"),
                    })
        except OSError:
            pass
        zmx.sort(key=lambda z: z["relative"])
        files.sort(key=lambda f: f["relative"])
        # result JSON + report: only re-read when mtime/size changed
        result = {}
        result_path = output / "harness_result.json"
        if not result_path.exists():
            for cand in sorted(output.glob("*.json")):
                try:
                    d = _read_json(cand)
                except Exception:
                    d = None
                if isinstance(d, dict) and d.get("schema") == "oda.harness_result/1":
                    result_path = cand
                    break
        if result_path.exists():
            try:
                st = result_path.stat()
                info = (str(result_path), st.st_size, st.st_mtime_ns)
                if old_result_info == info and isinstance(old_result, dict):
                    result = dict(old_result)
                else:
                    data = _read_json(result_path)
                    result = dict(data) if isinstance(data, dict) else {}
                    result["_path"] = str(result_path)
                    with self._scan_lock:
                        cache["result_info"] = info
                        cache["result_raw"] = dict(result)
            except OSError:
                pass
        final_zmx = ""
        # The final deliverable is determined ONLY by the actual task result
        # (harness_result.json schema 1 + existing candidate_zmx inside the
        # workspace).  All other ZMX files are intermediate design outputs.
        if result.get("schema") == "oda.harness_result/1":
            cand_rel = str(result.get("candidate_zmx") or "").strip()
            if cand_rel:
                try:
                    cp = Path(cand_rel)
                    if not cp.is_absolute():
                        cp = ws / cp
                    cp_res = cp.resolve()
                    cp_res.relative_to(ws.resolve())
                    if (cp_res.exists() and cp_res.is_file()
                            and cp_res.suffix.lower() == ".zmx"):
                        final_zmx = str(cp_res)
                except Exception:
                    final_zmx = ""
        report_md = ""
        rp = output / "report.md"
        if rp.exists():
            try:
                st = rp.stat()
                info = (str(rp), st.st_size, st.st_mtime_ns)
                if old_report_info == info:
                    report_md = old_report
                else:
                    report_md = rp.read_text(encoding="utf-8", errors="replace")[:12000]
                    with self._scan_lock:
                        cache["report_info"] = info
                        cache["report_raw"] = report_md
            except OSError:
                report_md = ""
        if not result:
            result = {
                "schema": "oda.harness_result/0",
                "status": "",
                "summary": "尚未找到 output/harness_result.json",
                "candidate_zmx": "",
            }
        if final_zmx and Path(final_zmx).exists():
            final_sha = hash_cache.get((str(Path(final_zmx)),
                                         Path(final_zmx).stat().st_size,
                                         Path(final_zmx).stat().st_mtime_ns))
            if final_sha is None:
                final_sha = _sha_file(Path(final_zmx))
            result.setdefault("candidate_zmx", os.path.relpath(final_zmx, ws))
            result.setdefault("candidate_sha256", final_sha)
            result["_candidate_sha256_actual"] = final_sha
            result["_candidate_sha_matches"] = (
                not result.get("candidate_sha256")
                or str(result.get("candidate_sha256")).lower() == final_sha.lower())
        final_resolved = None
        if final_zmx:
            try:
                final_resolved = Path(final_zmx).resolve()
            except Exception:
                final_resolved = None
        for z in zmx:
            try:
                is_final = bool(
                    final_resolved is not None
                    and Path(z.get("path") or "").resolve() == final_resolved)
            except Exception:
                is_final = False
            z["is_final"] = is_final
            z["role"] = "final" if is_final else "intermediate"
            z["label"] = "最终设计" if is_final else "中间设计成果"
        intermediate_zmx = [z for z in zmx if not z.get("is_final")]
        changed = []
        for item in task.get("protected_assets") or []:
            fp = Path(item.get("path") or "")
            if not fp.exists():
                changed.append({**item, "exists_now": False})
                continue
            try:
                st = fp.stat()
                hkey = (str(fp), st.st_size, st.st_mtime_ns)
                now_sha = hash_cache.get(hkey)
                if now_sha is None:
                    now_sha = _sha_file(fp)
                    hash_cache[hkey] = now_sha
            except OSError:
                changed.append({**item, "exists_now": False})
                continue
            if now_sha != item.get("sha256"):
                changed.append({**item, "now_sha256": now_sha})
        artifacts = {
            "zmx": zmx, "intermediate_zmx": intermediate_zmx,
            "files": files, "final_zmx": final_zmx,
            "report_md": report_md, "result_path": result.get("_path", ""),
        }
        integrity = {"original_assets_unchanged": not changed,
                     "changed": changed}
        with self._scan_lock:
            cache["sig"] = sig
            cache["artifacts"] = artifacts
            task["artifacts"] = artifacts
            task["result"] = result
            task["integrity"] = integrity
        return artifacts

    def _scan_thread(self, task: dict, sig: tuple | None) -> None:
        task_id = task["task_id"]
        try:
            if self._shutdown:
                return
            self._scan_results_sync(task, sig)
        except Exception as exc:  # noqa: BLE001
            if not self._shutdown:
                try:
                    self._append_activity(task, "system", f"scan error: {exc}")
                except Exception:
                    pass
        finally:
            self._scan_busy.discard(task_id)
            if not self._shutdown:
                try:
                    self.scanUpdated.emit(task_id)
                except Exception:
                    pass

    def _scan_results(self, task: dict, *, force: bool = False,
                      async_mode: bool = True) -> dict:
        """Incremental artifact scan.

        Polling schedules a background daemon thread that computes the cheap
        stat signature, hashes only changed files and parses result/report;
        the UI thread only returns the cached snapshot. Finalization calls
        sync with force=True so completed states/tests have results immediately.
        """
        task_id = task["task_id"]
        with self._scan_lock:
            cache = self._scan_cache.get(task_id) or {}
        if async_mode:
            if self._shutdown or task_id in self._scan_busy:
                return cache.get("artifacts") or {}
            self._scan_busy.add(task_id)
            self._scan_threads = [t for t in self._scan_threads if t.is_alive()]
            th = threading.Thread(target=self._scan_thread, args=(task, None),
                                  daemon=True, name=f"harness-scan-{task_id}")
            self._scan_threads.append(th)
            th.start()
            return cache.get("artifacts") or {}
        sig = self._workspace_sig(task)
        if (not force and cache.get("sig") == sig
                and cache.get("artifacts") is not None):
            return cache.get("artifacts") or {}
        return self._scan_results_sync(task, sig)

    # ------------------------------------------------------------------ #
    # user actions / state
    # ------------------------------------------------------------------ #
    def _find_task(self, project, task_id: str) -> dict | None:
        tid = str(task_id or "")
        if not tid:
            return None
        task = self._tasks.get(tid)
        if task is not None:
            if project is not None and not self._task_belongs_to_project(task, project):
                return None
            return task
        task_dir = self._task_dir(project, tid)
        task = self._load_task_from_dir(task_dir)
        if task is not None and self._task_belongs_to_project(task, project):
            self._tasks[tid] = task
        return task

    @staticmethod
    def _pid_is_cli(pid: int) -> bool:
        if int(pid or 0) <= 0:
            return False
        try:
            import psutil
            p = psutil.Process(int(pid))
            if "node" not in (p.name() or "").lower():
                return False
            cmd = p.cmdline() or []
            return "zcode.cjs" in " ".join(cmd) and "-p" in cmd
        except Exception:
            return False

    def _pid_matches_task(self, task: dict, pid: int) -> bool:
        if int(pid or 0) <= 0:
            return False
        try:
            import psutil
            p = psutil.Process(int(pid))
            if p.status() == psutil.STATUS_ZOMBIE:
                return False
            try:
                if str(Path(p.cwd()).resolve()).lower() == \
                        str(Path(task.get("workspace") or "").resolve()).lower():
                    return True
            except Exception:
                pass
            cmd = " ".join(p.cmdline() or [])
            return "zcode.cjs" in cmd
        except Exception:
            return False

    def _reconcile_if_stale(self, task: dict) -> dict:
        if task.get("status") not in ACTIVE:
            return task
        tid = task.get("task_id") or ""
        proto_engine = self._proto.get(tid)
        if proto_engine is not None and proto_engine.get("server") is not None \
                and proto_engine["server"].is_running:
            return task
        proc = self._procs.get(tid)
        if proc is not None:
            # QProcess is still owned by this live service; its finished
            # signal will settle the task (even if the OS process already
            # exited but the queued signal has not been delivered yet).
            return task
        pid = int(task.get("pid") or 0)
        if self._pid_matches_task(task, pid) or self._pid_is_cli(pid):
            return task
        # stale running/pausing task after app crash/restart
        task = dict(task)
        try:
            if not task.get("session_id"):
                task["session_id"] = self._session_from_profile(task)
        except Exception:
            pass
        recovering_pause = bool(
            task.get("status") == "PAUSING" or task.get("pause_requested"))
        if recovering_pause and task.get("session_id"):
            task["status"] = "PAUSED"
            task["stage"] = "PAUSED"
            task["pause_requested"] = False
            task["pause_reason"] = ""
            task["paused_at"] = task.get("paused_at") or _now()
            task["error"] = {}
            for t in task.get("turns") or []:
                if t.get("status") == "RUNNING":
                    t["status"] = "PAUSED"
                    t["error"] = "用户暂停（已保留 Z Code 会话，可继续）"
                    t["finished_at"] = _now()
        else:
            task["status"] = "INTERRUPTED"
            task["stage"] = "INTERRUPTED"
            task["pause_requested"] = False
            task["error"] = {
                "stage": "RECOVERY",
                "message": "检测到 Z Code CLI 进程已不存在；任务标记为 INTERRUPTED，可用“继续任务”恢复同一会话",
                "at": _now(),
            }
            for t in task.get("turns") or []:
                if t.get("status") == "RUNNING":
                    t["status"] = "INTERRUPTED"
                    t["finished_at"] = _now()
        task["blocker"] = {}
        try:
            manager = ZCodeProfileManager(self._profile_root(task["task_id"]))
            manager.cleanup(task.get("profile_group") or "")
        except Exception:
            pass
        try:
            self._scan_results(task, force=True, async_mode=False)
        except Exception:
            pass
        self._persist(task)
        self._tasks[task["task_id"]] = task
        return task

    def _get_active_task(self, project):
        raw = self._read_active_raw(project)
        if raw is not None:
            tid = raw["task_id"]
            draft = raw["draft"]
            task = self._find_task(project, tid) if tid else None
            return task, {"task_id": tid, "draft": draft}
        # Legacy projects created before 2.0.1 have no active_session.json.
        # Detect a live paused/running conversation once; never auto-promote
        # completed historical tasks into the active conversation.
        key = self._project_id(project)
        if key in self._fallback_scanned:
            return None, {"task_id": "", "draft": ""}
        self._fallback_scanned.add(key)
        root = self._tasks_root(project)
        candidates = []
        if root.exists():
            for d in sorted(root.iterdir()):
                if not d.is_dir():
                    continue
                t = self._load_task_from_dir(d)
                if (t and self._task_belongs_to_project(t, project)
                        and t.get("status") in ("RUNNING", "PAUSING", "PAUSED")):
                    candidates.append(t)
        if candidates:
            candidates.sort(key=lambda t: str(t.get("updated_at") or ""), reverse=True)
            task = candidates[0]
            self._tasks[task["task_id"]] = task
            try:
                self._write_active(project, task_id=task["task_id"])
            except Exception:
                pass
            return task, {"task_id": task["task_id"], "draft": ""}
        return None, {"task_id": "", "draft": ""}

    def _attach_session(self, task: dict) -> dict:
        if not task.get("session_id"):
            sid = self._session_from_profile(task)
            if sid:
                task = dict(task)
                task["session_id"] = sid
                self._tasks[task["task_id"]] = task
                try:
                    self._persist(task)
                except Exception:
                    pass
        return task

    def active_state(self, project) -> dict:
        task, active = self._get_active_task(project)
        draft = active.get("draft", "")
        if task is None:
            return {"ok": True, "project_id": self._project_id(project),
                    "task_id": "", "state": None, "draft": draft}
        tid = task["task_id"]
        if active.get("task_id") != tid:
            try:
                cur = self._write_active(project, task_id=tid)
                draft = cur.get("draft", draft)
            except Exception:
                pass
        task = self._reconcile_if_stale(task)
        task = self._attach_session(task)
        try:
            self._scan_results(task, async_mode=True)
        except Exception:
            pass
        return {"ok": True, "project_id": self._project_id(project),
                "task_id": tid, "state": self._state_view(task), "draft": draft}

    def activate_task(self, project, task_id: str) -> dict:
        task = self._find_task(project, task_id)
        if task is None:
            return {"ok": False, "error": f"未知任务：{task_id}"}
        task = self._reconcile_if_stale(task)
        task = self._attach_session(task)
        self._write_active(project, task_id=task["task_id"], draft="")
        try:
            self._scan_results(task, async_mode=True)
        except Exception:
            pass
        return {"ok": True, "project_id": self._project_id(project),
                "task_id": task["task_id"], "state": self._state_view(task),
                "draft": ""}

    def new_conversation(self, project) -> dict:
        task, active = self._get_active_task(project)
        if task is not None and task.get("status") in ("RUNNING", "PAUSING"):
            self.stop_task(project, task["task_id"])
        self._write_active(project, task_id="", draft="")
        return {"ok": True, "project_id": self._project_id(project),
                "task_id": "", "state": None, "draft": ""}

    def set_draft(self, project, text: str) -> dict:
        self._write_active(project, draft=str(text or "")[:20000])
        return {"ok": True}

    def state(self, project, task_id: str) -> dict:
        task = self._find_task(project, task_id)
        if task is None:
            return {"ok": False, "error": f"未知任务：{task_id}"}
        task = self._reconcile_if_stale(task)
        task = self._attach_session(task)
        try:
            self._scan_results(task, async_mode=True)
        except Exception:
            pass
        return {"ok": True, "state": self._state_view(task)}

    def execution(self, project, task_id: str) -> dict:
        """Return the real persisted execution record for a Harness task.

        Parsed incrementally from the native app-server protocol logs, so the
        panel updates live while a task runs and restores the full history
        after a project switch or app restart without any synthetic entries.
        """
        tid = str(task_id or "")
        if not re.fullmatch(r"[\w.-]+", tid) or tid in (".", ".."):
            return {"ok": False, "error": "无效的任务编号"}
        tdir = self._task_dir(project, tid).resolve()
        if tdir.parent != self._tasks_root(project).resolve():
            return {"ok": False, "error": "任务不在当前项目中"}
        task = self._tasks.get(tid)
        if not task or Path(task.get("task_dir") or "").resolve() != tdir:
            task = self._load_task_from_dir(tdir)
        if (not task or task.get("task_id") != tid
                or not self._task_belongs_to_project(task, project)):
            return {"ok": False, "error": f"未知任务：{tid}"}
        # Reading a timeline must never rewrite a task or restore a CLI session.
        # Cache by project path as copied projects can share task IDs.
        key = str(tdir)
        tl = self._exec_timelines.pop(key, None)
        if tl is None:
            tl = ExecutionTimeline(tdir)
        else:
            tl.poll()
        self._exec_timelines[key] = tl
        if len(self._exec_timelines) > 3:
            self._exec_timelines.pop(next(iter(self._exec_timelines)))
        out = build_timeline(task, tl)
        out["ok"] = True
        out["log_available"] = bool(tl.has_protocol)
        return out

    def latest_state(self, project) -> dict:
        root = self._tasks_root(project)
        if not root.exists():
            return {"ok": False, "error": "当前项目还没有 Z Code Harness 任务"}
        items = []
        for d in root.iterdir():
            if d.is_dir():
                t = self._load_task_from_dir(d)
                if t:
                    items.append(t)
        if not items:
            return {"ok": False, "error": "当前项目还没有 Z Code Harness 任务"}
        items.sort(key=lambda t: str(t.get("updated_at") or ""), reverse=True)
        task = self._reconcile_if_stale(items[0])
        if not task.get("session_id"):
            sid = self._session_from_profile(task)
            if sid:
                task = dict(task)
                task["session_id"] = sid
                self._tasks[task["task_id"]] = task
        try:
            self._scan_results(task, force=True, async_mode=False)
            self._persist(task)
        except Exception:
            pass
        return {"ok": True, "task_id": task["task_id"],
                "state": self._state_view(task)}

    def send_instruction(self, project, task_id: str, text: str = "",
                         *, continue_empty: bool = False) -> dict:
        task = self._find_task(project, task_id)
        if task is None:
            return {"ok": False, "error": f"未知任务：{task_id}"}
        task = self._reconcile_if_stale(task)
        msg = str(text or "").strip()
        if not msg and continue_empty:
            msg = ("请检查当前工作区已有脚本、候选 ZMX 与真实分析结果，继续完成当前光学设计任务；"
                   "使用真实 ZOS-API/OpticStudio 进行修改与验证，并更新 output/ 下的最终 ZMX、"
                   "output/harness_result.json 和 output/report.md。")
        if not msg:
            return {"ok": False, "error": "请输入补充指令"}
        status = task.get("status")
        if status == "PAUSING":
            return {"ok": False, "error": "任务正在暂停，请等待暂停完成后继续"}
        if status == "RUNNING":
            task.setdefault("pending_instructions", []).append(msg)
            self._persist(task)
            self._append_activity(task, "system", "已排队补充指令（当前轮结束后自动执行）")
            return {"ok": True, "queued": True, "state": self._state_view(task)}
        if status == "PAUSED":
            resume_text = str(text or "").strip() or (
                msg if continue_empty else msg)
            prompt = build_resume_prompt(
                instruction=resume_text, workspace=task["workspace"],
                seed_info=task.get("seed_info"),
                session_id=task.get("session_id") or "")
            self._start_turn(task, prompt, "resume",
                             resume_session_id=task.get("session_id", ""),
                             use_continue=not bool(task.get("session_id")),
                             user_text=str(text or "").strip() or "继续")
            return {"ok": True, "task_id": task["task_id"], "queued": False,
                    "state": self._state_view(task)}
        prompt = build_followup_prompt(
            instruction=msg, workspace=task["workspace"],
            seed_info=task.get("seed_info"))
        self._start_turn(task, prompt, "followup",
                         resume_session_id=task.get("session_id", ""),
                         use_continue=not bool(task.get("session_id")),
                         user_text=msg)
        return {"ok": True, "task_id": task["task_id"], "queued": False,
                "state": self._state_view(task)}

    def continue_task(self, project, task_id: str, text: str = "") -> dict:
        task = self._find_task(project, task_id)
        if task is not None and task.get("status") == "PAUSED":
            return self.send_instruction(project, task_id, text, continue_empty=True)
        return self.send_instruction(project, task_id, text, continue_empty=True)

    def pause_task(self, project, task_id: str) -> dict:
        task = self._find_task(project, task_id)
        if task is None:
            return {"ok": False, "error": f"未知任务：{task_id}"}
        task = self._reconcile_if_stale(task)
        status = task.get("status")
        if status == "PAUSED":
            return {"ok": True, "already": True, "state": self._state_view(task)}
        if status == "PAUSING":
            return {"ok": True, "already": True, "state": self._state_view(task)}
        if status != "RUNNING":
            return {"ok": False, "error": f"当前任务状态 {status} 不可暂停"}
        if self._is_protocol_task(task):
            task["pause_requested"] = True
            task["status"] = "PAUSING"
            task["stage"] = "PAUSING"
            task["pause_reason"] = "正在中断当前模型请求/工具操作…"
            task["error"] = {}
            task["blocker"] = {}
            self._set_pause_flag(task, True)
            engine = self._proto.get(task_id)
            if engine is not None and engine.get("server") is not None:
                engine["pause_requested_at"] = time.monotonic()
                sid = str(engine.get("session_id") or "")
                active = bool(engine.get("prompt_submitted") or engine.get("turn_active"))
                if sid and active:
                    self._persist(task)
                    self.stateChanged.emit(task_id)
                    if engine.get("send_accepted") or engine.get("turn_active"):
                        self._proto_send_stop(task_id)
                    else:
                        engine["pause_stop_pending"] = True
                    QTimer.singleShot(3000, lambda tid=task_id:
                                      self._proto_pause_watchdog(tid, force=True))
                    return {"ok": True, "state": self._state_view(task)}
                # No prompt/tool is active yet (e.g. session still starting):
                # terminate only this task's server and settle immediately.
                self._persist(task)
                self.stateChanged.emit(task_id)
                self._proto_force_pause(task_id, "已在安全点暂停")
                return {"ok": True, "state": self._state_view(task)}
            self._persist(task)
            self.stateChanged.emit(task_id)
            self._close_proto_engine(task_id, cleanup=False)
            self._proto_force_pause(task_id, "已在安全点暂停")
            return {"ok": True, "state": self._state_view(task)}
        task["pause_requested"] = True
        task["status"] = "PAUSING"
        task["stage"] = "PAUSING"
        task["pause_reason"] = "正在暂停：检查当前操作安全中断点"
        task["error"] = {}
        task["blocker"] = {}
        self._persist(task)
        self.stateChanged.emit(task_id)
        QTimer.singleShot(0, lambda tid=task_id: self._check_pause(tid))
        return {"ok": True, "state": self._state_view(task)}

    def status_summary(self, project=None) -> dict | None:
        def _mapped(st: str) -> str:
            return {
                "RUNNING": "running", "PAUSING": "pausing",
                "PAUSED": "paused", "SUCCEEDED": "done",
                "STOPPED": "stopped", "FAILED": "failed",
                "INTERRUPTED": "interrupted",
            }.get(st, "")

        task = None
        background = False
        if project is not None:
            try:
                active_task, _ = self._get_active_task(project)
            except Exception:
                active_task = None
            if active_task is not None:
                task = active_task
            else:
                pkey = self._project_id(project)
                for cand in self._tasks.values():
                    if (str(cand.get("project_id") or "") != pkey
                            and cand.get("status") in ("RUNNING", "PAUSING", "PAUSED")):
                        task = cand
                        background = True
                        break
        if task is None:
            return None
        st = str(task.get("status") or "")
        mapped = _mapped(st)
        if not mapped:
            return None
        blocker = task.get("blocker") or {}
        labels = {
            "running": "后台运行中" if background else "运行中",
            "pausing": "后台正在暂停…" if background else "正在暂停…",
            "paused": "后台已暂停" if background else "已暂停",
            "done": "已完成", "stopped": "已停止", "failed": "失败",
            "interrupted": "已中断",
        }
        tooltip = f"Z Code Harness · {task.get('title') or task.get('task_id')}\n"
        tooltip += f"状态：{st}\n任务：{task.get('task_id')}"
        status = mapped
        message = labels.get(mapped, mapped)
        if st == "RUNNING" and blocker:
            status = "blocked"
            message = "等待外部处理"
            tooltip += f"\n阻塞原因：{blocker.get('message') or ''}"
        elif st == "PAUSING" and task.get("pause_reason"):
            tooltip += f"\n{task.get('pause_reason')}"
        elif blocker:
            tooltip += f"\n阻塞原因：{blocker.get('message') or ''}"
        return {
            "id": task.get("task_id"), "name": task.get("title") or "",
            "status": status, "message": message, "progress": None,
            "tooltip": tooltip, "source": "harness",
            "background": background,
            "project_id": task.get("project_id") or "",
            "blocker": blocker.get("message") or "",
            "pause_reason": task.get("pause_reason") or "",
        }

    def _stop_protocol_task(self, task: dict) -> None:
        task_id = task["task_id"]
        status = task.get("status")
        if status not in ACTIVE and status != "PAUSED":
            return
        self._stopping.add(task_id)
        self._pausing.discard(task_id)
        self._set_pause_flag(task, False)
        engine = self._proto.get(task_id)
        turn_no = int((engine or {}).get("turn_no") or
                      (task.get("turns") or [{}])[-1].get("turn") or 0)
        self._close_proto_engine(task_id, cleanup=True)
        self._purge_protocol_cleanup(task_id, engine)
        task["status"] = "STOPPED"
        task["stage"] = "STOPPED"
        task["pause_requested"] = False
        task["pause_reason"] = ""
        task["blocker"] = {}
        task["error"] = {"stage": "STOPPED", "message": "用户停止", "at": _now()}
        for t in task.get("turns") or []:
            if t.get("status") in ("RUNNING", "PAUSED"):
                t["status"] = "STOPPED"
                t["error"] = "用户停止"
                t["finished"] = True
                t["finished_at"] = t.get("finished_at") or _now()
        self._stopping.discard(task_id)
        self._persist(task)
        self.stateChanged.emit(task_id)
        try:
            self._scan_results(task, force=True, async_mode=False)
        except Exception:
            pass
        self._persist(task)
        self.stateChanged.emit(task_id)

    def stop_task(self, project, task_id: str) -> dict:
        task = self._find_task(project, task_id)
        if task is None:
            return {"ok": False, "error": f"未知任务：{task_id}"}
        if self._is_protocol_task(task):
            self._stop_protocol_task(task)
            return {"ok": True, "state": self._state_view(task)}
        status = task.get("status")
        if status == "PAUSED":
            task["status"] = "STOPPED"
            task["stage"] = "STOPPED"
            task["pause_requested"] = False
            task["pause_reason"] = ""
            task["blocker"] = {}
            task["error"] = {"stage": "STOPPED", "message": "用户停止", "at": _now()}
            for t in task.get("turns") or []:
                if t.get("status") == "PAUSED":
                    t["status"] = "STOPPED"
                    t["error"] = "用户停止"
            try:
                self._scan_results(task, force=True, async_mode=False)
            except Exception:
                pass
            self._persist(task)
            self.stateChanged.emit(task_id)
            return {"ok": True, "state": self._state_view(task)}
        if status not in ("RUNNING", "PAUSING"):
            return {"ok": True, "state": self._state_view(task)}
        self._stopping.add(task_id)
        self._pausing.discard(task_id)
        proc = self._procs.get(task_id)
        pid = int(task.get("pid") or 0)
        if not pid and proc:
            try:
                pid = int(proc.processId() or 0)
            except Exception:
                pid = 0
        if pid:
            try:
                kill_process_tree(pid)
            except Exception:
                pass
        if proc:
            try:
                proc.kill()
                proc.waitForFinished(3000)
            except Exception:
                pass
        if task.get("status") in ("RUNNING", "PAUSING"):
            turn_no = int((task.get("turns") or [{}])[-1].get("turn") or 0)
            self._finalize_turn(task, turn_no, -15)
        if task.get("status") in ("RUNNING", "PAUSING"):
            task["status"] = "STOPPED"
            task["stage"] = "STOPPED"
            task["error"] = {"stage": "STOPPED", "message": "用户停止", "at": _now()}
            self._persist(task)
        self.stateChanged.emit(task_id)
        return {"ok": True, "state": self._state_view(task)}

    def list_tasks(self, project) -> list[dict]:
        root = self._tasks_root(project)
        rows = []
        try:
            active_task, _ = self._get_active_task(project)
            active_id = active_task.get("task_id") if active_task else ""
        except Exception:
            active_id = ""
        if root.exists():
            for d in root.iterdir():
                if d.is_dir():
                    t = self._load_task_from_dir(d)
                    if t and self._task_belongs_to_project(t, project):
                        rows.append({
                            "task_id": t.get("task_id"),
                            "title": t.get("title"),
                            "status": t.get("status"),
                            "updated_at": t.get("updated_at"),
                            "session_id": t.get("session_id"),
                            "active": bool(active_id and t.get("task_id") == active_id),
                        })
        rows.sort(key=lambda r: str(r.get("updated_at") or ""), reverse=True)
        return rows

    def shutdown(self) -> None:
        """App close: stop child CLI processes, settle profiles, preserve tasks."""
        self._shutdown = True
        try:
            self._timer.stop()
        except Exception:
            pass
        # Native app-server sessions: close every server and delete temporary
        # provider configs.  Paused tasks stay PAUSED (session/live progress is
        # persisted and can resume after restart via session/resume).
        for task_id in list(self._proto.keys()):
            task = self._tasks.get(task_id)
            engine = self._proto.get(task_id)
            turn_no = int((engine or {}).get("turn_no") or
                          ((task or {}).get("turns") or [{}])[-1].get("turn") or 0)
            self._close_proto_engine(task_id, cleanup=True)
            if task is None:
                continue
            self._set_pause_flag(task, False)
            if task.get("status") in ("RUNNING", "PAUSING"):
                self._stopping.add(task_id)
                task["status"] = "STOPPED"
                task["stage"] = "STOPPED"
                task["pause_requested"] = False
                task["pause_reason"] = ""
                task["error"] = {"stage": "STOPPED",
                                 "message": "应用关闭，任务停止", "at": _now()}
                for t in task.get("turns") or []:
                    if t.get("status") in ("RUNNING", "PAUSED"):
                        t["status"] = "STOPPED"
                        t["finished"] = True
                        t["finished_at"] = t.get("finished_at") or _now()
                self._stopping.discard(task_id)
            try:
                self._persist(task)
            except Exception:
                pass
        for task_id, proc in list(self._procs.items()):
            task = self._tasks.get(task_id)
            if not task or task.get("status") not in ("RUNNING", "PAUSING"):
                continue
            self._stopping.add(task_id)
            pid = int(task.get("pid") or 0)
            if pid:
                try:
                    kill_process_tree(pid)
                except Exception:
                    pass
            try:
                proc.kill()
                proc.waitForFinished(2000)
            except Exception:
                pass
            turn_no = int((task.get("turns") or [{}])[-1].get("turn") or 0)
            self._finalize_turn(task, turn_no, -15)
        for th in list(self._scan_threads):
            try:
                th.join(timeout=2.0)
            except Exception:
                pass
        self._scan_busy.clear()
        self._scan_threads.clear()
