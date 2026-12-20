# -*- coding: utf-8 -*-
"""Asynchronous real-analysis backfill for existing project versions.

Opening a design that was captured before v2.2.0 (missing wavefront grid,
relative illumination or spot scatter points) must not require a manual
re-ingest.  This service launches the real ZOS-API backfill CLI in a QProcess,
which computes only the missing analyses and atomically updates the version's
analyses.json / metrics.json.  Cached results are never recomputed; a recorded
failure is not retried automatically forever and can be retried explicitly.
"""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

from . import config, optical_engines

# Bundled as resources in both development and PyInstaller. These predicates
# import no CLR assemblies and must stay identical to the CLI's cache rules.
config.ensure_copilot_path()
from core.analyses import missing_analyses, missing_structure

log = logging.getLogger(__name__)


def _read(path: Path) -> dict:
    if not path.exists():
        return {}
    obj = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(obj, dict):
        raise ValueError(f"{path.name} 格式错误")
    return obj


def missing_for_version(version_dir: str | Path) -> list[str]:
    vdir = Path(version_dir)
    try:
        missing = missing_analyses(_read(vdir / "analyses.json"))
        if missing_structure(_read(vdir / "layout3d.json")):
            missing.append("layout3d")
        return missing
    except (OSError, ValueError, TypeError, AttributeError):
        return ["分析缓存不可读"]


class AnalysisBackfillService(QObject):
    """Runs the ZOS-API backfill CLI asynchronously, one version at a time."""

    progress = Signal(str)
    finished = Signal(str, bool, str)   # version_id, ok, message
    started = Signal(str)
    _broker_ready = Signal(object)

    def __init__(self, env, parent=None):
        super().__init__(parent)
        self.env = env
        self.proc: QProcess | None = None
        self._version_id = ""
        self._version_dir = ""
        self._auto_attempted: dict[Path, tuple] = {}
        self._queued = None
        self._broker_ready.connect(self._launch)
        self.last_message = ""
        self.refresh_required = False
        self._buffer = ""
        self._finished_emitted = False
        self._cancelled = False

    @property
    def running(self) -> bool:
        return self.proc is not None

    @property
    def version_dir(self) -> Path | None:
        return Path(self._version_dir) if self._version_dir else None

    def _stamp(self, vdir: Path) -> tuple:
        return tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in
                     (vdir / "model.zmx", vdir / "analyses.json", vdir / "layout3d.json"))

    def maybe_start_auto(self, version_id: str, version_dir: str | Path) -> bool:
        """Called when a version payload is loaded.  No-op when complete."""
        if not version_id or not version_dir:
            return False
        key = Path(version_dir).resolve()
        if self.running:
            if key != self.version_dir:
                self._queued = (version_id, key)
            return False
        stamp = self._stamp(key)
        if self._auto_attempted.get(key) == stamp:
            return False
        self._auto_attempted[key] = stamp
        return self.start(version_id, key, force=False)

    def _reject(self, message: str) -> bool:
        self.last_message = message
        self.finished.emit(self._version_id, False, message)
        return False

    def start(self, version_id: str, version_dir: str | Path, force: bool = False) -> bool:
        if self.running:
            self.last_message = "已有分析补齐任务在运行"
            return False
        vdir = Path(version_dir).resolve()
        self._version_id = str(version_id)
        self._version_dir = str(vdir)
        self.last_message = ""
        self.refresh_required = False
        try:
            ana = _read(vdir / "analyses.json")
            if not force and (ana.get("backfill") or {}).get("status") in ("error", "partial"):
                return False
            missing = missing_for_version(vdir)
            if "分析缓存不可读" in missing:
                return self._reject("分析缓存不可读，已保留原始数据，请重新采集。")
            if not missing:
                if not force:
                    return False
                self.last_message = "所有真实分析数据已在缓存中"
                self.refresh_required = True
                self.finished.emit(str(version_id), True, "所有真实分析数据已在缓存中")
                return False
            if any((d.get("engine") or {}).get("id") == "optiland"
                   for d in (ana, _read(vdir / "metrics.json"))):
                return self._reject("Optiland 版本不能混入 Zemax 数据。请用 Zemax 单独采集新版本。")
        except (OSError, ValueError, TypeError, AttributeError):
            return self._reject("分析缓存不可读，已保留原始数据，请重新采集。")
        if not (vdir / "model.zmx").is_file():
            return self._reject("当前版本缺少 model.zmx，无法补齐分析")
        # Engine capability gate: do not launch OpticStudio when unavailable or
        # disabled.  The UI shows this reason and offers an explicit retry.
        try:
            zemax = optical_engines.zemax_engine(getattr(self.env, "settings", None))
            if not zemax["available"]:
                reason = zemax.get("reason") or "Zemax 不可用"
                msg = (f"当前引擎无法采集缺失分析：{reason}。"
                       f"波前网格/相对照度需要 Ansys Zemax OpticStudio ZOS-API；"
                       f"开源 Optiland 后端暂不支持这些分析项。")
                return self._reject(msg)
        except Exception:
            return self._reject("无法确认 Zemax 引擎状态，请检查配置后重试。")
        avail = self.env.availability() if self.env is not None else {}
        if not avail.get("ready"):
            msg = "当前环境无法运行 ZOS-API 补齐：" + (avail.get("reason") or "未配置")
            return self._reject(msg)
        root = Path(avail["copilot_root"])
        py = Path(avail["python_exe"])
        self._buffer = ""
        self._finished_emitted = False
        self._cancelled = False
        proc = QProcess(self)
        proc.setWorkingDirectory(str(root))
        proc.setProgram(str(py))
        proc.setArguments(["-X", "utf8", "-m", "core.cli", "backfill",
                           "--version-dir", str(vdir)])
        proc.readyReadStandardOutput.connect(self._on_stdout)
        proc.readyReadStandardError.connect(self._on_stderr)
        proc.finished.connect(self._on_finished)
        proc.errorOccurred.connect(self._on_error)
        self.proc = proc
        log.info("analysis backfill start: %s %s", version_id, vdir)
        # Broker startup may poll health for 15s. Keep the GUI responsive.
        def _prepare():
            try:
                from .zos_broker import broker_env
                broker = broker_env(py, root)
            except Exception:
                log.exception("ZOS broker startup failed, falling back to standalone")
                broker = {}
            try:
                self._broker_ready.emit((proc, broker))
            except RuntimeError:
                pass  # parent window already closed

        threading.Thread(target=_prepare, name="oda-backfill-broker", daemon=True).start()
        self.started.emit(self._version_id)
        self.progress.emit("正在异步补齐缺失的真实分析数据…")
        return True

    def _launch(self, prepared):
        proc, broker = prepared
        if self._cancelled or self.proc is not proc:
            return
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONIOENCODING", "utf-8")
        env.insert("PYTHONUTF8", "1")
        for k, v in broker.items():
            env.insert(k, v)
        proc.setProcessEnvironment(env)
        proc.start()

    def cancel(self) -> None:
        self._queued = None
        if not self.running:
            return
        self._cancelled = True
        if self.proc.state() == QProcess.ProcessState.NotRunning:
            self.proc.deleteLater()
            self.proc = None
            return
        try:
            from .process_tree import kill_process_tree
            kill_process_tree(int(self.proc.processId() or 0))
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass

    def _on_stdout(self):
        if not self.proc:
            return
        data = bytes(self.proc.readAllStandardOutput()).decode("utf-8", errors="replace")
        self._buffer += data
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            if line.strip():
                self.progress.emit(line.strip()[:300])

    def _on_stderr(self):
        if not self.proc:
            return
        data = bytes(self.proc.readAllStandardError()).decode("utf-8", errors="replace")
        for line in data.splitlines():
            if line.strip():
                self.progress.emit("[stderr] " + line.strip()[:300])

    def _on_error(self, err):
        if err == QProcess.ProcessError.FailedToStart:
            self._on_finished(-1, None)

    def _on_finished(self, code, _status):
        if self._finished_emitted:
            return
        self._finished_emitted = True
        if self.proc is not None:
            self.proc.deleteLater()
            self.proc = None
        if self._queued:
            queued, self._queued = self._queued, None
            QTimer.singleShot(0, lambda: self.maybe_start_auto(*queued))
        if self._cancelled:
            self.finished.emit(self._version_id, False, "已取消分析补齐")
            return
        self.refresh_required = True
        if int(code or 0) != 0:
            try:
                reason = (_read(self.version_dir / "analyses.json").get("backfill") or {}).get("reason")
            except (OSError, ValueError):
                reason = None
            self.finished.emit(self._version_id, False,
                               f"分析补齐失败：{reason or ('退出码 ' + str(code))}，可在分析页重试")
            return
        remaining = missing_for_version(self._version_dir)
        if remaining:
            msg = "补齐完成，但仍缺失：" + ", ".join(remaining)
            self.finished.emit(self._version_id, False, msg)
        else:
            self.finished.emit(self._version_id, True,
                               "真实分析数据已补齐：波前网格 / 相对照度 / 点列 / MTF / 场曲 / 畸变")
