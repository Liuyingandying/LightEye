# -*- coding: utf-8 -*-
"""Optical engine detection and capability registry (Zemax + open-source).

Detection is strictly read-only: it never launches OpticStudio or an Ansys
licensing client.  A ZOS-API licence is only checked when a real Zemax
operation is executed.  When OpticStudio is unavailable (or explicitly
disabled with ``ODA_DISABLE_ZEMAX=1``), ODA selects the real Optiland backend.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import config

_CACHE: dict[str, tuple[float, dict]] = {}
_CACHE_TTL = 20.0


def _truthy(value) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def find_optiland_python(settings=None) -> Path | None:
    cands: list[Path] = []
    if settings is not None:
        for key in ("engine.optiland_python", "evaluation.optiland_python"):
            try:
                raw = str(settings.get(key, "") or "").strip()
            except Exception:
                raw = ""
            if raw:
                cands.append(Path(raw))
    env = os.environ.get("ODA_OPTILAND_PYTHON", "").strip()
    if env:
        cands.append(Path(env))
    try:
        if getattr(config, "OPTILAND_PYTHON", None):
            cands.append(Path(config.OPTILAND_PYTHON))
    except Exception:
        pass
    # Common per-user optiland venv locations (no network/install activity).
    for base in [Path.home(), Path.home() / "Documents", Path.cwd()] + list(Path.cwd().parents)[:4]:
        cands.append(base / ".oda_optiland" / "Scripts" / "python.exe")
        cands.append(base / "optiland_venv" / "Scripts" / "python.exe")
    for cand in cands:
        try:
            if cand and cand.exists() and cand.is_file():
                return cand
        except OSError:
            continue
    return None


def optiland_script() -> Path:
    tools = Path(getattr(config, "TOOLS_DIR", Path(__file__).resolve().parent.parent / "tools"))
    return tools / "optiland_backend.py"


def optiland_engine(settings=None, force: bool = False) -> dict:
    py = find_optiland_python(settings)
    script = optiland_script()
    key = f"optiland:{py}:{script}"
    now = time.monotonic()
    cached = _CACHE.get(key)
    if cached and not force and now - cached[0] < _CACHE_TTL:
        return dict(cached[1])
    out = {
        "schema": "oda.optical_engine/1",
        "id": "optiland",
        "name": "Optiland",
        "kind": "open_source",
        "license": "MIT",
        "commercial_license_required": False,
        "available": False,
        "python": str(py) if py else "",
        "script": str(script),
        "version": "",
        "capabilities": [],
        "limitations": [],
        "reason": "",
    }
    if not py:
        out["reason"] = "未找到已安装 Optiland 的 Python（可设置 ODA_OPTILAND_PYTHON 或 engine.optiland_python）"
    elif not script.exists():
        out["reason"] = f"Optiland 后端脚本不存在：{script}"
    else:
        try:
            env = os.environ.copy()
            env["PYTHONUTF8"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"
            r = subprocess.run(
                [str(py), "-X", "utf8", str(script), "info"],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=25, env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode == 0:
                data = json.loads((r.stdout or "").strip())
                if data.get("ok"):
                    out.update({
                        "available": True, "version": data.get("version", ""),
                        "capabilities": data.get("capabilities") or [],
                        "limitations": data.get("limitations") or [],
                        "provenance": data.get("provenance", ""),
                        "reason": "",
                    })
                else:
                    out["reason"] = str(data.get("error") or "Optiland info 返回失败")
            else:
                tail = ((r.stderr or r.stdout or "").strip().splitlines() or [""])[-1]
                out["reason"] = f"Optiland 检测失败（rc={r.returncode}）：{tail[:240]}"
        except Exception as exc:  # noqa: BLE001
            out["reason"] = f"Optiland 检测异常：{type(exc).__name__}: {exc}"[:300]
    # An import or timeout can take longer than the entire cache lifetime.
    _CACHE[key] = (time.monotonic(), dict(out))
    return out


def find_zemax_install(settings=None) -> Path | None:
    cands: list[Path] = []
    if settings is not None:
        try:
            raw = str(settings.get("zemax.path", "") or "").strip()
        except Exception:
            raw = ""
        if raw:
            cands.append(Path(raw))
    for c in getattr(config, "ZEMAX_CANDIDATES", []):
        cands.append(Path(c))
    for root in cands:
        if not root:
            continue
        if root.is_file() and root.name.lower().endswith("opticstudio.exe"):
            return root.parent
        if not root.exists():
            continue
        direct = root / "OpticStudio.exe"
        if direct.exists():
            return root
        try:
            for child in root.iterdir():
                if child.is_dir() and (child / "OpticStudio.exe").exists():
                    return child
        except OSError:
            pass
    return None


def zemax_engine(settings=None) -> dict:
    out = {
        "schema": "oda.optical_engine/1",
        "id": "zemax",
        "name": "Ansys Zemax OpticStudio / ZOS-API",
        "kind": "commercial",
        "commercial_license_required": True,
        "available": False,
        "install": "",
        "version": "",
        "zosapi_dlls": False,
        "pythonnet": False,
        "python": "",
        "license_checked": False,
        "reason": "",
        "capabilities": [
            "sequential_structure_create_edit", "real_ray_tracing", "fft_mtf",
            "spot_diagram", "field_curvature_distortion", "wavefront", "psf",
            "merit_function_optimization", "local_optimization",
            "zmx_import_export", "ingest_bundle",
        ],
        "limitations": ["Licence checkout occurs only on actual OpticStudio/ZOS-API use; ODA never launches Zemax just to check status."],
    }
    if _truthy(os.environ.get("ODA_DISABLE_ZEMAX", "")):
        out["reason"] = "Zemax 已被 ODA_DISABLE_ZEMAX 禁用（使用开源引擎）"
        return out
    install = find_zemax_install(settings)
    if not install:
        out["reason"] = "未检测到 OpticStudio 安装"
        return out
    out["install"] = str(install)
    import re
    m = re.search(r"(20\d\d)\s*R(\d)", str(install), re.I)
    out["version"] = f"{m.group(1)} R{m.group(2)}" if m else ""
    dlls = all((install / n).exists() for n in
               ("ZOSAPI_NetHelper.dll", "ZOSAPI.dll", "ZOSAPI_Interfaces.dll"))
    out["zosapi_dlls"] = bool(dlls)
    try:
        out["pythonnet"] = importlib.util.find_spec("clr") is not None
    except Exception:
        out["pythonnet"] = False
    out["python"] = sys.executable
    out["available"] = bool(dlls)
    # Read-only local licensing diagnostics (never prints secrets or launches a licence check).
    notes = []
    lic_dir = os.environ.get("ANSYSLIC_DIR", "").strip()
    lic_file = os.environ.get("ANSYSLMD_LICENSE_FILE", "").strip()
    if lic_dir and not os.path.exists(lic_dir):
        notes.append("ANSYSLIC_DIR 指向不存在的路径（可能只影响授权消息资源）")
    if not lic_file:
        notes.append("未设置 ANSYSLMD_LICENSE_FILE（由本机 Ansys 授权客户端配置决定）")
    out["license_env"] = {
        "ansyslic_dir_configured": bool(lic_dir),
        "ansyslic_dir_exists": bool(lic_dir and os.path.exists(lic_dir)),
        "ansyslmd_license_file_configured": bool(lic_file),
        "notes": notes,
        "policy": "ODA 不会在启动或状态检查时启动 OpticStudio/Ansys 授权检查；仅在真实 ZOS-API 操作时 checkout，并复用 ODA 自有会话。",
    }
    if not dlls:
        out["reason"] = "找到 OpticStudio 但 ZOS-API DLL 不完整"
    return out


def engine_status(settings=None, force: bool = False) -> dict:
    z = zemax_engine(settings)
    o = optiland_engine(settings, force=force)
    if z.get("available"):
        recommended = "zemax"
    elif o.get("available"):
        recommended = "optiland"
    else:
        recommended = "none"
    return {
        "schema": "oda.optical_engines/1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "recommended": recommended,
        "zemax": z,
        "optiland": o,
        "open_source_available": bool(o.get("available")),
        "open_source_requires_commercial_license": False,
        "engine_label": ("Ansys Zemax OpticStudio / ZOS-API" if recommended == "zemax"
                         else ("Optiland (open-source, no commercial license)" if recommended == "optiland"
                               else "none available")),
    }


def open_source_backend_command(settings=None) -> list[str] | None:
    py = find_optiland_python(settings)
    script = optiland_script()
    if not py or not script.exists():
        return None
    return [str(py), "-X", "utf8", str(script)]
