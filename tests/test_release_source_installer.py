"""Public installer packaging and first-run isolation. No network or installation."""
from pathlib import Path
import sys

import pytest

from installer import bootstrap, package


def tree(root):
    for name in package.FIXED + ["app/__init__.py", "resources/sample_data/README.md"]:
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("LightEye", encoding="utf-8")
    (root / "installer/runtime-files.txt").write_text(
        "app/__init__.py\nresources/sample_data/README.md\n", encoding="utf-8")


def test_source_archive_without_git_skips_unrelated_files(tmp_path):
    root = tmp_path / "unpacked"
    tree(root)
    (root / "resources/unpublished.zmx").write_text("private", encoding="utf8")
    (root / "resources/settings.json").write_text("{}", encoding="utf8")
    (root / "app/environment.dll").touch()
    payload = tmp_path / "payload"
    package.stage_sources(root, payload)
    names = set(package.inventory(payload))
    assert names == set(package.FIXED + ["app/__init__.py", "resources/sample_data/README.md"])


@pytest.mark.parametrize("extra", ["app/../../outside.py", "resources/settings.json",
                                    "resources/provider_config.json", "app/Python.dll",
                                    "resources/user.key"])
def test_source_installer_rejects_unknown_binary_or_private_path(tmp_path, extra):
    tree(tmp_path)
    with (tmp_path / "installer/runtime-files.txt").open("a", encoding="utf8") as f:
        f.write(extra + "\n")
    with pytest.raises(ValueError, match="installer|private"):
        package.source_files(tmp_path)


def test_runtime_reuses_existing_python_without_changes(tmp_path, monkeypatch):
    base = Path(sys.executable)
    monkeypatch.setattr(bootstrap, "usable", lambda path: path == base)
    def fail(*a):
        pytest.fail("Unexpected request for installation")
    assert bootstrap.ensure_runtime(base, tmp_path, fail) == base
    assert not list(tmp_path.iterdir())


def test_runtime_respects_offline_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("LIGHTEYE_NO_DOWNLOAD", "1")
    monkeypatch.setattr(bootstrap, "usable", lambda path: False)
    def fail(*a):
        pytest.fail("Unexpected request for installation")
    assert bootstrap.ensure_runtime(Path(sys.executable), tmp_path, fail) is None
    assert not list(tmp_path.iterdir())


def test_runtime_requires_confirmation_before_installation(tmp_path, monkeypatch):
    monkeypatch.delenv("LIGHTEYE_NO_DOWNLOAD", raising=False)
    monkeypatch.setattr(bootstrap, "usable", lambda path: False)
    prompts = []
    assert bootstrap.ensure_runtime(Path(sys.executable), tmp_path, prompts.append) is None
    assert len(prompts) == 1 and prompts[0].parent == tmp_path
    assert not list(tmp_path.iterdir())


def test_runtime_files_present():
    root = Path(__file__).resolve().parents[1]
    paths = (root / "installer/runtime-files.txt").read_text("utf8").splitlines()
    assert "resources/sample_data/README.md" in paths
    assert "resources/sample_data/cooke_triplet/project.json" in paths
    assert len(paths) == len(set(paths))
    for name in paths + package.FIXED:
        assert (root / name).is_file(), name
    for name in ("app", "resources"):
        for py in (root / name).rglob("*.py"):
            assert py.relative_to(root).as_posix() in paths
