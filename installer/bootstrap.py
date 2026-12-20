"""First-run setup for the source-based LightEye installer on Windows."""
import ctypes
import hashlib
import os
from pathlib import Path
import platform
import struct
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ROOT / "installer" / "requirements.txt"
PROBE = (
    "import keyring, win32crypt, pythoncom, psutil, yaml, requests, numpy, scipy, clr;"
    "from PySide6 import QtWidgets, QtWebEngineWidgets, QtWebChannel"
)


def usable(python):
    if not python.is_file():
        return False
    try:
        result = subprocess.run([str(python), "-I", "-B", "-c", PROBE],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=90)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def ensure_runtime(base, directory, ask):
    """Use an existing environment read-only, or provision a private venv."""
    key = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()[:12]
    venv = directory / ("py313-" + key)
    python = venv / "Scripts" / "python.exe"
    if usable(base):
        return base
    if usable(python):
        return python
    if os.environ.get("LIGHTEYE_NO_DOWNLOAD") == "1" or not ask(venv):
        return None
    # Never install into the user's base interpreter. Avoid following a
    # redirection or accidentally occupying an unrelated directory.
    if venv.resolve() != venv or (venv.exists() and not (venv / "pyvenv.cfg").exists()):
        raise RuntimeError("Please choose another LIGHTEYE_VENV_ROOT.")
    subprocess.run([str(base), "-I", "-m", "venv", str(venv)], check=True)
    subprocess.run([str(python), "-I", "-m", "pip", "--isolated", "install",
                    "--disable-pip-version-check", "--only-binary=:all:",
                    "--index-url", "https://pypi.org/simple", "-r", str(REQUIREMENTS)],
                   check=True, creationflags=subprocess.CREATE_NEW_CONSOLE)
    if not usable(python):
        raise RuntimeError("Dependency import check failed.")
    return python


def confirm(venv):
    message = (
        "LightEye requires Python libraries including PySide6, NumPy and SciPy. "
        "Download and install them from PyPI in a dedicated environment? "
        "A console window will show progress.\n\n"
        "是否从 PyPI 下载并安装运行依赖？将新建独立环境，下载进度在命令窗口显示。\n\n"
        + str(venv)
    )
    return ctypes.windll.user32.MessageBoxW(None, message, "LightEye", 0x124) == 6


def main():
    if (sys.version_info[:2] != (3, 13) or struct.calcsize("P") != 8
            or platform.python_implementation() != "CPython"):
        return 87  # ask LightEye.exe to continue interpreter discovery
    private = Path(os.environ["LOCALAPPDATA"]) / "LightEye" / "Environments"
    directory = Path(os.environ.get("LIGHTEYE_VENV_ROOT", private))
    if not directory.is_absolute():
        raise ValueError("LIGHTEYE_VENV_ROOT must be absolute")
    python = ensure_runtime(Path(sys.executable), directory, confirm)
    if not python:
        return 2
    env = dict(os.environ, LIGHTEYE_PYTHON=str(python), PYTHONNOUSERSITE="1",
               PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    env["PATH"] = str(python.parent) + os.pathsep + env.get("PATH", "")
    return subprocess.call([str(python), "-B", "-X", "utf8", str(ROOT / "main.py"),
                            *sys.argv[1:]], cwd=ROOT, env=env)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        if os.environ.get("LIGHTEYE_NO_DOWNLOAD") != "1":
            ctypes.windll.user32.MessageBoxW(
                None, "Setup failed. See installer\\FirstRun.txt.\n" + str(exc), "LightEye", 0x10)
        sys.exit(2)
