"""Offline safeguards for isolated installs. All writes are confined to pytest fixtures."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

import build
from app import config
from tools import release_deploy as release


@pytest.fixture
def paths(tmp_path, monkeypatch):
    root = tmp_path / "光学系统设计" / "ODA"
    monkeypatch.setattr(config, "ODA_ROOT", root)
    monkeypatch.setattr(config, "LOCAL_APP_DIR", root / "Runtime")
    monkeypatch.setattr(config, "DEFAULT_WORKSPACE", root / "Workspaces" / "Default Workspace")
    monkeypatch.setattr(config, "SETTINGS_FILE", root / "settings.json")
    return root / "Apps" / "LightEye", root / "Backups" / "Releases", tmp_path / "ODA.lnk"


def create_program(directory):
    (directory / "_internal").mkdir(parents=True)
    (directory / "_internal" / "dependency.dll").write_bytes(b"dependency")
    (directory / release.EXE_NAME).write_bytes(b"program")


def test_installer_and_release_defaults_agree():
    assert release.DEFAULT_INSTALL_DIR == config.ODA_ROOT / "Apps" / "LightEye"
    assert release.DEFAULT_BACKUP_ROOT == config.ODA_ROOT / "Backups" / "Releases"
    iss = (build.ROOT / "installer" / "LightEye.iss").read_text(encoding="utf-8-sig")
    target = r"{localappdata}\Programs\LightEye"
    assert f"DefaultDirName={target}" in iss.splitlines()
    assert "UsePreviousAppDir=yes" in iss.splitlines()
    assert "DelTree(" not in iss
    assert "DELETEAPPDATA" not in iss


def test_temp_and_cache_follow_oda_root(paths, monkeypatch):
    directory = config.ODA_ROOT / "Build"
    monkeypatch.setattr(build, "BUILD_ROOT", directory)
    monkeypatch.setattr(build, "BUILD_TEMP", directory / "Temp")
    monkeypatch.setattr(tempfile, "tempdir", None)
    for key in ("TEMP", "TMP", "TMPDIR", "PYINSTALLER_CONFIG_DIR", "PYTHONUTF8"):
        monkeypatch.setenv(key, "")
    build.configure_build_environment()
    assert Path(tempfile.gettempdir()) == directory / "Temp"
    for name in ("TEMP", "TMP", "TMPDIR"):
        assert Path(os.environ[name]) == directory / "Temp"
    assert Path(os.environ["PYINSTALLER_CONFIG_DIR"]) == directory / "Cache"
    assert build._compiler_path(build.BUILD_TEMP).samefile(build.BUILD_TEMP)


@pytest.mark.skipif(os.name != "nt", reason="requires Windows IShellLinkW")
def test_real_unicode_shortcut_roundtrip(paths):
    install, _, _ = paths
    create_program(install)
    shortcut = config.ODA_ROOT / "桌面" / "光学设计.lnk"
    info = release.deploy_shortcut(shortcut, install, "3.0.0")
    assert Path(info["Target"]) == install / release.EXE_NAME
    assert Path(info["WorkingDirectory"]) == install
    assert info["IconLocation"] == f"{install / release.EXE_NAME},0"


def test_deploy_rejects_projects_overlaps_and_foreign_files(paths):
    install, backup, shortcut = paths
    for protected in (config.ODA_ROOT, config.LOCAL_APP_DIR, config.DEFAULT_WORKSPACE,
                      config.ODA_ROOT / "Workspaces" / "Other", release.ROOT):
        with pytest.raises(RuntimeError):
            release.validate_deployment_paths(protected, backup, shortcut)
    for bad_backup in (install / "backup", install.parent):
        with pytest.raises(RuntimeError):
            release.validate_deployment_paths(install, bad_backup, shortcut)
    with pytest.raises(RuntimeError):
        release.validate_deployment_paths(install, backup, install / "icon.lnk")
    create_program(install)
    release.validate_deployment_paths(*paths)
    (install / "model.zmx").write_text("protected")
    with pytest.raises(RuntimeError, match="extra files"):
        release.validate_deployment_paths(*paths)
    assert (install / "model.zmx").read_text() == "protected"


def test_deploy_rejects_redirects(paths, monkeypatch):
    install, backup, shortcut = paths
    create_program(install)
    monkeypatch.setattr(os.path, "isjunction", lambda p: Path(p) == install)
    with pytest.raises(RuntimeError, match="Unsafe"):
        release.validate_deployment_paths(*paths)
    monkeypatch.setattr(os.path, "isjunction", lambda p: Path(p).name == "_internal")
    with pytest.raises(RuntimeError, match="Linked"):
        release._program_files(install)


def test_backup_detects_corrupt_dependency(paths, monkeypatch):
    install, backup, _ = paths
    create_program(install)
    monkeypatch.setattr(release, "exe_version_info", lambda p: {"FileVersion": "2.3.0.0"})
    copy = release.shutil.copytree

    def corrupt(src, dst, *args, **kwargs):
        result = copy(src, dst, *args, **kwargs)
        if src == install:
            (dst / "_internal" / "dependency.dll").write_bytes(b"wrong data")
        return result

    monkeypatch.setattr(release.shutil, "copytree", corrupt)
    with pytest.raises(RuntimeError, match="verification failed"):
        release.backup_install(install, backup)
    assert (install / "_internal" / "dependency.dll").read_bytes() == b"dependency"
    assert not list(backup.iterdir())


def test_rollback_restores_entire_installation_and_shortcut(paths, monkeypatch):
    install, backup, shortcut = paths
    create_program(install)
    monkeypatch.setattr(release, "exe_version_info", lambda p: {"FileVersion": "2.3.0.0"})
    monkeypatch.setattr(release, "close_running_app", lambda p: None)
    restored = []
    monkeypatch.setattr(release, "write_shortcut", lambda *args: restored.append(args))
    snapshot = release.backup_install(install, backup)
    assert snapshot["verified_sha256_files"] == 2
    (install / release.EXE_NAME).write_bytes(b"replacement")
    (install / "_internal" / "dependency.dll").unlink()
    release.restore_installation(snapshot, install, shortcut, {"exists": True, "Target": "previous"})
    assert (install / release.EXE_NAME).read_bytes() == b"program"
    assert (install / "_internal" / "dependency.dll").read_bytes() == b"dependency"
    assert restored[0][:2] == (shortcut, "previous")
    legacy = backup / (install.name + "_v2.1_archive")
    legacy.mkdir()
    release.rotate_backups(backup, install.name, 1)
    assert legacy.exists() and Path(snapshot["backup_path"]).exists()


def test_damaged_backup_does_not_replace_current_build(paths, monkeypatch):
    install, backup, shortcut = paths
    create_program(install)
    monkeypatch.setattr(release, "exe_version_info", lambda p: {"FileVersion": "2.3.0.0"})
    monkeypatch.setattr(release, "close_running_app", lambda p: None)
    snapshot = release.backup_install(install, backup)
    (Path(snapshot["backup_path"]) / "_internal" / "dependency.dll").write_bytes(b"damaged")
    (install / release.EXE_NAME).write_bytes(b"current")
    with pytest.raises(RuntimeError, match="damaged"):
        release.restore_installation(snapshot, install, shortcut, None)
    assert (install / release.EXE_NAME).read_bytes() == b"current"


def test_snapshot_tracks_current_workspace(paths):
    ws = config.ODA_ROOT / "Workspaces" / "历史项目"
    (ws / "Projects" / "MV80").mkdir(parents=True)
    (ws / "workspace.json").write_text('{"current_project":"MV80"}', encoding="utf-8")
    config.SETTINGS_FILE.write_text(json.dumps({"workspace": {"current": str(ws)}}), encoding="utf-8")
    data = release.workspace_snapshot()
    assert data["workspace_dir"] == str(ws)
    assert data["project_count"] == 1 and data["current_project"] == "MV80"


def test_git_release_refuses_unreviewed_or_partially_staged_sources(monkeypatch):
    def fake(*args, **kwargs):
        if args[0] == "ls-files":
            return SimpleNamespace(stdout="tools/unreviewed.py\0" if untracked else "")
        return SimpleNamespace(stdout="tracked.py\0")

    monkeypatch.setattr(release, "git", fake)
    untracked = True
    with pytest.raises(RuntimeError, match="tools/unreviewed.py"):
        release.check_release_index()
    untracked = False
    with pytest.raises(RuntimeError, match="Unstaged"):
        release.check_release_index()


def test_release_tests_do_not_read_live_workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "BUILD_TEMP", tmp_path)
    seen = []

    def capture(cmd, **kwargs):
        env = kwargs["env"]
        assert env.get("LOCALAPPDATA") == os.environ.get("LOCALAPPDATA")
        for key in ("ODA_ROOT", "APPDATA"):
            assert Path(env[key]).is_relative_to(tmp_path)
            assert env[key] != os.environ.get(key)
        assert Path(cmd[cmd.index("--basetemp") + 1]).parent == Path(env["ODA_ROOT"]).parent
        seen.append(True)

    monkeypatch.setattr(release, "run", capture)
    release.run_tests(False)
    assert seen == [True]
