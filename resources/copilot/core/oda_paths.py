"""Path policy shared by the desktop and standalone optical tools.

This module must not create directories or modify the environment on import.
PyInstaller and the release tools import it while preparing the build.
"""
from __future__ import annotations

import os
from pathlib import Path

def _default_root() -> Path:
    # A portable deployment in an existing ODA tree keeps its historical data.
    for folder in Path(__file__).resolve().parents:
        if (folder.name == "ODA" and (folder / "Workspaces").is_dir()
                and (folder / "Runtime").is_dir()):
            return folder
    return Path.home() / "Documents" / "LightEye"


DEFAULT_ROOT = _default_root()
COURSE_ROOT = DEFAULT_ROOT.parent


def oda_root() -> Path:
    override = os.environ.get("ODA_ROOT", "").strip()
    if not override:
        return DEFAULT_ROOT
    root = Path(override)
    if not root.is_absolute() or ".." in root.parts:
        raise ValueError("ODA_ROOT 必须为不含 .. 的绝对路径")
    return root


def ascii_directory(directory: str | Path) -> str:
    """Create the actual working directory and return a ZOS-safe name for it."""
    path = Path(directory).absolute()
    path.mkdir(parents=True, exist_ok=True)
    if os.name != "nt" or str(path).isascii():
        return str(path)

    # ICrossSectionExport may silently corrupt an image on non-ASCII paths.
    # Shorten only the API argument, never the paths recorded in ODA.
    import ctypes

    buf = ctypes.create_unicode_buffer(32768)
    size = ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, len(buf))
    if 0 < size < len(buf) and buf.value.isascii() and path.samefile(buf.value):
        return buf.value
    raise OSError(f"ZOS-API 需要纯 ASCII 路径，无法获取该目录的短文件名：{path}")
