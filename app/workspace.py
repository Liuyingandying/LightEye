"""Workspace and project management with strict per-workspace isolation."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from . import config
from .settings import SettingsStore

log = logging.getLogger(__name__)

WORKSPACE_DIRS = ["Projects", "Designs", "Analyses", "References", "Iterations", "Reports", "Logs", "Cache"]
PROJECT_DIRS = ["Designs", "Analyses", "References", "Iterations", "Reports"]


class WorkspaceError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _json_read(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _json_write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _slug(text: str) -> str:
    text = (text or "").strip()
    text = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", text, flags=re.UNICODE).strip("-")
    text = re.sub(r"-{2,}", "-", text)
    return text[:48] or "project"


def _scan_versions(pdir: Path) -> list[dict]:
    """Real version index for a project: analyses/<id> and legacy versions/<id>."""
    out: list[dict] = []
    seen: set[str] = set()
    for sub in ("analyses", "versions"):
        base = pdir / sub
        if not base.exists():
            continue
        for child in sorted(base.iterdir()):
            if not child.is_dir() or child.name in seen:
                continue
            if not (child / "metrics.json").exists():
                continue
            seen.add(child.name)
            pj = _json_read(pdir / "project.json", {}) or {}
            meta = next((v for v in pj.get("versions", []) if v.get("version_id") == child.name), {}) or {}
            out.append({
                "version_id": child.name,
                "label": meta.get("label") or child.name,
                "created_at": meta.get("created_at") or "",
                "sha256": meta.get("sha256") or "",
                "path": str(child),
                "dir": str(child),
            })
    out.sort(key=lambda v: v["created_at"] or v["version_id"])
    return out


def _safe_folder_name(text: str) -> str:
    text = (text or "").strip()
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "", text).strip(" .")
    return text or "Workspace"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class Project:
    project_id: str
    name: str
    kind: str
    path: Path
    status: str = "unknown"
    data_bundle: str | None = None
    updated_at: str = ""
    version_label: str = ""
    source_zmx: str = ""
    sha256: str = ""
    versions: list = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    @property
    def is_ready(self) -> bool:
        return bool(self.versions)

    @property
    def meta_line(self) -> str:
        if self.version_label:
            return f"{self.kind} · {self.version_label}"
        return self.kind or "光学设计项目"

    @property
    def latest_version(self) -> dict | None:
        return self.versions[-1] if self.versions else None


@dataclass
class Workspace:
    path: Path
    name: str
    meta: dict
    projects: list[Project] = field(default_factory=list)

    @property
    def current_project_id(self) -> str:
        return self.meta.get("current_project") or ""

    @property
    def current_project(self) -> Project | None:
        for p in self.projects:
            if p.project_id == self.current_project_id:
                return p
        return self.projects[0] if self.projects else None


class WorkspaceManager:
    def __init__(self, settings: SettingsStore):
        self.settings = settings
        self.workspace: Workspace | None = None

    # ------------------------------------------------------------------ #
    def bootstrap(self) -> Workspace:
        """Open the configured workspace, creating the default one on first run."""
        current = config.migrated_path(self.settings.get("workspace.current") or config.DEFAULT_WORKSPACE)
        if not current.exists():
            if current.resolve() == config.DEFAULT_WORKSPACE.resolve() or not self.settings.get("workspace.current"):
                self.create_workspace(current.parent, current.name, switch=True)
                return self.workspace  # type: ignore[return-value]
            # The configured workspace was moved/deleted: recover to the default.
            current = config.DEFAULT_WORKSPACE
        if not (current / "workspace.json").exists():
            self._init_existing(current, import_samples=True)
        self.switch(current, save_recent=False)
        if self.workspace:
            self.settings.add_recent_workspace(self.workspace.path)
        if self.workspace and not self.workspace.projects and self.workspace.meta.get("seed_samples", True):
            self._import_samples_into(self.workspace.path)
            self.workspace = self.switch(current, save_recent=False)
        if self.workspace and not self.workspace.current_project_id:
            ready = next((p for p in self.workspace.projects if p.is_ready), None)
            if ready:
                self.set_current_project(ready.project_id)
        return self.workspace  # type: ignore[return-value]

    def create_workspace(self, parent: Path | str, name: str, switch: bool = True,
                         import_samples: bool = True) -> Workspace:
        parent = config.migrated_path(parent)
        folder = _safe_folder_name(name)
        path = parent / folder
        if path.exists() and any(path.iterdir()):
            raise WorkspaceError(f"目标目录已存在且非空：{path}")
        path.mkdir(parents=True, exist_ok=True)
        for d in WORKSPACE_DIRS:
            (path / d).mkdir(exist_ok=True)
        meta = {
            "schema_version": 1,
            "workspace_id": _slug(folder),
            "name": folder,
            "created_at": _now(),
            "app_version": config.APP_VERSION,
            "current_project": "",
            "seed_samples": bool(import_samples),
        }
        _json_write(path / "workspace.json", meta)
        if import_samples:
            self._import_samples_into(path)
        ws = Workspace(path=path, name=folder, meta=meta, projects=self._scan_projects(path))
        if switch:
            self.workspace = ws
            self.settings.set("workspace.current", str(path))
            self.settings.add_recent_workspace(path)
        return ws

    def _init_existing(self, path: Path, import_samples: bool = False) -> Workspace:
        for d in WORKSPACE_DIRS:
            (path / d).mkdir(exist_ok=True)
        meta = {
            "schema_version": 1,
            "workspace_id": _slug(path.name),
            "name": path.name,
            "created_at": _now(),
            "app_version": config.APP_VERSION,
            "current_project": "",
            "seed_samples": bool(import_samples),
        }
        _json_write(path / "workspace.json", meta)
        if import_samples:
            self._import_samples_into(path)
        return Workspace(path=path, name=path.name, meta=meta, projects=self._scan_projects(path))

    def adopt_workspace(self, path: Path | str, import_samples: bool = False) -> Workspace:
        path = config.migrated_path(path)
        if not path.exists() or not path.is_dir():
            raise WorkspaceError(f"目录不存在：{path}")
        if not (path / "workspace.json").exists():
            self._init_existing(path, import_samples=import_samples)
        return self.switch(path)

    def switch(self, path: Path | str, save_recent: bool = True) -> Workspace:
        path = config.migrated_path(path)
        if not path.exists() or not path.is_dir():
            raise WorkspaceError(f"工作区不存在：{path}")
        if not (path / "workspace.json").exists():
            raise WorkspaceError(f"该目录不是有效工作区（缺少 workspace.json）：{path}")
        meta = _json_read(path / "workspace.json", {})
        if not isinstance(meta, dict):
            raise WorkspaceError(f"workspace.json 格式错误：{path}")
        ws = Workspace(path=path, name=meta.get("name") or path.name, meta=meta,
                       projects=self._scan_projects(path))
        self.workspace = ws
        self.settings.set("workspace.current", str(path))
        if save_recent:
            self.settings.add_recent_workspace(path)
        return ws

    # ------------------------------------------------------------------ #
    def _scan_projects(self, workspace_path: Path) -> list[Project]:
        projects_dir = workspace_path / "Projects"
        projects: list[Project] = []
        if not projects_dir.exists():
            return projects
        for pdir in sorted(projects_dir.iterdir()):
            if not pdir.is_dir():
                continue
            project_json = _json_read(pdir / "project.json", {}) or {}
            desktop = _json_read(pdir / "desktop.json", {}) or {}
            config.migrate_path_fields(desktop, "source_zmx")
            versions = project_json.get("versions") or []
            latest = versions[-1] if versions else {}
            name = desktop.get("name") or project_json.get("title") or pdir.name
            kind = desktop.get("kind") or project_json.get("kind") or "光学设计项目"
            status = desktop.get("status") or project_json.get("status") or "unknown"
            data_bundle = desktop.get("data_bundle")
            updated = (
                project_json.get("updated_at")
                or desktop.get("imported_at")
                or latest.get("created_at")
                or ""
            )
            version_label = latest.get("label") or desktop.get("version_label") or ""
            versions = _scan_versions(pdir)
            if versions:
                status = "ready"
                version_label = versions[-1]["label"]
                updated = versions[-1]["created_at"] or updated
            projects.append(
                Project(
                    project_id=project_json.get("project_id") or pdir.name,
                    name=name,
                    kind=kind,
                    path=pdir,
                    status=status,
                    data_bundle=data_bundle,
                    updated_at=updated,
                    version_label=version_label,
                    source_zmx=desktop.get("source_zmx") or "",
                    sha256=desktop.get("sha256") or latest.get("sha256") or "",
                    versions=versions,
                    extra=desktop,
                )
            )
        projects.sort(key=lambda p: (not p.is_ready, p.name.lower()))
        return projects

    def refresh(self) -> Workspace:
        if not self.workspace:
            return self.bootstrap()
        self.workspace = self.switch(self.workspace.path, save_recent=False)
        return self.workspace

    # ------------------------------------------------------------------ #
    def _import_samples_into(self, workspace_path: Path) -> None:
        source = config.sample_source()
        if not source.exists():
            log.warning("Sample data directory not found: %s", source)
            return
        for sample_id, meta in config.SAMPLE_PROJECTS.items():
            src = source / sample_id
            if not src.exists():
                continue
            dest = workspace_path / "Projects" / sample_id
            if dest.exists():
                continue
            try:
                shutil.copytree(src, dest)
                _json_write(dest / "desktop.json", {
                    "name": meta["name"],
                    "kind": meta["kind"],
                    "data_bundle": meta["data_bundle"],
                    "status": meta["status"],
                    "imported_at": _now(),
                    "source": "bundled sample",
                })
            except Exception:
                log.exception("Failed to import sample project %s", sample_id)

    def import_samples(self) -> None:
        if not self.workspace:
            return
        self._import_samples_into(self.workspace.path)
        self.refresh()

    # ------------------------------------------------------------------ #
    def create_project(self, name: str, kind: str = "成像物镜") -> Project:
        if not self.workspace:
            raise WorkspaceError("尚未打开工作区")
        ws = self.workspace.path
        base_id = _slug(name)
        project_id = base_id
        n = 2
        while (ws / "Projects" / project_id).exists():
            project_id = f"{base_id}-{n}"
            n += 1
        pdir = ws / "Projects" / project_id
        for d in PROJECT_DIRS:
            (pdir / d).mkdir(parents=True, exist_ok=True)
        _json_write(pdir / "project.json", {
            "project_id": project_id,
            "title": name,
            "created_at": _now(),
            "updated_at": _now(),
            "status": "empty",
            "versions": [],
        })
        _json_write(pdir / "desktop.json", {
            "name": name,
            "kind": kind,
            "data_bundle": None,
            "status": "empty",
            "created_at": _now(),
        })
        self.set_current_project(project_id)
        self.refresh()
        return next(p for p in self.workspace.projects if p.project_id == project_id)

    def import_zmx(self, zmx_path: Path | str, name: str | None = None) -> Project:
        if not self.workspace:
            raise WorkspaceError("尚未打开工作区")
        src = Path(zmx_path)
        if not src.exists() or src.suffix.lower() != ".zmx":
            raise WorkspaceError(f"请选择有效的 ZMX 文件：{src}")
        project = self.create_project(name or src.stem, kind="导入的 ZMX 工程")
        designs = project.path / "Designs"
        designs.mkdir(parents=True, exist_ok=True)
        dest = designs / src.name
        shutil.copy2(src, dest)
        desktop = _json_read(project.path / "desktop.json", {}) or {}
        desktop.update({
            "source_zmx": str(dest),
            "sha256": sha256_file(dest),
            "status": "imported",
            "imported_at": _now(),
        })
        _json_write(project.path / "desktop.json", desktop)
        self.refresh()
        return next(p for p in self.workspace.projects if p.project_id == project.project_id)

    def set_current_project(self, project_id: str) -> None:
        if not self.workspace:
            raise WorkspaceError("尚未打开工作区")
        if not (self.workspace.path / "Projects" / project_id).exists():
            raise WorkspaceError(f"项目不存在：{project_id}")
        meta = dict(self.workspace.meta)
        meta["current_project"] = project_id
        _json_write(self.workspace.path / "workspace.json", meta)
        self.workspace.meta = meta
        # Project metadata is already in memory; avoid a synchronous full
        # workspace rescan on every project switch. Only scan when the target
        # project is unknown to the cached project list.
        if not any(p.project_id == project_id for p in self.workspace.projects):
            self.workspace.projects = self._scan_projects(self.workspace.path)

    def current_project(self) -> Project | None:
        return self.workspace.current_project if self.workspace else None

    def adopt_copilot_output(self, project_id: str, version_id: str, source_dir: Path) -> Project:
        """Copy a finished Copilot ingest output into the workspace project."""
        if not self.workspace:
            raise WorkspaceError("尚未打开工作区")
        pdir = self.workspace.path / "Projects" / project_id
        if not pdir.exists():
            raise WorkspaceError(f"项目不存在：{project_id}")
        dst = pdir / "analyses" / version_id
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(source_dir, dst)
        desktop = _json_read(pdir / "desktop.json", {}) or {}
        desktop.update({
            "status": "ready",
            "data_bundle": f"copilot:{version_id}",
            "version_label": version_id,
            "updated_at": _now(),
        })
        _json_write(pdir / "desktop.json", desktop)
        self.refresh()
        return next(p for p in self.workspace.projects if p.project_id == project_id)

    def switch_to_sample(self) -> Project | None:
        if not self.workspace:
            return None
        sample = next((p for p in self.workspace.projects if p.data_bundle == "sample:cooke"), None)
        if sample:
            self.set_current_project(sample.project_id)
        return sample

    # ------------------------------------------------------------------ #
    def workspace_size(self) -> int:
        if not self.workspace:
            return 0
        total = 0
        for root, _dirs, files in os.walk(self.workspace.path):
            for f in files:
                try:
                    total += (Path(root) / f).stat().st_size
                except OSError:
                    pass
        return total

    def recent_workspaces(self) -> list[Path]:
        out = []
        for raw in self.settings.get("workspace.recent", []):
            p = Path(raw)
            if p.exists() and (p / "workspace.json").exists():
                out.append(p)
        return out

    def remove_recent(self, path: Path | str) -> None:
        self.settings.remove_recent_workspace(path)

    def safe_project_path(self, project: Project) -> Path:
        if not self.workspace:
            raise WorkspaceError("尚未打开工作区")
        p = project.path.resolve()
        root = self.workspace.path.resolve()
        if not str(p).lower().startswith(str(root).lower()):
            raise WorkspaceError("项目路径不在当前工作区内")
        return p

    def open_in_explorer(self, path: Path | str) -> None:
        p = Path(path)
        if not p.exists():
            raise WorkspaceError(f"路径不存在：{p}")
        os.startfile(str(p))  # type: ignore[attr-defined]


def human_size(num: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024 or unit == "TB":
            return f"{num:.1f} {unit}" if unit != "B" else f"{num} B"
        num /= 1024
    return f"{num:.1f} TB"


def format_updated(raw: str) -> str:
    if not raw:
        return "—"
    return raw.replace("T", " ")[:16]
