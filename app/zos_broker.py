# -*- coding: utf-8 -*-
"""Lifecycle manager for the persistent ODA Zemax/ZOS-API broker process."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

from . import config

_LOCK = threading.Lock()
_PROC: subprocess.Popen | None = None
_STATE_PATH = config.LOCAL_APP_DIR / "run" / "zemax_broker.json"
_LOG_PATH = config.LOG_DIR / "zemax_broker.log"


def _read_state() -> dict | None:
    try:
        d = json.loads(_STATE_PATH.read_text(encoding="utf-8"))
        if isinstance(d, dict) and d.get("port") and d.get("token") and d.get("pid"):
            return d
    except Exception:
        pass
    return None


def _health(state: dict, timeout: float = 1.0) -> bool:
    try:
        url = f"http://{state.get('host', '127.0.0.1')}:{int(state['port'])}/health"
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return bool(data.get("ok") and data.get("pid") == state.get("pid"))
    except Exception:
        return False


def _pid_alive(pid: int) -> bool:
    try:
        import psutil
        return bool(psutil.pid_exists(int(pid)))
    except Exception:
        try:
            os.kill(int(pid), 0)
            return True
        except Exception:
            return False


def ensure_started(python_exe: str | Path, copilot_root: str | Path | None = None) -> dict | None:
    """Return broker state, starting the broker if needed. Never runs ZOS itself."""
    global _PROC
    with _LOCK:
        state = _read_state()
        if state and _pid_alive(state.get("pid", 0)) and _health(state):
            return state
        py = Path(str(python_exe or ""))
        if not py.exists():
            return None
        script = Path(getattr(config, "TOOLS_DIR", Path(__file__).resolve().parent.parent / "tools")) / "zos_broker.py"
        if not script.exists():
            return None
        try:
            _STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            _STATE_PATH.unlink(missing_ok=True)
            _LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            log_fh = open(_LOG_PATH, "ab")
            creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            env = os.environ.copy()
            env["PYTHONUTF8"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"
            _PROC = subprocess.Popen(
                [str(py), "-X", "utf8", str(script),
                 "--state-file", str(_STATE_PATH)],
                cwd=str(Path(getattr(config, "RESOURCE_DIR", script.parent.parent)) / "copilot"),
                stdin=subprocess.DEVNULL, stdout=log_fh, stderr=log_fh,
                env=env, creationflags=creation)
            deadline = time.time() + 15.0
            while time.time() < deadline:
                st = _read_state()
                if st and _health(st):
                    return st
                if _PROC.poll() is not None:
                    break
                time.sleep(0.15)
        except Exception:
            return None
    return None


def broker_env(python_exe: str | Path, copilot_root: str | Path | None = None) -> dict[str, str]:
    state = ensure_started(python_exe, copilot_root)
    if not state:
        return {}
    return {
        "ODA_ZOS_BROKER_URL": f"http://{state.get('host', '127.0.0.1')}:{int(state['port'])}",
        "ODA_ZOS_BROKER_TOKEN": str(state["token"]),
    }


def current_env() -> dict[str, str]:
    """Non-starting lookup for child environments (Harness tasks)."""
    state = _read_state()
    if not state:
        return {}
    if not _pid_alive(state.get("pid", 0)):
        return {}
    return {
        "ODA_ZOS_BROKER_URL": f"http://{state.get('host', '127.0.0.1')}:{int(state['port'])}",
        "ODA_ZOS_BROKER_TOKEN": str(state["token"]),
    }


def stop_broker() -> None:
    global _PROC
    with _LOCK:
        state = _read_state()
        if state:
            try:
                req = urllib.request.Request(
                    f"http://{state.get('host', '127.0.0.1')}:{int(state['port'])}/shutdown",
                    data=b"{}", method="POST",
                    headers={"Content-Type": "application/json",
                             "X-ODA-Token": str(state.get("token", ""))})
                urllib.request.urlopen(req, timeout=2.0).read()
            except Exception:
                pass
            pid = int(state.get("pid") or 0)
            if pid and _pid_alive(pid):
                try:
                    from .process_tree import kill_process_tree
                    kill_process_tree(pid)
                except Exception:
                    try:
                        import psutil
                        psutil.Process(pid).kill()
                    except Exception:
                        pass
        try:
            _STATE_PATH.unlink(missing_ok=True)
        except Exception:
            pass
        _PROC = None
