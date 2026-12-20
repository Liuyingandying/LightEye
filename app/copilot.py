"""Real Copilot backend bridge: environment detection + Zemax ingest runner.

The desktop app never fakes analysis results.  When the user asks for a real
Zemax capture we run the existing Optical Design Copilot CLI in a background
QProcess, stream its real log lines into the task/status UI, and only then
copy the produced version directory into the workspace.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal

from . import config
from .settings import SettingsStore

log = logging.getLogger(__name__)

PYTHON_CANDIDATES = [
    *([Path(sys.executable)] if not config.IS_FROZEN else []),
    *([Path(os.environ["LIGHTEYE_PYTHON"])] if os.environ.get("LIGHTEYE_PYTHON") else []),
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Python/Python313/python.exe",
    Path(r"C:\Program Files\Python313\python.exe"),
]


class CopilotEnvironment:
    """Detects the pieces needed for a real ingest (no guessing, no faking)."""

    def __init__(self, settings: SettingsStore, zemax_install: Path | None = None):
        self.settings = settings
        self.zemax_install = zemax_install

    def copilot_root(self) -> Path | None:
        configured = self.settings.get("copilot.root", "")
        if configured and Path(configured).exists():
            return Path(configured)
        if config.RESOURCE_DIR.joinpath("copilot", "core").exists():
            return config.RESOURCE_DIR / "copilot"
        for cand in config.COPILOT_CANDIDATES:
            if cand.exists():
                return cand
        return None

    @staticmethod
    def _is_python_exe(path: Path | None) -> bool:
        """Guard against polluted settings (a frozen GUI exe is not Python)."""
        if not path or not path.exists() or not path.is_file():
            return False
        name = path.name.lower()
        return name.startswith(("python", "pythonw")) and name.endswith((".exe", ""))

    def python_exe(self) -> Path | None:
        configured = self.settings.get("zemax.python", "")
        cand = Path(configured) if configured else None
        if self._is_python_exe(cand):
            return cand
        for cand in PYTHON_CANDIDATES:
            if self._is_python_exe(cand):
                return cand
        exe = shutil.which("python")
        return Path(exe) if exe and self._is_python_exe(Path(exe)) else None

    def zosapi_ready(self) -> bool:
        """pythonnet + ZOS-API DLLs must both exist for a real ingest."""
        try:
            import importlib.util
            if importlib.util.find_spec("clr") is None:
                return False
        except Exception:
            return False
        install = self.zemax_install
        if not install:
            return False
        return (install / "ZOSAPI_NetHelper.dll").exists() and (install / "ZOSAPI.dll").exists()

    def availability(self) -> dict:
        # Resolve the Zemax install lazily: at construction time the detector
        # may not have run yet, and a stale None would wrongly disable ingest.
        if self.zemax_install is None:
            try:
                from .status import ZemaxDetector
                self.zemax_install, _ = ZemaxDetector(self.settings).find_install(force=True)
            except Exception:
                log.exception("Failed to resolve Zemax install for Copilot env")
        root = self.copilot_root()
        py = self.python_exe()
        cli_ok = bool(root and (root / "core" / "cli.py").exists())
        return {
            "copilot_root": str(root) if root else "",
            "copilot_cli": cli_ok,
            "python_exe": str(py) if py else "",
            "python_found": bool(py),
            "zemax_installed": bool(self.zemax_install),
            "zosapi_ready": self.zosapi_ready(),
            "ready": bool(cli_ok and py and self.zemax_install and self.zosapi_ready()),
            "reason": self._reason(cli_ok, py),
        }

    def _reason(self, cli_ok: bool, py) -> str:
        if not self.zemax_install:
            return "未检测到 OpticStudio 安装"
        if not cli_ok:
            return "未找到 Copilot 采集后端（core/cli.py）"
        if not py:
            return "未配置 ZOS-API Python 运行时"
        if not self.zosapi_ready():
            return "pythonnet 或 ZOS-API DLL 不可用"
        return ""


class CopilotIngestRunner(QObject):
    """Runs `core.cli ingest` against the real OpticStudio via QProcess."""

    progress = Signal(str)          # real log line
    finished = Signal(bool, str)    # ok, message

    def __init__(self, settings: SettingsStore, env: CopilotEnvironment, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.env = env
        self.proc: QProcess | None = None
        self._buffer = ""
        self._projects_dir: Path | None = None
        self._pid: str | None = None
        self._cancelled = False
        self._finished_emitted = False

    @property
    def running(self) -> bool:
        return bool(self.proc and self.proc.state() != QProcess.ProcessState.NotRunning)

    @property
    def projects_dir(self) -> Path | None:
        return self._projects_dir

    def start(self, zmx_path: str, project_id: str, version_label: str) -> bool:
        if self.running:
            self.finished.emit(False, "已有采集任务在运行")
            return False
        avail = self.env.availability()
        if not avail["ready"]:
            self.finished.emit(False, avail["reason"] or "采集环境不可用")
            return False
        root = Path(avail["copilot_root"])
        py = Path(avail["python_exe"])
        self._projects_dir = Path(self.settings.get("workspace.ingest_dir",
                                                    str(config.LOCAL_APP_DIR / "ingest")))
        self._projects_dir.mkdir(parents=True, exist_ok=True)
        self._pid = project_id

        self.proc = QProcess(self)
        self.proc.setWorkingDirectory(str(root))
        self.proc.setProgram(str(py))
        self.proc.setArguments([
            "-X", "utf8", "-m", "core.cli", "ingest", str(zmx_path),
            "--project", project_id,
            "--label", version_label,
            "--no-report",
            "--projects-dir", str(self._projects_dir),
        ])
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONIOENCODING", "utf-8")
        env.insert("PYTHONUTF8", "1")
        # Reuse the one ODA-owned standalone OpticStudio session via broker.
        try:
            from .zos_broker import broker_env
            for k, v in broker_env(py, root).items():
                env.insert(k, v)
        except Exception:
            log.exception("Zemax broker start failed; falling back to direct ingest")
        self.proc.setProcessEnvironment(env)
        self.proc.readyReadStandardOutput.connect(self._on_stdout)
        self.proc.readyReadStandardError.connect(self._on_stderr)
        self.proc.finished.connect(self._on_finished)
        self.proc.errorOccurred.connect(self._on_error)
        log.info("ingest start: %s %s", py, project_id)
        self.proc.start()
        if not self.proc.waitForStarted(8000):
            msg = f"采集进程启动失败：{self.proc.errorString()}"
            log.error(msg)
            self.finished.emit(False, msg)
            return False
        self.progress.emit("已连接 OpticStudio 采集进程")
        return True

    # ------------------------------------------------------------------ #
    def _on_stdout(self):
        data = bytes(self.proc.readAllStandardOutput()).decode("utf-8", errors="replace")
        self._buffer += data
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            line = line.strip()
            if line:
                self.progress.emit(line)

    def _on_stderr(self):
        data = bytes(self.proc.readAllStandardError()).decode("utf-8", errors="replace")
        for line in data.splitlines():
            if line.strip():
                self.progress.emit("[stderr] " + line.strip())

    def _on_error(self, err):
        if not self._finished_emitted:
            self._finished_emitted = True
            self.finished.emit(False, f"采集进程错误：{err}")

    def _on_finished(self, code, status):
        if self._cancelled:
            if not self._finished_emitted:
                self._finished_emitted = True
                self.finished.emit(False, "已取消")
            return
        if code != 0:
            msg = f"采集失败，退出码 {code}（详见日志）"
            log.error(msg)
            self._finished_emitted = True
            self.finished.emit(False, msg)
            return
        pid, vid = self._latest_version()
        if not pid or not vid:
            self.finished.emit(False, "采集完成，但未找到输出版本目录")
            return
        self._finished_emitted = True
        self.finished.emit(True, f"{pid}/{vid}")

    def cancel(self) -> bool:
        """取消采集：进程树终止（psutil + taskkill /T 回退），幂等。"""
        if not self.running:
            return False
        self._cancelled = True
        pid = self.proc.processId() if self.proc else 0
        try:
            from .process_tree import kill_process_tree
            if pid:
                kill_process_tree(int(pid))
        except Exception:
            log.exception("kill_process_tree failed during ingest cancel")
        try:
            self.proc.kill()
            self.proc.waitForFinished(3000)
        except Exception:
            log.exception("QProcess kill failed during ingest cancel")
        if not self._finished_emitted:
            self._finished_emitted = True
            self.finished.emit(False, "已取消（采集进程树已终止）")
        return True

    def latest_version(self) -> tuple[str | None, str | None]:
        return self._latest_version()

    def _latest_version(self) -> tuple[str | None, str | None]:
        if not self._projects_dir or not self._pid:
            return None, None
        pj = self._projects_dir / self._pid / "project.json"
        try:
            data = json.loads(pj.read_text(encoding="utf-8"))
            versions = data.get("versions") or []
            if versions:
                return self._pid, versions[-1]["version_id"]
        except Exception:
            log.exception("Failed to read ingest output index")
        return None, None


def copy_ingest_output(projects_dir: Path, project_id: str, version_id: str,
                       target_dir: Path) -> Path:
    """Copy a finished Copilot version directory into the workspace project."""
    src = Path(projects_dir) / project_id / "versions" / version_id
    dst = target_dir / "analyses" / version_id
    if not src.exists():
        raise FileNotFoundError(src)
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    return dst


class OpenSourceIngestRunner(QObject):
    """Run the real Optiland bundle backend (no Zemax / no commercial license)."""

    progress = Signal(str)
    finished = Signal(bool, str)
    engine_id = "optiland"

    def __init__(self, settings: SettingsStore, env: CopilotEnvironment, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.env = env
        self.proc: QProcess | None = None
        self._buffer = ""
        self._projects_dir: Path | None = None
        self._pid = ""
        self._vid = ""
        self._finished_emitted = False
        self._cancelled = False

    @property
    def running(self) -> bool:
        return bool(self.proc and self.proc.state() != QProcess.ProcessState.NotRunning)

    @property
    def projects_dir(self) -> Path | None:
        return self._projects_dir

    def start(self, zmx_path: str, project_id: str, version_label: str,
              contract_path: str | None = None) -> bool:
        from . import optical_engines
        py = optical_engines.find_optiland_python(self.settings)
        script = Path(getattr(config, "TOOLS_DIR", "")) / "optiland_bundle.py"
        if not py or not script.exists():
            self.finished.emit(False, "Optiland 开源后端不可用（未找到解释器或 optiland_bundle.py）")
            return False
        try:
            ingest_dir = self.settings.get("workspace.ingest_dir", None)
        except Exception:
            ingest_dir = None
        self._projects_dir = Path(ingest_dir or str(config.LOCAL_APP_DIR / "ingest"))
        self._projects_dir.mkdir(parents=True, exist_ok=True)
        self._pid = str(project_id or "open_source")
        vid = str(version_label or "optiland").replace(" ", "_")
        out_dir = self._projects_dir / self._pid / "versions" / vid
        if out_dir.exists():
            shutil.rmtree(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        self._vid = vid
        self.proc = QProcess(self)
        self.proc.setProgram(str(py))
        args = ["-X", "utf8", str(script), "--zmx", str(zmx_path),
                "--out-dir", str(out_dir)]
        if contract_path and Path(contract_path).exists():
            args += ["--contract", str(contract_path)]
        self.proc.setArguments(args)
        self.proc.setWorkingDirectory(str(Path(getattr(config, "TOOLS_DIR", "."))))
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONUTF8", "1")
        env.insert("PYTHONIOENCODING", "utf-8")
        self.proc.setProcessEnvironment(env)
        self.proc.readyReadStandardOutput.connect(self._on_stdout)
        self.proc.readyReadStandardError.connect(self._on_stderr)
        self.proc.finished.connect(self._on_finished)
        self.proc.errorOccurred.connect(self._on_error)
        self.proc.start()
        if not self.proc.waitForStarted(8000):
            self.finished.emit(False, f"Optiland 引擎启动失败：{self.proc.errorString()}")
            return False
        self.progress.emit("已启动 Optiland 开源引擎分析（无需 Zemax 商业许可）")
        return True

    def _on_stdout(self):
        if not self.proc:
            return
        self._buffer += bytes(self.proc.readAllStandardOutput()).decode("utf-8", errors="replace")
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            if line.strip():
                self.progress.emit(line.strip())

    def _on_stderr(self):
        if not self.proc:
            return
        for line in bytes(self.proc.readAllStandardError()).decode("utf-8", errors="replace").splitlines():
            if line.strip():
                self.progress.emit("[Optiland stderr] " + line.strip())

    def _on_error(self, err):
        if not self._finished_emitted:
            self._finished_emitted = True
            self.finished.emit(False, f"Optiland 引擎错误：{err}")

    def _on_finished(self, code, status):
        if self._cancelled:
            if not self._finished_emitted:
                self._finished_emitted = True
                self.finished.emit(False, "已取消")
            return
        if code != 0:
            if not self._finished_emitted:
                self._finished_emitted = True
                self.finished.emit(False, f"Optiland 分析失败，退出码 {code}（详见日志）")
            return
        if not self._finished_emitted:
            self._finished_emitted = True
            self.finished.emit(True, f"{self._pid}/{self._vid} (Optiland open-source)")

    def cancel(self) -> bool:
        if not self.running:
            return False
        self._cancelled = True
        pid = self.proc.processId() if self.proc else 0
        try:
            from .process_tree import kill_process_tree
            if pid:
                kill_process_tree(int(pid))
        except Exception:
            log.exception("kill_process_tree failed during open-source cancel")
        try:
            self.proc.kill()
            self.proc.waitForFinished(3000)
        except Exception:
            pass
        if not self._finished_emitted:
            self._finished_emitted = True
            self.finished.emit(False, "已取消（Optiland 进程树已终止）")
        return True

    def latest_version(self):
        return self._pid, self._vid
