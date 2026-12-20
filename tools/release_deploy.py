#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One-click LightEye release pipeline: test -> build -> deploy -> launch -> git archive.

Release steps:
  * run offline pytest suite;
  * build Windows app + Inno Setup installer via build.py;
  * gracefully close running LightEye.exe;
  * back up the current installation directory;
  * replace ODA/Apps/LightEye using the local dist mirror;
  * update the desktop shortcut and launch through it;
  * verify installed EXE path/version and startup log;
  * commit source changes and create annotated tag v<APP_VERSION>;
  * rewrite BUILD_SOURCE.json / DEPLOYMENT.json so Git, build and installed
    version correspond exactly.

On any deployment/launch failure the previous installation and shortcut are
restored automatically. User data (workspaces, APPDATA providers,
API keys in keyring/DPAPI) is never modified by this script.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402
import build as build_mod  # noqa: E402

DESKTOP = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"
SHORTCUT_NAME = "LightEye.lnk"
DEFAULT_INSTALL_DIR = config.ODA_ROOT / "Apps" / "LightEye"
DEFAULT_BACKUP_ROOT = config.ODA_ROOT / "Backups" / "Releases"
EXE_NAME = "LightEye.exe"
ISCC_CANDIDATES = [
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
    Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
    Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
]
SENSITIVE_NAMES = {
    "providers.json", "settings.json", "secure.dat", "providers_secure.dat",
    "credentials.json", "provider_config.json", "settings.tmp",
}
SENSITIVE_SUFFIXES = (".pem", ".key", ".pfx", ".p12", ".kdbx")
MAX_GIT_FILE_BYTES = 15 * 1024 * 1024


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _psq(value) -> str:
    return str(value).replace("'", "''")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run(cmd, *, cwd=None, timeout=None, check=True, quiet=False, env=None):
    cmd = [str(x) for x in cmd]
    if not quiet:
        print(">", " ".join(cmd), flush=True)
    res = subprocess.run(
        cmd, cwd=str(cwd or ROOT), text=True, encoding="utf-8",
        errors="replace", capture_output=True, timeout=timeout, env=env)
    if not quiet:
        if res.stdout:
            text = res.stdout.rstrip()
            print(text[-4000:] if len(text) > 4000 else text)
        if res.stderr:
            text = res.stderr.rstrip()
            print((text[-2000:] if len(text) > 2000 else text), file=sys.stderr)
    if check and res.returncode != 0:
        raise RuntimeError(
            f"command failed ({res.returncode}): {' '.join(cmd)}\n"
            f"stdout: {res.stdout[-1200:]}\nstderr: {res.stderr[-1200:]}")
    return res


def powershell(script: str, *, timeout: int = 120, check: bool = True):
    # Windows PowerShell otherwise writes JSON using its console code page.
    script = "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); " + script
    res = run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        timeout=timeout, check=check, quiet=True)
    if res.returncode != 0 and check:
        raise RuntimeError(f"PowerShell failed: {res.stderr[-1000:]}")
    return res


def powershell_json(script: str, *, timeout: int = 120):
    res = powershell(script, timeout=timeout)
    lines = [x.strip() for x in res.stdout.splitlines() if x.strip()]
    if not lines:
        raise RuntimeError(f"PowerShell returned no output: {script[:200]}")
    return json.loads(lines[-1])


def _rmtree(path: Path) -> None:
    if not path.is_absolute() or path.parent == path or path.resolve() != path:
        raise RuntimeError(f"Refusing redirected removal: {path}")
    if not path.exists():
        return

    def _onerr(func, p, exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)

    shutil.rmtree(path, onerror=_onerr)


def validate_deployment_paths(install_dir: Path, backup_root: Path, shortcut: Path) -> None:
    """Reject ambiguous locations before closing a process or modifying files."""
    for path in (install_dir, backup_root):
        if (not path.is_absolute() or path.resolve() != path or ".." in path.parts
                or path.parent == path or path.is_symlink() or os.path.isjunction(path)):
            raise RuntimeError(f"Unsafe deployment path: {path}")
    if (install_dir.is_relative_to(backup_root) or backup_root.is_relative_to(install_dir)
            or shortcut.resolve().is_relative_to(install_dir)
            or not shortcut.is_absolute() or shortcut.suffix.lower() != ".lnk"
            or shortcut.is_symlink()):
        raise RuntimeError("Installation, backups and shortcut must be separate")
    protected = (ROOT, config.ODA_ROOT, config.APP_DATA_DIR, config.LOCAL_APP_DIR,
                 config.DEFAULT_WORKSPACE, Path.home())
    if (any(p.resolve().is_relative_to(install_dir) for p in protected)
            or any(install_dir.is_relative_to(p.resolve()) for p in
                   (ROOT, config.APP_DATA_DIR, config.LOCAL_APP_DIR, config.DEFAULT_WORKSPACE))
            or (install_dir.is_relative_to(config.ODA_ROOT)
                and install_dir.parent != config.ODA_ROOT / "Apps")):
        raise RuntimeError(f"Refusing protected installation location: {install_dir}")
    if install_dir.exists() and any(install_dir.iterdir()):
        if not (install_dir / EXE_NAME).is_file() or not (install_dir / "_internal").is_dir():
            raise RuntimeError(f"Not an existing LightEye installation: {install_dir}")
        allowed = {EXE_NAME, "_internal", "BUILD_SOURCE.json", "DEPLOYMENT.json",
                   "unins000.dat", "unins000.exe", "unins000.msg"}
        if any(p.name not in allowed for p in install_dir.iterdir()):
            raise RuntimeError(f"Refusing to overwrite extra files in {install_dir}")


def _program_files(directory: Path) -> dict[str, tuple[int, str]]:
    """Hash only ordinary files. An installation must never own a junction."""
    def fail(error):
        raise error

    manifest = {}
    for root, dirs, names in os.walk(directory, onerror=fail):
        for name in dirs + names:
            p = Path(root) / name
            if p.is_symlink() or os.path.isjunction(p):
                raise RuntimeError(f"Linked entry in program tree: {p}")
        for name in names:
            p = Path(root) / name
            manifest[str(p.relative_to(directory))] = (p.stat().st_size, sha256_file(p))
    return manifest


def _program_digest(manifest: dict) -> str:
    return hashlib.sha256(json.dumps(manifest, sort_keys=True).encode("utf-8")).hexdigest()


def exe_version_info(exe: Path) -> dict:
    if not exe.exists():
        return {"FileVersion": "", "ProductVersion": ""}
    data = powershell_json(
        "$v=(Get-Item -LiteralPath '" + _psq(exe) + "').VersionInfo; "
        "[PSCustomObject]@{FileVersion=$v.FileVersion;"
        "ProductVersion=$v.ProductVersion} | ConvertTo-Json -Compress")
    return data if isinstance(data, dict) else {"FileVersion": "", "ProductVersion": ""}


def version_matches(actual: str, version: str) -> bool:
    actual = str(actual or "").strip()
    return actual == f"{version}.0" or actual.startswith(version + ".")


def _shell_link():
    """Use IShellLinkW. WScript.Shell can replace Unicode paths with '?'."""
    import pythoncom
    from win32com.shell import shell

    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                      pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLinkW)
    return link, link.QueryInterface(pythoncom.IID_IPersistFile)


def shortcut_info(shortcut: Path) -> dict:
    if not shortcut.exists():
        return {"exists": False}
    link, storage = _shell_link()
    storage.Load(str(shortcut))
    icon, index = link.GetIconLocation()
    return {"exists": True, "Target": link.GetPath(0)[0],
            "Arguments": link.GetArguments(), "WorkingDirectory": link.GetWorkingDirectory(),
            "IconLocation": f"{icon},{index}", "Description": link.GetDescription()}


def write_shortcut(shortcut: Path, target: str, workdir: str, icon: str,
                   description: str, arguments: str = "") -> dict:
    shortcut.parent.mkdir(parents=True, exist_ok=True)
    link, storage = _shell_link()
    link.SetPath(target)
    link.SetArguments(arguments or "")
    link.SetWorkingDirectory(workdir)
    if icon:
        image, sep, index = icon.rpartition(",")
        link.SetIconLocation(image if sep else icon, int(index) if sep else 0)
    link.SetDescription(description)
    storage.Save(str(shortcut), True)
    return shortcut_info(shortcut)


def close_running_app(install_dir: Path) -> dict:
    script = r"""
$ErrorActionPreference = 'SilentlyContinue'
$exe = '__ODA_EXE__'
$procs = @(Get-Process -Name 'LightEye' -ErrorAction SilentlyContinue | Where-Object Path -EQ $exe)
$closed = @()
$forced = @()
if ($procs.Count -eq 0) {
  [PSCustomObject]@{closed=@();forced=@();still=@()} | ConvertTo-Json -Compress
  exit 0
}
foreach ($p in $procs) {
  try {
    if ($p.MainWindowHandle -ne 0) {
      $closed += $p.Id
      [void]$p.CloseMainWindow()
    }
  } catch {}
}
$deadline = (Get-Date).AddSeconds(12)
do {
  Start-Sleep -Milliseconds 300
  $left = @(Get-Process -Name 'LightEye' -ErrorAction SilentlyContinue | Where-Object Path -EQ $exe)
} while ($left.Count -gt 0 -and (Get-Date) -lt $deadline)
$still = @($left | ForEach-Object { $_.Id })
[PSCustomObject]@{closed=$closed;forced=$forced;still=$still} | ConvertTo-Json -Compress
""".replace("__ODA_EXE__", _psq(install_dir / EXE_NAME))
    data = powershell_json(script, timeout=60)
    if not isinstance(data, dict):
        data = {"closed": [], "forced": [], "still": []}
    still = data.get("still") or []
    if isinstance(still, int):
        still = [still]
    if still:
        raise RuntimeError(f"LightEye still running (PIDs={still})")
    if data.get("closed") or data.get("forced"):
        print(
            f"Closed running LightEye: graceful={data.get('closed') or []} "
            f"forced={data.get('forced') or []}", flush=True)
    else:
        print("No running LightEye process.", flush=True)
    return data


def providers_snapshot() -> dict:
    base = config.APP_DATA_DIR
    pp = base / "providers.json"
    if not pp.exists():
        return {"present": False, "providers": [], "active": {},
                "keys": {}, "settings_exists": (base / "settings.json").exists()}
    try:
        data = json.loads(pp.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    providers = []
    keys = {}
    settings = None
    try:
        from app.settings import SettingsStore
        settings = SettingsStore()
    except Exception:
        settings = None
    for item in data.get("providers") or []:
        if not isinstance(item, dict):
            continue
        pid = str(item.get("id") or "")
        providers.append({
            "id": pid,
            "name": item.get("name", ""),
            "base_url": item.get("base_url", ""),
            "api_format": item.get("api_format", ""),
            "models": [m.get("id") for m in (item.get("models") or [])
                       if isinstance(m, dict)],
            "enabled": bool(item.get("enabled", True)),
        })
        present = False
        if settings is not None and pid:
            try:
                present = bool(settings.has_provider_key(pid))
            except Exception:
                present = False
        keys[pid] = present
    return {
        "present": True,
        "providers": providers,
        "active": data.get("active") or {},
        "keys": keys,
        "settings_exists": (base / "settings.json").exists(),
    }


def workspace_snapshot() -> dict:
    ws = config.DEFAULT_WORKSPACE
    if config.SETTINGS_FILE.exists():
        settings = json.loads(config.SETTINGS_FILE.read_text(encoding="utf-8-sig"))
        current_path = settings.get("workspace", {}).get("current")
        if current_path:
            ws = config.migrated_path(current_path).resolve()
    meta = ws / "workspace.json"
    current = ""
    if meta.exists():
        try:
            current = json.loads(meta.read_text(encoding="utf-8")).get("current_project", "")
        except Exception:
            current = ""
    projects = ws / "Projects"
    return {
        "workspace_dir": str(ws),
        "workspace_exists": ws.exists(),
        "current_project": current,
        "project_count": len([p for p in projects.iterdir() if p.is_dir()])
        if projects.exists() else 0,
    }


def _find_iscc() -> Path | None:
    return next((p for p in ISCC_CANDIDATES if p and p.exists()), None)


def run_tests(skip: bool) -> None:
    if skip:
        print("Skipping tests (--skip-tests).", flush=True)
        return
    tmp = Path(tempfile.mkdtemp(prefix="test_", dir=build_mod.BUILD_TEMP))
    try:
        # Do not let tests bootstrap the installed workspace or load real
        # provider configuration. Keep pytest's own cleanup inside its child.
        # LOCALAPPDATA also locates the installed Z Code binary and its catalog.
        env = dict(os.environ, ODA_ROOT=str(tmp / "ODA"), APPDATA=str(tmp / "Roaming"))
        run([sys.executable, "-m", "pytest", "-q", "--basetemp", str(tmp / "cases"),
             "tests"], timeout=900, env=env)
    finally:
        _rmtree(tmp)


def build_release(skip: bool, use_installer: bool) -> dict:
    if skip:
        print("Skipping build (--skip-build).", flush=True)
    else:
        if use_installer and _find_iscc() is None:
            raise RuntimeError(
                "Inno Setup ISCC.exe not found; install Inno Setup 6 or use --no-installer")
        cmd = [sys.executable, "-X", "utf8", "build.py"]
        if not use_installer:
            cmd.append("--skip-installer")
        run(cmd, cwd=ROOT, timeout=1200)
    check = run([sys.executable, "tools/check_release_consistency.py",
                 *([] if use_installer else ["--source-only"])],
                cwd=ROOT, timeout=60)
    if "RELEASE-CONSISTENCY: OK" not in check.stdout:
        raise RuntimeError("release consistency check failed")
    dist_dir = ROOT / "dist" / "LightEye"
    exe = dist_dir / EXE_NAME
    if not exe.exists():
        raise RuntimeError(f"dist EXE missing: {exe}")
    info = exe_version_info(exe)
    if not version_matches(info.get("FileVersion", ""), config.APP_VERSION):
        raise RuntimeError(
            f"dist EXE version mismatch: {info.get('FileVersion')} vs {config.APP_VERSION}")
    setup = ROOT / "dist" / "installer" / (
        f"LightEye-Setup-{config.APP_VERSION}.exe")
    if use_installer and not setup.exists():
        raise RuntimeError(f"installer missing: {setup}")
    return {"dist_dir": dist_dir, "exe": exe, "setup": setup,
            "exe_version": info, "use_installer": use_installer}


def backup_install(install_dir: Path, backup_root: Path) -> dict | None:
    if not install_dir.exists() or not any(install_dir.iterdir()):
        print("No existing installation to back up.", flush=True)
        return None
    old_info = exe_version_info(install_dir / EXE_NAME)
    old_ver = old_info.get("FileVersion") or "unknown"
    backup_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    name = f"{install_dir.name}_v{old_ver}_{stamp}"
    dest = backup_root / name
    n = 1
    while dest.exists():
        n += 1
        dest = backup_root / f"{name}_{n}"
    print(f"Backing up {install_dir} -> {dest} ...", flush=True)
    original = _program_files(install_dir)
    try:
        shutil.copytree(install_dir, dest, symlinks=True)
        if _program_files(dest) != original:
            raise RuntimeError("backup verification failed: file list or SHA256 mismatch")
    except Exception:
        _rmtree(dest)
        raise
    old_sha = original[EXE_NAME][1]
    files = len(original)
    total = sum(size for size, _ in original.values())
    meta = {
        "schema": "oda.install_backup/1",
        "source_install_dir": str(install_dir),
        "backup_path": str(dest),
        "old_version": old_info.get("FileVersion", ""),
        "old_product_version": old_info.get("ProductVersion", ""),
        "exe_sha256": old_sha,
        "tree_sha256": _program_digest(original),
        "verified_sha256_files": files,
        "file_count": files,
        "total_bytes": total,
        "created_at": _now_iso(),
    }
    (backup_root / f"{dest.name}.meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Backup complete: {files} files, {total / 1024 / 1024:.1f} MiB", flush=True)
    return meta


def restore_installation(backup: dict | None, install_dir: Path,
                         shortcut: Path, shortcut_old: dict | None) -> None:
    print("!!! Restoring previous installation...", flush=True)
    close_running_app(install_dir)
    if backup:
        src = Path(backup["backup_path"])
        if (not src.is_dir() or src.resolve() != src or
                _program_digest(_program_files(src)) != backup["tree_sha256"]):
            raise RuntimeError("Rollback backup missing or damaged")
        _rmtree(install_dir)
        shutil.copytree(src, install_dir, symlinks=True)
        if _program_digest(_program_files(install_dir)) != backup["tree_sha256"]:
            raise RuntimeError("Restored file list or SHA256 mismatch")
        exe = install_dir / EXE_NAME
        print(f"Restored {install_dir} from {src} (exe_sha={sha256_file(exe)[:16] if exe.exists() else 'missing'}…)",
              flush=True)
    else:
        # First-time install failure: leave no partial directory behind.
        _rmtree(install_dir)
        print("Removed partial first-time installation.", flush=True)
    if shortcut_old is not None:
        if shortcut_old.get("exists"):
            write_shortcut(
                shortcut, shortcut_old.get("Target", ""),
                shortcut_old.get("WorkingDirectory", ""),
                shortcut_old.get("IconLocation", ""),
                shortcut_old.get("Description", ""),
                shortcut_old.get("Arguments", ""))
            print(f"Restored shortcut {shortcut}", flush=True)
        else:
            try:
                shortcut.unlink()
            except OSError:
                pass


def deploy_mirror(dist_dir: Path, install_dir: Path) -> None:
    _rmtree(install_dir)
    print(f"Mirroring {dist_dir} -> {install_dir}", flush=True)
    shutil.copytree(dist_dir, install_dir, symlinks=True)


def verify_installed(install_dir: Path, dist_exe: Path, version: str) -> dict:
    exe = install_dir / EXE_NAME
    if not exe.exists():
        raise RuntimeError(f"installed EXE missing: {exe}")
    digest = sha256_file(exe)
    dist_digest = sha256_file(dist_exe)
    if digest != dist_digest:
        raise RuntimeError(
            f"installed EXE differs from dist build: {digest[:12]} != {dist_digest[:12]}")
    info = exe_version_info(exe)
    if not version_matches(info.get("FileVersion", ""), version):
        raise RuntimeError(f"installed EXE FileVersion {info.get('FileVersion')} != {version}")
    if not version_matches(info.get("ProductVersion", ""), version):
        raise RuntimeError(f"installed EXE ProductVersion {info.get('ProductVersion')} != {version}")
    return {"exe_sha256": digest, "version_info": info}


def deploy_shortcut(shortcut: Path, install_dir: Path, version: str) -> dict:
    exe = install_dir / EXE_NAME
    info = write_shortcut(
        shortcut, str(exe), str(install_dir), f"{exe},0",
        f"LightEye {version}")
    target = Path(str(info.get("Target") or "")).resolve()
    if target != exe.resolve():
        raise RuntimeError(f"shortcut target mismatch: {info.get('Target')} != {exe}")
    wd = str(info.get("WorkingDirectory") or "").rstrip("\\/").lower()
    if wd != str(install_dir).rstrip("\\/").lower():
        raise RuntimeError(f"shortcut workdir mismatch: {info.get('WorkingDirectory')}")
    return info


def launch_via_shortcut(shortcut: Path, install_dir: Path, version: str,
                        log_path: Path) -> dict:
    before = log_path.stat() if log_path.exists() else None
    exe = install_dir / EXE_NAME
    script = (
        "$ErrorActionPreference='Stop'; "
        "$lnk='" + _psq(shortcut) + "'; "
        "$exe=[IO.Path]::GetFullPath('" + _psq(exe) + "'); "
        "Start-Process -FilePath $lnk; "
        "$deadline=(Get-Date).AddSeconds(50); $p=$null; "
        "while((Get-Date) -lt $deadline){ Start-Sleep -Milliseconds 500; "
        "$cands=@(Get-Process -Name 'LightEye' -ErrorAction SilentlyContinue); "
        "foreach($c in $cands){ try { "
        "if($c.MainWindowTitle -and $c.Responding -and ([IO.Path]::GetFullPath($c.Path) -ieq $exe)){ $p=$c; break } "
        "} catch {} }; if($p){ break } }; "
        "if(-not $p){ '{\"ok\":false}' | Write-Output; exit 1 }; "
        "$vi=(Get-Item -LiteralPath $exe).VersionInfo; "
        "[PSCustomObject]@{ok=$true;pid=$p.Id;path=$p.Path;title=$p.MainWindowTitle;"
        "responding=$p.Responding;file_version=$vi.FileVersion;"
        "product_version=$vi.ProductVersion} | ConvertTo-Json -Compress"
    )
    res = powershell_json(script, timeout=90)
    if not isinstance(res, dict) or not res.get("ok"):
        raise RuntimeError(f"launch via shortcut failed: {res}")
    try:
        actual_path = Path(str(res.get("path") or "")).resolve()
        if actual_path != exe.resolve():
            raise RuntimeError(f"launched process path mismatch: {actual_path} != {exe}")
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"could not resolve launched process path: {exc}")
    if not version_matches(res.get("file_version", ""), version):
        raise RuntimeError(f"launched EXE version mismatch: {res.get('file_version')}")
    # Verify startup log records this version (proves the launched binary ran).
    marker = f"{config.APP_NAME} {version} started"
    found = False
    deadline = time.time() + 8
    while time.time() < deadline:
        try:
            if log_path.exists():
                with open(log_path, "rb") as fh:
                    now = os.fstat(fh.fileno())
                    if before and os.path.samestat(before, now) and now.st_size >= before.st_size:
                        fh.seek(before.st_size)
                    if marker in fh.read().decode("utf-8", "replace"):
                        found = True
                        break
        except OSError:
            pass
        time.sleep(0.5)
    if not found:
        raise RuntimeError(f"No fresh startup marker in {log_path}")
    res["startup_log_marker"] = found
    res["startup_log_path"] = str(log_path)
    time.sleep(1.0)
    return res


def write_deployment_metadata(install_dir: Path, dist_dir: Path, version: str,
                              backup: dict | None, launch: dict | None,
                              preserved: dict, git_info: dict | None = None) -> dict:
    exe = install_dir / EXE_NAME
    meta = {
        "schema": "oda.deployment/1",
        "app_version": version,
        "installed_at": _now_iso(),
        "install_dir": str(install_dir),
        "exe_path": str(exe),
        "exe_sha256": sha256_file(exe) if exe.exists() else "",
        "exe_version": exe_version_info(exe),
        "backup": backup,
        "launched_via_shortcut": launch,
        "preserved_user_state": preserved,
        "deployed_by": "tools/release_deploy.py",
    }
    if git_info:
        meta["git"] = git_info
    (install_dir / "DEPLOYMENT.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    manifest = ROOT / "dist" / "BUILD_SOURCE.json"
    if manifest.exists():
        shutil.copy2(manifest, install_dir / "BUILD_SOURCE.json")
    return meta


def rotate_backups(backup_root: Path, install_name: str, keep: int) -> None:
    if keep <= 0 or not backup_root.exists():
        return
    dirs = []
    for p in backup_root.iterdir():
        if (not p.name.startswith(install_name + "_v") or not p.is_dir()
                or p.resolve() != p):
            continue
        meta = p.parent / f"{p.name}.meta.json"
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
            if (data.get("schema") == "oda.install_backup/1"
                    and Path(data["backup_path"]) == p and data.get("verified_sha256_files")
                    and (p / EXE_NAME).is_file()):
                dirs.append(p)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    dirs.sort(key=lambda p: (p.parent / f"{p.name}.meta.json").stat().st_mtime, reverse=True)
    for old in dirs[keep:]:
        print(f"Removing old backup {old.name}", flush=True)
        _rmtree(old)
        meta = old.parent / f"{old.name}.meta.json"
        try:
            if meta.exists():
                meta.unlink()
        except OSError:
            pass


def git(*args, check: bool = True, quiet: bool = True):
    return run(["git", *args], cwd=ROOT, check=check, quiet=quiet)


def tracked_changes() -> bool:
    """Keep local handoffs and other untracked files out of release commits."""
    return bool(git("status", "--porcelain", "--untracked-files=no").stdout.strip())


def check_release_index() -> bool:
    new = git("ls-files", "--others", "--exclude-standard", "-z", "--",
              "app", "resources", "tools", "installer", "tests").stdout
    if new:
        raise RuntimeError("Review and stage new source files before release: "
                           + ", ".join(new.strip("\0").split("\0")[:10]))
    staged = bool(git("diff", "--cached", "--name-only", "-z").stdout)
    if staged and git("diff", "--name-only", "-z").stdout:
        raise RuntimeError("Unstaged changes would not match the staged release")
    return staged


def git_preflight(version: str) -> None:
    branch = git("branch", "--show-current").stdout.strip()
    print(f"Git branch: {branch}", flush=True)
    if not git("config", "user.name", check=False).stdout.strip():
        raise RuntimeError("git user.name is not configured")
    tag = f"v{version}"
    head = git("rev-parse", "HEAD").stdout.strip()
    tag_res = git("rev-parse", "-q", "--verify", f"refs/tags/{tag}", check=False)
    check_release_index()
    dirty = tracked_changes()
    if tag_res.returncode == 0:
        tag_commit = git("rev-list", "-n1", tag).stdout.strip()
        if dirty:
            raise RuntimeError(
                f"tag {tag} already exists; bump APP_VERSION and CHANGELOG before committing new changes")
        if tag_commit != head:
            raise RuntimeError(
                f"tag {tag} points to {tag_commit[:12]} but HEAD is {head[:12]}; refusing to move history tag")


def git_archive(version: str, message: str = "") -> dict:
    tag = f"v{version}"
    head_before = git("rev-parse", "HEAD").stdout.strip()
    dirty = tracked_changes()
    tag_exists = git("rev-parse", "-q", "--verify", f"refs/tags/{tag}",
                     check=False).returncode == 0
    if tag_exists:
        tag_commit = git("rev-list", "-n1", tag).stdout.strip()
        if dirty:
            raise RuntimeError(f"tag {tag} already exists and working tree has changes")
        if tag_commit != head_before:
            raise RuntimeError(f"tag {tag} does not point to HEAD")
        print(f"Tag {tag} already points to HEAD; no new commit.", flush=True)
        return {"commit": head_before, "tag": tag, "new_commit": False}
    if dirty:
        if not check_release_index():
            raise RuntimeError("Stage the reviewed release files explicitly before archiving")
        staged = [x for x in git("diff", "--cached", "--name-only", "-z").stdout.split("\0") if x]
        if not staged:
            raise RuntimeError("no staged changes to commit")
        bad = []
        for rel in staged:
            p = ROOT / rel
            name = p.name.lower()
            if name in SENSITIVE_NAMES or name.endswith(SENSITIVE_SUFFIXES):
                bad.append(f"{rel} (sensitive filename)")
                continue
            if p.exists() and p.is_file() and p.stat().st_size > MAX_GIT_FILE_BYTES:
                bad.append(f"{rel} ({p.stat().st_size} bytes > limit)")
        if bad:
            raise RuntimeError("refusing to commit restricted files:\n  " + "\n  ".join(bad))
        msg = message or f"release: LightEye v{version}"
        git("commit", "-m", msg, quiet=False)
        commit = git("rev-parse", "HEAD").stdout.strip()
    else:
        commit = head_before
    # Re-check tag existence right before creating it.
    if git("rev-parse", "-q", "--verify", f"refs/tags/{tag}", check=False).returncode == 0:
        raise RuntimeError(f"tag {tag} appeared unexpectedly")
    git("tag", "-a", tag, "-m", f"LightEye {version}")
    commit = git("rev-parse", "HEAD").stdout.strip()
    status = git("status", "--porcelain", "--untracked-files=no").stdout.strip()
    if status:
        print("warning: working tree not completely clean after release commit:\n" + status,
              file=sys.stderr)
    print(f"Git archived: {commit[:12]} tag={tag}", flush=True)
    return {"commit": commit, "tag": tag, "new_commit": True}


def update_manifest_and_meta(install_dir: Path, dist_dir: Path, version: str,
                             backup: dict | None, launch: dict | None,
                             preserved: dict, git_info: dict | None) -> dict:
    # Regenerate BUILD_SOURCE.json from the now-committed tree (if git archived)
    # so build manifest commit/tag matches the installed artifact.
    try:
        build_mod.write_build_manifest()
    except Exception as exc:
        print(f"warning: could not refresh BUILD_SOURCE.json: {exc}", file=sys.stderr)
    return write_deployment_metadata(
        install_dir, dist_dir, version, backup, launch, preserved, git_info)


def main() -> int:
    ap = argparse.ArgumentParser(description="LightEye one-click release/deploy pipeline")
    ap.add_argument("--install-dir", default=str(DEFAULT_INSTALL_DIR))
    ap.add_argument("--backup-root", default=str(DEFAULT_BACKUP_ROOT))
    ap.add_argument("--shortcut", default=str(DESKTOP / SHORTCUT_NAME))
    ap.add_argument("--skip-tests", action="store_true")
    ap.add_argument("--skip-build", action="store_true")
    ap.add_argument("--skip-git", action="store_true")
    ap.add_argument("--no-launch", action="store_true")
    ap.add_argument("--no-installer", action="store_true",
                    help="skip building the public source installer; deploy the local frozen build")
    ap.add_argument("--commit-message", default="")
    ap.add_argument("--keep-backups", type=int, default=0,
                    help="retain every backup by default; >0 rotates verified releases only")
    ap.add_argument("--report-out", default="")
    args = ap.parse_args()

    version = config.APP_VERSION
    quad = f"{version}.0"
    install_dir = Path(args.install_dir)
    backup_root = Path(args.backup_root)
    shortcut = Path(args.shortcut)
    log_path = config.LOG_DIR / "app.log"
    validate_deployment_paths(install_dir, backup_root, shortcut)
    build_mod.configure_build_environment()
    print(f"LightEye release pipeline: version={version} install_dir={install_dir}", flush=True)

    # 0. Pre-build source consistency & Git preflight.
    run([sys.executable, "tools/check_release_consistency.py", "--source-only"],
        cwd=ROOT, timeout=60)
    if not args.skip_git:
        git_preflight(version)

    # 1. Tests.
    run_tests(args.skip_tests)

    # 2. Build (or reuse dist).
    use_installer = not args.no_installer
    build_info = build_release(args.skip_build, use_installer)

    # 3. Close running app; snapshot user state.
    close_running_app(install_dir)
    preserved_before = {
        "providers": providers_snapshot(),
        "workspace": workspace_snapshot(),
    }

    # 4. Backup current installation, and save shortcut for rollback.
    old_shortcut = shortcut_info(shortcut)
    validate_deployment_paths(install_dir, backup_root, shortcut)
    backup = backup_install(install_dir, backup_root)
    deployed_ok = False
    launch_info = None
    shortcut_info_new = None
    try:
        # 5. Deploy the local frozen EXE. The public installer has a
        # different layout and never ships the local runtime distribution.
        deploy_mirror(build_info["dist_dir"], install_dir)

        # 6. Verify installed binary and desktop shortcut.
        installed = verify_installed(install_dir, build_info["exe"], version)
        shortcut_info_new = deploy_shortcut(shortcut, install_dir, version)
        print(f"Installed {EXE_NAME} version={installed['version_info']} "
              f"sha256={installed['exe_sha256'][:16]}…", flush=True)

        # 7. Launch via desktop shortcut and verify.
        if not args.no_launch:
            launch_info = launch_via_shortcut(shortcut, install_dir, version, log_path)
            print(f"Launched via shortcut: pid={launch_info.get('pid')} "
                  f"path={launch_info.get('path')} title={launch_info.get('title')}", flush=True)

        # 8. Preserve/verify user state.
        preserved_after = {
            "providers": providers_snapshot(),
            "workspace": workspace_snapshot(),
        }
        if preserved_after["providers"] != preserved_before["providers"]:
            raise RuntimeError(
                "user provider/model/key state changed during deployment; rolling back")
        ws = preserved_before["workspace"]
        if ws["workspace_exists"] and (
                not preserved_after["workspace"]["workspace_exists"]
                or ws["project_count"] > preserved_after["workspace"]["project_count"]
                or ws["workspace_dir"] != preserved_after["workspace"]["workspace_dir"]):
            raise RuntimeError("User workspace changed during deployment; rolling back")
        preserved = {
            "providers_unchanged": True,
            "provider_count": len(preserved_after["providers"]["providers"]),
            "workspace": preserved_after["workspace"],
            "workspace_current_project": preserved_before["workspace"]["current_project"],
        }
        # 9. Write initial deployment metadata (git info filled after archive).
        meta = update_manifest_and_meta(
            install_dir, build_info["dist_dir"], version, backup,
            launch_info, preserved, None)
        deployed_ok = True
    except Exception as exc:
        print(f"DEPLOYMENT FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        try:
            restore_installation(backup, install_dir, shortcut, old_shortcut)
        except Exception as rexc:
            print(f"ROLLBACK FAILED: {type(rexc).__name__}: {rexc}", file=sys.stderr)
        return 1

    if not deployed_ok:
        return 1

    # 10. Git archive (after deployment is verified, per completion standard).
    git_info = None
    if not args.skip_git:
        try:
            git_info = git_archive(version, args.commit_message)
        except Exception as exc:
            print(f"GIT ARCHIVE FAILED (deployment itself succeeded): {type(exc).__name__}: {exc}",
                  file=sys.stderr)
            return 2
        # Refresh build manifest + deployment metadata with exact commit/tag.
        git_full = {
            "commit": git_info.get("commit", ""),
            "tag": git_info.get("tag", ""),
            "branch": git("branch", "--show-current").stdout.strip(),
        }
        meta = update_manifest_and_meta(
            install_dir, build_info["dist_dir"], version, backup,
            launch_info, preserved, git_full)
    else:
        meta = json.loads((install_dir / "DEPLOYMENT.json").read_text(encoding="utf-8"))

    if deployed_ok:
        rotate_backups(backup_root, install_dir.name, args.keep_backups)

    report = {
        "ok": True,
        "version": version,
        "quad_version": quad,
        "install_dir": str(install_dir),
        "installer_sha256": sha256_file(build_info["setup"])
        if use_installer and Path(build_info["setup"]).exists() else "",
        "dist_exe_sha256": sha256_file(build_info["exe"]),
        "installed_exe_sha256": meta.get("exe_sha256", ""),
        "backup": backup,
        "shortcut": shortcut_info_new,
        "launch": launch_info,
        "git": git_info,
        "metadata_path": str(install_dir / "DEPLOYMENT.json"),
        "build_manifest_path": str(install_dir / "BUILD_SOURCE.json"),
    }
    if args.report_out:
        out = Path(args.report_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    print("\nRELEASE-DEPLOY-OK", flush=True)
    print(json.dumps(report, ensure_ascii=False, indent=1), flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"RELEASE-DEPLOY-ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
