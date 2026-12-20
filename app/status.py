"""Real runtime status: Zemax installation/process, ZOS-API, AI config, tasks."""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import psutil
from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal, Slot

from . import config
from . import optical_engines
from .settings import SettingsStore
from .workspace import Project, WorkspaceManager, format_updated

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Zemax / ZOS-API
# --------------------------------------------------------------------------- #
class ZemaxDetector:
    def __init__(self, settings: SettingsStore):
        self.settings = settings
        self._cached_path: Path | None = None
        self._cached_version = ""
        self._cache_time = 0.0

    def find_install(self, force: bool = False) -> tuple[Path | None, str]:
        now = time.time()
        if not force and self._cached_path is not None and now - self._cache_time < 30:
            return self._cached_path, self._cached_version

        candidates: list[Path] = []
        configured = self.settings.get("zemax.path", "")
        if configured:
            candidates.append(Path(configured))
        candidates.extend(config.ZEMAX_CANDIDATES)
        candidates.extend(self._registry_candidates())

        seen: set[str] = set()
        for cand in candidates:
            if not cand:
                continue
            key = str(cand).lower()
            if key in seen:
                continue
            seen.add(key)
            exe = self._find_exe(cand)
            if exe:
                self._cached_path = exe.parent
                self._cached_version = self._file_version(exe) or self._version_from_path(exe.parent)
                self._cache_time = now
                return self._cached_path, self._cached_version
        self._cached_path = None
        self._cached_version = ""
        self._cache_time = now
        return None, ""

    def _find_exe(self, root: Path) -> Path | None:
        if root.is_file() and root.name.lower() == "opticstudio.exe":
            return root
        if not root.exists() or not root.is_dir():
            return None
        direct = root / "OpticStudio.exe"
        if direct.exists():
            return direct
        # Search one or two levels, never the whole disk.
        try:
            for child in root.iterdir():
                if child.is_dir():
                    exe = child / "OpticStudio.exe"
                    if exe.exists():
                        return exe
                    for sub in child.iterdir():
                        if sub.is_dir():
                            exe = sub / "OpticStudio.exe"
                            if exe.exists():
                                return exe
        except (OSError, PermissionError):
            pass
        return None

    def _registry_candidates(self) -> list[Path]:
        out: list[Path] = []
        try:
            import winreg
            roots = [
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            ]
            for hive, base in roots:
                try:
                    key = winreg.OpenKey(hive, base)
                except OSError:
                    continue
                with key:
                    for i in range(winreg.QueryInfoKey(key)[0]):
                        try:
                            sub_name = winreg.EnumKey(key, i)
                            sub = winreg.OpenKey(key, sub_name)
                            with sub:
                                try:
                                    display = winreg.QueryValueEx(sub, "DisplayName")[0]
                                except OSError:
                                    continue
                                if not isinstance(display, str):
                                    continue
                                if "zemax" not in display.lower() and "opticstudio" not in display.lower():
                                    continue
                                try:
                                    loc = winreg.QueryValueEx(sub, "InstallLocation")[0]
                                except OSError:
                                    loc = ""
                                if loc:
                                    out.append(Path(loc))
                        except OSError:
                            continue
        except Exception:
            pass
        # Zemax root values sometimes exist but are not install locations.
        try:
            import winreg
            for hive, path in [(winreg.HKEY_CURRENT_USER, r"Software\Zemax"), (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Zemax")]:
                try:
                    k = winreg.OpenKey(hive, path)
                    with k:
                        for i in range(winreg.QueryInfoKey(k)[1]):
                            name, val, _ = winreg.EnumValue(k, i)
                            if isinstance(val, str) and val.lower().endswith(".exe"):
                                out.append(Path(val).parent)
                except OSError:
                    pass
        except Exception:
            pass
        return out

    def _file_version(self, exe: Path) -> str:
        try:
            import win32api
            info = win32api.GetFileVersionInfo(str(exe), "\\")
            ms, ls = info.get("FileVersionMS"), info.get("FileVersionLS")
            if ms is not None and ls is not None:
                return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
        except Exception:
            pass
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 f"(Get-Item '{exe}').VersionInfo.FileVersion"],
                capture_output=True, text=True, timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return out.stdout.strip()
        except Exception:
            return ""

    def _version_from_path(self, path: Path) -> str:
        m = re.search(r"(20\d\d)\s*R(\d)", str(path), re.I)
        return f"{m.group(1)} R{m.group(2)}" if m else ""

    def processes(self) -> list[dict[str, Any]]:
        out = []
        for p in psutil.process_iter(["pid", "name", "exe"]):
            try:
                name = (p.info.get("name") or "").lower()
                if "opticstudio" in name or name == "zemax.exe":
                    out.append({"pid": p.info.get("pid"), "name": p.info.get("name"), "exe": p.info.get("exe")})
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return out

    def zosapi(self, install: Path | None) -> dict[str, Any]:
        pythonnet = importlib.util.find_spec("clr") is not None
        dlls = bool(install and (install / "ZOSAPI_NetHelper.dll").exists() and (install / "ZOSAPI.dll").exists())
        return {"pythonnet": pythonnet, "dlls": dlls, "available": bool(pythonnet and dlls)}

    def snapshot(self, force: bool = False) -> dict[str, Any]:
        install, version = self.find_install(force=force)
        procs = self.processes()
        api = self.zosapi(install)
        running = bool(procs)
        if not install:
            state, label = "not_installed", "未检测到"
        elif not running:
            state, label = "not_running", "未运行"
        elif api["available"]:
            state, label = "ready", "可连接"
        else:
            state, label = "api_unavailable", "API 不可用"
        return {
            "installed": bool(install),
            "path": str(install) if install else "",
            "version": version,
            "running": running,
            "processes": procs,
            "zosapi": api,
            "state": state,
            "label": label,
            "checked_at": datetime.now().strftime("%H:%M:%S"),
        }


# --------------------------------------------------------------------------- #
# AI provider status / test
# --------------------------------------------------------------------------- #
def ai_status(settings: SettingsStore) -> dict[str, Any]:
    provider = settings.get("ai.provider", "none")
    key_saved = bool(settings.get("ai.key_saved", False))
    last_status = settings.get("ai.last_status", "unconfigured")
    if provider in ("none", "", None):
        label, state = "未配置", "unconfigured"
    elif not key_saved and provider != "ollama":
        label, state = "缺少 API Key", "missing_key"
    elif last_status == "ok":
        label, state = "已配置 · 上次测试通过", "ok"
    elif last_status == "failed":
        label, state = "已配置 · 上次测试失败", "failed"
    else:
        label, state = "已配置 · 未测试", "configured"
    return {
        "provider": provider,
        "model": settings.get("ai.model", ""),
        "endpoint": settings.get("ai.endpoint", ""),
        "key_saved": key_saved,
        "state": state,
        "label": label,
        "last_test": settings.get("ai.last_test"),
    }


def probe_ai_connection(settings: SettingsStore, timeout: int = 8) -> dict[str, Any]:
    provider = settings.get("ai.provider", "none")
    key = settings.get_api_key() or ""
    endpoint = (settings.get("ai.endpoint") or "").strip()
    if provider in ("none", "", None):
        return {"ok": False, "message": "尚未选择 AI Provider"}
    if not endpoint:
        return {"ok": False, "message": "尚未填写 API Endpoint"}
    if provider != "ollama" and not key:
        return {"ok": False, "message": "尚未保存 API Key"}
    try:
        parsed = urllib.parse.urlparse(endpoint)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return {"ok": False, "message": "Endpoint 不是有效的 http(s) 地址"}
    except Exception:
        return {"ok": False, "message": "Endpoint 格式错误"}

    url = endpoint.rstrip("/")
    headers = {"User-Agent": f"{config.APP_ID}/{config.APP_VERSION}"}
    if provider == "openai":
        url += "/models"
        headers["Authorization"] = f"Bearer {key}"
    elif provider == "anthropic":
        url += "/v1/models"
        headers["x-api-key"] = key
        headers["anthropic-version"] = "2023-06-01"
    elif provider == "ollama":
        url += "/api/tags"
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            code = resp.getcode()
            ok = 200 <= code < 400
            return {"ok": ok, "message": f"HTTP {code} · 端点可达" if ok else f"HTTP {code}"}
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            return {"ok": False, "message": f"HTTP {exc.code} · 凭据被拒绝"}
        return {"ok": False, "message": f"HTTP {exc.code} · 端点可达但未通过验证"}
    except Exception as exc:
        return {"ok": False, "message": f"连接失败：{type(exc).__name__}"}


# --------------------------------------------------------------------------- #
# Background tasks
# --------------------------------------------------------------------------- #
class TaskSignals(QObject):
    progress = Signal(str, int, str)  # task_id, percent, message
    finished = Signal(str, bool, str)  # task_id, ok, message


class TaskWorker(QRunnable):
    def __init__(self, task_id: str, fn: Callable[[Callable[[int, str], None]], str]):
        super().__init__()
        self.task_id = task_id
        self.fn = fn
        self.signals = TaskSignals()

    def run(self):
        def progress(pct: int, msg: str):
            self.signals.progress.emit(self.task_id, max(0, min(100, int(pct))), msg)
        try:
            msg = self.fn(progress) or "完成"
            self.signals.finished.emit(self.task_id, True, msg)
        except Exception as exc:
            log.exception("Task failed: %s", exc)
            self.signals.finished.emit(self.task_id, False, f"{type(exc).__name__}: {exc}")


class TaskManager(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.pool = QThreadPool.globalInstance()
        self.tasks: dict[str, dict[str, Any]] = {}
        self._seq = 0

    def begin(self, name: str) -> str:
        """Start a manually-driven task (e.g. QProcess ingest)."""
        self._seq += 1
        task_id = f"task-{self._seq}"
        self.tasks[task_id] = {
            "id": task_id, "name": name, "status": "running", "progress": 0,
            "message": "已启动", "started_at": time.time(),
        }
        self.changed.emit()
        return task_id

    def update(self, task_id: str, progress: int | None = None, message: str | None = None):
        t = self.tasks.get(task_id)
        if not t:
            return
        if progress is not None:
            t["progress"] = max(0, min(100, int(progress)))
        if message is not None:
            t["message"] = message
        self.changed.emit()

    def finish(self, task_id: str, ok: bool, message: str):
        t = self.tasks.get(task_id)
        if not t:
            return
        t["status"] = "done" if ok else "failed"
        if ok:
            t["progress"] = 100
        t["message"] = message
        t["ended_at"] = time.time()
        self.changed.emit()

    def submit(self, name: str, fn: Callable[[Callable[[int, str], None]], str]) -> str:
        self._seq += 1
        task_id = f"task-{self._seq}"
        self.tasks[task_id] = {
            "id": task_id,
            "name": name,
            "status": "running",
            "progress": 0,
            "message": "已启动",
            "started_at": time.time(),
        }
        worker = TaskWorker(task_id, fn)
        worker.signals.progress.connect(self._on_progress)
        worker.signals.finished.connect(self._on_finished)
        self.changed.emit()
        self.pool.start(worker)
        return task_id

    def _on_progress(self, task_id: str, pct: int, msg: str):
        t = self.tasks.get(task_id)
        if t:
            t.update(progress=pct, message=msg)
            self.changed.emit()

    def _on_finished(self, task_id: str, ok: bool, msg: str):
        t = self.tasks.get(task_id)
        if t:
            t.update(status="done" if ok else "failed", progress=100 if ok else t.get("progress", 0),
                     message=msg, ended_at=time.time())
            self.changed.emit()

    def active(self) -> dict[str, Any] | None:
        for t in self.tasks.values():
            if t["status"] == "running":
                return t
        return None

    def latest(self) -> dict[str, Any] | None:
        if not self.tasks:
            return None
        return max(self.tasks.values(), key=lambda t: t.get("started_at", 0))


# --------------------------------------------------------------------------- #
# Status service
# --------------------------------------------------------------------------- #
class StatusService(QObject):
    changed = Signal()
    enginesChanged = Signal()
    _probeReady = Signal(object)
    _ENGINE_REFRESH_SECONDS = 300.0

    def __init__(self, settings: SettingsStore, workspace: WorkspaceManager, tasks: TaskManager):
        super().__init__()
        self.settings = settings
        self.workspace = workspace
        self.tasks = tasks
        self.zemax = ZemaxDetector(settings)
        self._zemax = {"state": "checking", "label": "检测中"}
        self._engines = {}
        self._next_engine_probe = 0.0
        self._probe_running = False
        self._force_pending = False
        self._probeReady.connect(self._apply_probe)
        self._timer = QTimer(self)
        self._timer.setInterval(8000)
        self._timer.timeout.connect(self.refresh_zemax)
        self._timer.start()

    def engine_snapshot(self) -> dict:
        # Status bar, diagnostics and WebChannel all read the same completed probe.
        return dict(self._engines)

    def refresh_zemax(self, force: bool = False):
        if self._probe_running:
            self._force_pending |= force
            return
        self._probe_running = True
        check_engines = force or time.monotonic() >= self._next_engine_probe

        def probe():
            result = {}
            try:
                result["zemax"] = self.zemax.snapshot(force=force)
            except Exception:
                log.exception("Could not refresh Zemax status")
            if check_engines:
                try:
                    result["engines"] = optical_engines.engine_status(self.settings, force=force)
                except Exception:
                    log.exception("Could not refresh optical engines")
            try:
                self._probeReady.emit(result)
            except RuntimeError:
                pass  # The application closed while the external probe was running.

        try:
            threading.Thread(target=probe, name="oda-engine-status", daemon=True).start()
        except RuntimeError:
            self._probe_running = False
            log.exception("Could not start optical status worker")

    @Slot(object)
    def _apply_probe(self, result):
        self._probe_running = False
        if self._force_pending:
            # Settings changed while the previous probe was still running.
            self._force_pending = False
            self.refresh_zemax(force=True)
            return
        if "zemax" in result:
            self._zemax = result["zemax"]
        if "engines" in result:
            self._engines = result["engines"]
            self._next_engine_probe = time.monotonic() + self._ENGINE_REFRESH_SECONDS
            self.enginesChanged.emit()
        self.changed.emit()

    def refresh_all(self, force_zemax: bool = False):
        if force_zemax:
            self.refresh_zemax(force=True)
        self.changed.emit()

    def current_project(self) -> Project | None:
        return self.workspace.current_project()

    def project_meta(self) -> str:
        p = self.current_project()
        if not p:
            return "未选择项目"
        parts = []
        try:
            pj = json.loads((p.path / "project.json").read_text(encoding="utf-8"))
            versions = pj.get("versions") or []
            if versions:
                latest = versions[-1]
                if latest.get("n_surfaces"):
                    parts.append(f"{latest['n_surfaces']} surfaces")
                if latest.get("n_elements"):
                    parts.append(f"{latest['n_elements']} elements")
                if latest.get("label"):
                    parts.append(str(latest["label"]))
        except Exception:
            pass
        if not parts:
            parts.append(p.kind or "设计项目")
        return " · ".join(parts)

    def last_capture(self) -> str:
        p = self.current_project()
        if not p:
            return "—"
        try:
            pj = json.loads((p.path / "project.json").read_text(encoding="utf-8"))
            versions = pj.get("versions") or []
            if versions:
                return format_updated(versions[-1].get("created_at", ""))
            return format_updated(pj.get("updated_at", "")) or "—"
        except Exception:
            return "—"

    def workspace_name(self) -> str:
        return self.workspace.workspace.name if self.workspace.workspace else "—"

    def workspace_path(self) -> str:
        return str(self.workspace.workspace.path) if self.workspace.workspace else "—"

    def snapshot(self) -> dict[str, Any]:
        p = self.current_project()
        return {
            "app": {
                "name": config.APP_NAME,
                "version": config.APP_VERSION,
                "build": config.APP_BUILD,
                "python": sys.version.split()[0],
                "executable": sys.executable,
            },
            "workspace": {
                "name": self.workspace_name(),
                "path": self.workspace_path(),
                "valid": bool(self.workspace.workspace),
                "projects": len(self.workspace.workspace.projects) if self.workspace.workspace else 0,
            },
            "project": {
                "id": p.project_id if p else "",
                "name": p.name if p else "未选择项目",
                "path": str(p.path) if p else "",
                "status": p.status if p else "none",
                "data_bundle": p.data_bundle if p else None,
                "meta": self.project_meta(),
                "last_capture": self.last_capture(),
                "versions": len(p.versions) if p else 0,
            },
            "zemax": self._zemax,
            "engines": self.engine_snapshot(),
            "ai": ai_status(self.settings),
            "task": self.tasks.active() or self.tasks.latest(),
            "paths": {
                "app_data": str(config.APP_DATA_DIR),
                "local_app": str(config.LOCAL_APP_DIR),
                "logs": str(self.settings.get("data.log_dir", config.LOG_DIR)),
                "cache": str(self.settings.get("data.cache_dir", config.CACHE_DIR)),
                "settings": str(self.settings.path),
            },
        }

    def export_diagnostics(self, target: Path) -> Path:
        target = Path(target)
        payload = self.snapshot()
        payload["settings"] = self.settings.redacted()
        payload["workspace_project_list"] = [
            {"id": p.project_id, "name": p.name, "status": p.status, "path": str(p.path)}
            for p in (self.workspace.workspace.projects if self.workspace.workspace else [])
        ]
        log_dir = Path(self.settings.get("data.log_dir", config.LOG_DIR))
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("diagnostics.json", json.dumps(payload, ensure_ascii=False, indent=2))
            z.writestr("environment.txt",
                       f"{config.APP_NAME} {config.APP_VERSION}\n"
                       f"Python {sys.version}\nExecutable {sys.executable}\n"
                       f"Platform {sys.platform}\n")
            log_file = log_dir / "app.log"
            if log_file.exists():
                z.write(log_file, "logs/app.log")
            for extra in ("app.log.1", "app.log.2"):
                p = log_dir / extra
                if p.exists():
                    z.write(p, f"logs/{extra}")
        return target
