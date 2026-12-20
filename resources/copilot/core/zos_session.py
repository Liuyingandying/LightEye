# -*- coding: utf-8 -*-
"""ZOS-API session management for Optical Design Copilot.

Design notes
------------
* OpticStudio 2024 R1 + pythonnet 3.2 on Python 3.13 (conda base) is the verified
  environment.  Python 3.9 has no pythonnet, so do not use it.
* Two connection modes:
    - ``standalone``: spawns a private OpticStudio instance (headless-ish, safest
      for batch work; the user's own OpticStudio window is untouched).
    - ``extension``: attaches to the running OpticStudio instance (faster, but the
      user must have OpticStudio open and in an extension-ready state).
* Every operation works on a *copy* of the source model.  The original .zmx is
  never loaded in-place and never saved over.  See ``ModelWorkspace``.
* Zemax text exports and layout image exports are written to an ASCII-only
  scratch directory (the short path of Runtime/odc_scratch)
  and then copied into the project.  Reason: ``ICrossSectionExport`` silently
  produces a corrupt bitmap when the output path contains non-ASCII characters,
  and ``IsValidFileName`` returns False for such paths.
"""
from __future__ import annotations

import os
import sys
import time
import shutil
import tempfile
import contextlib
from .oda_paths import ascii_directory, oda_root

def _zemax_directory() -> str:
    from pathlib import Path
    configured = os.environ.get("ZEMAX_DIR")
    if configured and Path(configured).is_absolute():
        return configured
    # OpticStudio registers its install folder under the current user.
    if os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Zemax") as k:
                helper = Path(winreg.QueryValueEx(k, "ZemaxRoot")[0])
                if (helper / "ZOSAPI.dll").is_file():
                    return str(helper)
        except OSError:
            pass
    for root in [Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Zemax",
                 Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "ANSYS Inc"]:
        if root.is_dir():
            for dll in sorted(root.glob("**/ZOSAPI.dll"), reverse=True):
                if (dll.parent / "OpticStudio.exe").is_file():
                    return str(dll.parent)
    return str(Path(os.environ.get("ProgramFiles","C:/Program Files")) / "Zemax")


ZEMAX_DIR = _zemax_directory()

SCRATCH = str(oda_root() / "Runtime" / "odc_scratch")


def scratch_root() -> str:
    return ascii_directory(SCRATCH)

_state = {"app": None, "system": None, "conn": None, "mode": None, "zemax_dir": ZEMAX_DIR}


class ZOSError(RuntimeError):
    pass


_REAL_ENV_MAP = {
    "USERPROFILE": "ODA_REAL_USERPROFILE",
    "APPDATA": "ODA_REAL_APPDATA",
    "LOCALAPPDATA": "ODA_REAL_LOCALAPPDATA",
    "TEMP": "ODA_REAL_TEMP",
    "TMP": "ODA_REAL_TMP",
    "HOME": "ODA_REAL_HOME",
}


def restore_native_licensing_env() -> dict:
    """Restore the real user profile env before launching OpticStudio/ZOS-API.

    Z Code Harness runs its CLI/tools inside an isolated provider profile
    (temporary USERPROFILE/APPDATA/LOCALAPPDATA/TEMP).  Ansys Licensing Client
    relies on the real Windows user profile/temp state to attach to the shared
    ansyscl proxy; running it under the isolated profile causes CONNECT_ERROR
    / '22-Invalid argument' and the 'Ansys 授权应用程序' dialog.  ODA passes the
    real paths in ODA_REAL_* variables; restore them only for this process
    before ZOS-API/OpticStudio starts.
    """
    changed = {}
    for key, src in _REAL_ENV_MAP.items():
        val = os.environ.get(src, "").strip()
        if val and os.path.exists(val):
            os.environ[key] = val
            changed[key] = val
    return changed


# --------------------------------------------------------------------------- #
# connection
# --------------------------------------------------------------------------- #
def _load_assemblies(zemax_dir: str):
    restore_native_licensing_env()
    import clr

    for p in (os.path.join(zemax_dir, "ZOS-API", "Libraries"), zemax_dir):
        if p not in sys.path:
            sys.path.append(p)
    clr.AddReference(os.path.join(zemax_dir, "ZOSAPI_NetHelper.dll"))
    import ZOSAPI_NetHelper

    if not ZOSAPI_NetHelper.ZOSAPI_Initializer.Initialize(zemax_dir):
        raise ZOSError(f"ZOSAPI_Initializer.Initialize failed for {zemax_dir}")
    clr.AddReference(os.path.join(zemax_dir, "ZOSAPI.dll"))
    clr.AddReference(os.path.join(zemax_dir, "ZOSAPI_Interfaces.dll"))
    import ZOSAPI

    return ZOSAPI


def connect(mode: str = "standalone", zemax_dir: str = ZEMAX_DIR, verbose: bool = False):
    """Connect and return (app, system).  Reuses an existing session if present."""
    if _state["app"] is not None and _state["system"] is not None:
        return _state["app"], _state["system"]

    restore_native_licensing_env()
    scratch_root()
    ZOSAPI = _load_assemblies(zemax_dir)
    from ZOSAPI import ZOSAPI_Connection

    conn = ZOSAPI_Connection()
    if mode == "extension":
        app = conn.ConnectAsExtension(0)
    else:
        app = conn.CreateNewApplication()
    if app is None:
        raise ZOSError("ZOS-API application creation returned None")
    if not app.IsValidLicenseForAPI:
        raise ZOSError("No valid OpticStudio API license")
    system = app.PrimarySystem
    if system is None:
        raise ZOSError("PrimarySystem is None")

    # Do not auto-recompute on every cell write; we trigger explicitly.
    try:
        system.UpdateMode = enum("ZOSAPI.LensUpdateMode.None")
    except Exception:
        pass
    try:
        for cat in ("SCHOTT", "OHARA", "HOYA", "CDGM", "SUMITA", "NHG", "HIKARI",
                    "NIKON", "NIKON-HIKARI", "LZOS", "CORNING", "PILKINGTON", "MISC"):
            try:
                system.SystemData.MaterialCatalogs.AddCatalog(cat)
            except Exception:
                pass
    except Exception:
        pass

    _state.update(app=app, system=system, conn=conn, mode=mode, zemax_dir=zemax_dir,
                  ZOSAPI=ZOSAPI)
    if verbose:
        print(f"[zos] connected mode={mode} license={app.LicenseStatus}", flush=True)
    return app, system


def get_system():
    if _state["system"] is None:
        connect()
    return _state["system"]


def get_app():
    if _state["app"] is None:
        connect()
    return _state["app"]


def zemax_api():
    if "ZOSAPI" not in _state:
        connect()
    return _state["ZOSAPI"]


def is_connected() -> bool:
    return _state["system"] is not None


def close():
    app = _state.get("app")
    mode = _state.get("mode")
    _state.update(app=None, system=None, conn=None, mode=None)
    if app is None:
        return
    if mode == "extension":
        # Extension sessions attach to the user's running OpticStudio: release
        # the COM references but never CloseApplication (it can hang pythonnet
        # and would tear down the user's GUI).
        try:
            del app
        except Exception:
            pass
        return
    try:
        app.CloseApplication()
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# enum helpers (pythonnet cannot always resolve nested enums by attribute path)
# --------------------------------------------------------------------------- #
_TYPE_MAP = None


def _type_map():
    global _TYPE_MAP
    if _TYPE_MAP is None:
        from System.Reflection import Assembly

        m = {}
        for dll in ("ZOSAPI_Interfaces.dll", "ZOSAPI.dll"):
            p = os.path.join(_state.get("zemax_dir", ZEMAX_DIR), dll)
            if not os.path.exists(p):
                continue
            try:
                asm = Assembly.LoadFrom(p)
                for t in asm.GetTypes():
                    try:
                        m[t.FullName] = t
                    except Exception:
                        pass
            except Exception:
                pass
        _TYPE_MAP = m
    return _TYPE_MAP


def enum(full_name: str):
    """enum('ZOSAPI.SystemData.ZemaxApertureType.ObjectSpaceNA') -> .NET enum value."""
    from System import Enum

    tm = _type_map()
    parts = full_name.split(".")
    for i in range(len(parts) - 1, 0, -1):
        tn = ".".join(parts[:i])
        if tn in tm:
            return Enum.Parse(tm[tn], parts[i])
    raise ValueError(f"unknown enum {full_name}")


def enum_names(type_name: str):
    from System import Enum

    return list(Enum.GetNames(_type_map()[type_name]))


# --------------------------------------------------------------------------- #
# model workspace: never mutate the original file
# --------------------------------------------------------------------------- #
class ModelWorkspace:
    """Loads a .zmx into a scratch copy so the source file is never touched.

    Usage::

        with ModelWorkspace(src_zmx) as ws:
            system = ws.system
            ...
            ws.save_as(dest_zmx)      # explicit save of a *new* file
    """

    def __init__(self, src_path: str, mode: str = "standalone"):
        self.src_path = os.path.abspath(src_path)
        if not os.path.exists(self.src_path):
            raise FileNotFoundError(self.src_path)
        self.mode = mode
        self._scratch_copy = None
        self.app = None
        self.system = None
        self.src_sha256 = None
        self.src_mtime = None

    def __enter__(self):
        import hashlib

        with open(self.src_path, "rb") as fh:
            self.src_sha256 = hashlib.sha256(fh.read()).hexdigest()
        self.src_mtime = os.path.getmtime(self.src_path)

        self.app, self.system = connect(self.mode)
        # The input filename itself may also contain Chinese characters.
        extension = os.path.splitext(self.src_path)[1].lower()
        if extension not in (".zmx", ".zos"):
            extension = ".zmx"
        self._scratch_copy = os.path.join(
            scratch_root(), f"ws_{os.getpid()}_{time.time_ns()}{extension}")
        shutil.copy2(self.src_path, self._scratch_copy)
        self.system.LoadFile(self._scratch_copy, False)
        return self

    def __exit__(self, *exc):
        self._scratch_copy = None
        return False

    # -- convenience ------------------------------------------------------- #
    @property
    def lde(self):
        return self.system.LDE

    def save_as(self, dest_path: str):
        dest_path = os.path.abspath(dest_path)
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        # SaveAs needs an ASCII-safe intermediate, then atomically replace the
        # real target so a pause/cancel during save can never truncate an
        # existing candidate design.
        tmp = os.path.join(scratch_root(), f"save_{os.getpid()}_{time.time_ns()}.zmx")
        self.system.SaveAs(tmp)
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        part = dest_path + f".oda_tmp_{os.getpid()}_{int(time.time()*1000)}"
        try:
            shutil.copy2(tmp, part)
            os.replace(part, dest_path)
        finally:
            for p in (part, tmp):
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except OSError:
                    pass
        return dest_path

    def original_unchanged(self) -> bool:
        import hashlib

        with open(self.src_path, "rb") as fh:
            now = hashlib.sha256(fh.read()).hexdigest()
        return now == self.src_sha256 and os.path.getmtime(self.src_path) == self.src_mtime


@contextlib.contextmanager
def scratch_dir(prefix: str = "run"):
    d = tempfile.mkdtemp(prefix=prefix + "_", dir=scratch_root())
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def copy_to_project(src: str, dest: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    shutil.copy2(src, dest)
    return dest
