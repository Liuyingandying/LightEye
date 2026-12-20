"""Application constants and paths for the LightEye desktop app."""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

from resources.copilot.core.oda_paths import COURSE_ROOT, oda_root

LEGACY_NAME = "Optical Design Assistant"
APP_NAME = "LightEye"
APP_NAME_CN = "光眼"
APP_ID = "OpticalDesignAssistant"
APP_VERSION = "3.0.0"
APP_BUILD = "2026.12.20"
APP_PUBLISHER = "LightEye Project"
APP_DESCRIPTION = "Open-source AI optical design platform for Optiland and Zemax."

IS_FROZEN = bool(getattr(sys, "frozen", False))
BASE_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent.parent
RESOURCE_DIR = (Path(getattr(sys, "_MEIPASS", BASE_DIR)) / "resources") if IS_FROZEN else Path(__file__).resolve().parent.parent / "resources"

# UI assets: single source of truth lives in resources/ui (the 1.0 prototype is
# archived under product_design/ and no longer loaded at runtime).
UI_DIR = RESOURCE_DIR / "ui"
# Runtime helper scripts executed as subprocesses by the real workflow
# (candidate worker, merit export, optimizer, Optiland evaluator).  In a
# PyInstaller build they are bundled under _internal/tools; in source runs
# they live in the repository tools/ directory.
TOOLS_DIR = (Path(getattr(sys, "_MEIPASS", BASE_DIR)) / "tools") if IS_FROZEN else Path(__file__).resolve().parent.parent / "tools"


def _find_optiland_python() -> Path:
    env = os.environ.get("ODA_OPTILAND_PYTHON", "").strip()
    cands = [Path(env)] if env else []
    bases = [BASE_DIR] + list(BASE_DIR.parents)[:7]
    for base in bases:
        cands.append(base / "phase4_r2_oss" / "_work" / "optiland_venv"
                     / "Scripts" / "python.exe")
    cands.append(COURSE_ROOT / "experiments/phase4_r2_oss/_work/optiland_venv/Scripts/python.exe")
    for cand in cands:
        if cand and cand.exists():
            return cand
    return cands[-1]


OPTILAND_PYTHON = _find_optiland_python()

# Sample projects bundled for first-run workspaces.
SAMPLE_DATA_DIR = RESOURCE_DIR / "sample_data"
DEV_SAMPLE_DIR = COURSE_ROOT / "optical_design_copilot" / "data" / "projects"

# Roaming configuration, keyring and DPAPI identity stay with the Windows user.
APP_DATA_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / APP_ID
ODA_ROOT = oda_root()
LOCAL_APP_DIR = ODA_ROOT / "Runtime"
TEMP_DIR = LOCAL_APP_DIR / "Temp"
LOG_DIR = LOCAL_APP_DIR / "logs"
CACHE_DIR = LOCAL_APP_DIR / "cache"
EXPORT_DIR = ODA_ROOT / "Exports"
SETTINGS_FILE = APP_DATA_DIR / "settings.json"
SECURE_FILE = APP_DATA_DIR / "secure.dat"
WINDOW_FILE = APP_DATA_DIR / "window.json"

WORKSPACES_DIR = ODA_ROOT / "Workspaces"
DEFAULT_WORKSPACE = WORKSPACES_DIR / "Default Workspace"
DEFAULT_PROJECTS_DIR = DEFAULT_WORKSPACE / "Projects"

SAMPLE_PROJECTS = {
    "cooke_triplet": {
        "name": "Cooke Triplet 50 mm · Demo",
        "kind": "成像物镜",
        "data_bundle": "sample:cooke",
        "status": "ready",
    },
}

COPILOT_CANDIDATES = [COURSE_ROOT / "optical_design_copilot"]

ZEMAX_CANDIDATES = [
    *([Path(os.environ["ZEMAX_DIR"])] if os.environ.get("ZEMAX_DIR") else []),
    Path(r"C:\Program Files\Zemax"),
    Path(r"C:\Program Files\Ansys Inc"),
    Path(r"C:\Program Files\ANSYS Inc"),
    Path(r"D:\Program Files\Zemax"),
    Path(r"D:\Program Files\ANSYS Inc"),
    Path(r"C:\Zemax"),
]

DOCUMENTS = Path.home() / "Documents"
DEFAULT_WINDOW = (1440, 920)


def migrated_path(value: str | Path) -> Path:
    """Translate only known legacy ODA roots, leaving custom paths alone."""
    path = Path(value)
    if ".." in path.parts:
        return path
    for old, new in (
        (DOCUMENTS / LEGACY_NAME, WORKSPACES_DIR),
        (Path.home() / "Downloads" / LEGACY_NAME, ODA_ROOT / "History/Exports"),
        (Path("E:/ODA_Lab"), WORKSPACES_DIR / "Lab"),
        (Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / APP_ID, LOCAL_APP_DIR),
        (Path("C:/oda_chat_install_final3"), ODA_ROOT / "Apps" / APP_ID),
        (Path.home() / "Downloads" / APP_NAME, ODA_ROOT / "History/Exports"),
        *((Path("C:/") / name, ODA_ROOT / "History/Probes" / name) for name in
          ("oda_probe_ws", "oda_probe_ws2", "oda_probe_ws3", "oda_final3_probe_ws")),
    ):
        if path.is_relative_to(old):
            candidate = new / path.relative_to(old)
            # Do not abandon an existing project if its migration is incomplete.
            if candidate.exists() or not path.exists():
                return candidate
    return path


def migrate_path_fields(record: dict, *keys: str) -> None:
    """Do not search or modify free text, session messages or credentials."""
    if isinstance(record, dict):
        for key in keys:
            value = record.get(key)
            if isinstance(value, str) and value and Path(value).is_absolute():
                mapped = migrated_path(value)
                if mapped != Path(value):
                    record[key] = str(mapped)


def ensure_copilot_path() -> Path | None:
    """Make the bundled knowledge layer importable exactly once.

    The historical code inserted ``resources/copilot`` inside individual
    services.  Keeping the path setup here gives one explicit bootstrap while
    the modules themselves still use their existing ``core`` / ``knowledge``
    import names.
    """
    root = RESOURCE_DIR / "copilot"
    if not root.exists():
        return None
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    return root


def ensure_dirs() -> None:
    for p in (APP_DATA_DIR, LOCAL_APP_DIR, LOG_DIR, CACHE_DIR, TEMP_DIR):
        p.mkdir(parents=True, exist_ok=True)


def configure_runtime() -> None:
    """Scope temp and cache changes to this GUI and its children."""
    import tempfile

    ensure_dirs()
    os.environ["ODA_ROOT"] = str(ODA_ROOT)
    # Ansys uses the Windows user's temp directory to find its local service.
    # Keep a process-local copy before redirecting application caches.
    for key in ("TEMP", "TMP", "TMPDIR"):
        original = os.environ.get(key)
        if key != "TMPDIR" and original and Path(original).is_dir():
            os.environ.setdefault("ODA_REAL_" + key, original)
        os.environ[key] = str(TEMP_DIR)
    tempfile.tempdir = str(TEMP_DIR)
    os.environ["MPLCONFIGDIR"] = str(CACHE_DIR / "matplotlib")
    os.environ["NUMBA_CACHE_DIR"] = str(CACHE_DIR / "numba")


def resource_path(*parts: str) -> Path:
    return RESOURCE_DIR.joinpath(*parts)


def sample_source() -> Path:
    if SAMPLE_DATA_DIR.exists() and any((SAMPLE_DATA_DIR / k).exists() for k in SAMPLE_PROJECTS):
        return SAMPLE_DATA_DIR
    return DEV_SAMPLE_DIR


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def app_title(project_name: str | None = None) -> str:
    if project_name:
        return f"{APP_NAME_CN} · {APP_NAME} — {project_name}"
    return f"{APP_NAME_CN} · {APP_NAME}"
