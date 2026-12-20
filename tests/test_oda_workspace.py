"""ODA 独立工作区初始化验收（本机环境测试；工作区不存在时跳过）。

验收项（与任务书 §七 对齐）：
1. 新工作区可通过原生 WorkspaceManager 打开；
2. workspace.json 可读且格式正确；
3. 新项目可创建/存在；
4. Agent Task Workspace 与 ODA Workspace 分离；
5. Gateway 任务 cwd 为绝对路径；
6. Skill 发现结果有真实记录；
7. 无历史 CLI 会话复用痕迹（skills list 不建会话——该证据在 rollout 侧，跳过自动断言）；
8. 原始资产哈希不变（抽查 ZMX）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from resources.copilot.core.oda_paths import COURSE_ROOT
WS = COURSE_ROOT / "ODA_Workspace"
PROBE = WS / "Projects" / "Initial_Design_Lab" / "AgentRuns" / "workspace_probe"

pytestmark = pytest.mark.skipif(not WS.exists(), reason="ODA_Workspace 未创建")


def test_workspace_json_readable_and_schema():
    meta = json.loads((WS / "workspace.json").read_text(encoding="utf-8"))
    assert meta["schema_version"] == 1
    assert meta["name"] == "ODA_Workspace"
    assert meta["current_project"] == "Initial_Design_Lab"
    assert meta["seed_samples"] is False


def test_workspace_dirs_complete():
    for d in ("Projects", "Designs", "Analyses", "References", "Iterations",
              "Reports", "Logs", "Cache"):
        assert (WS / d).is_dir(), d


def test_initial_project_structure():
    pdir = WS / "Projects" / "Initial_Design_Lab"
    assert (pdir / "project.json").exists()
    assert (pdir / "desktop.json").exists()
    for d in ("Designs", "Analyses", "Iterations", "Reports", "AgentRuns"):
        assert (pdir / d).is_dir(), d


def test_probe_task_dir_separated_and_manifest_intact():
    assert PROBE.is_dir()
    for d in ("input", "references", "output", "logs"):
        assert (PROBE / d).is_dir(), d
    assert (PROBE / "task.md").exists()
    m = json.loads((PROBE / "manifest.json").read_text(encoding="utf-8"))
    assert m["schema"] == "oda.workspace_probe/1"
    for f in m["files"]:
        p = PROBE / f["path"]
        assert p.exists(), f["path"]
        import hashlib
        assert hashlib.sha256(p.read_bytes()).hexdigest() == f["sha256"], f["path"]


def test_skill_probe_logs_recorded():
    probe_log = (PROBE / "logs" / "skills_probe.txt").read_text(encoding="utf-8")
    root_log = (PROBE / "logs" / "skills_project_root.txt").read_text(encoding="utf-8")
    assert "Available skills (29)" in probe_log
    assert "Available skills (30)" in root_log
    assert "anthropic-ui-skills" in root_log
    # 关键隔离事实：任务目录不继承父目录项目级 Skill
    assert "anthropic-ui-skills" not in probe_log


def test_workspace_manifest_hashes_match():
    mf = WS / "WORKSPACE_MANIFEST.json"
    if not mf.exists():
        pytest.skip("manifest 未生成")
    import hashlib
    m = json.loads(mf.read_text(encoding="utf-8"))
    for f in m["files"]:
        p = WS / f["path"]
        assert p.exists(), f["path"]
        assert hashlib.sha256(p.read_bytes()).hexdigest() == f["sha256"], f["path"]


def test_adopt_via_native_manager(tmp_path):
    from app.settings import SettingsStore
    from app.workspace import WorkspaceManager
    mgr = WorkspaceManager(SettingsStore(tmp_path / "ws.json"))
    ws = mgr.adopt_workspace(WS, import_samples=False)
    assert ws.path.resolve() == WS.resolve()
    # Do not write the shared ODA_Workspace; adoption itself must be non-mutating.
    assert mgr.current_project() is not None


def test_gateway_task_cwd_absolute_and_separated():
    runs = list((ROOT / "_work" / "p3_3" / "project" / "AgentRuns").glob("*/task.json"))
    if not runs:
        pytest.skip("无 P3-3 任务记录")
    data = json.loads(runs[0].read_text(encoding="utf-8"))
    wd = Path(data["working_directory"])
    assert wd.is_absolute()
    assert wd.parent.name == "AgentRuns"
    assert data["execution_level"] == "L0_READ_ONLY"


def test_original_assets_unchanged():
    import hashlib
    target = COURSE_ROOT / "microscope_100x/lenses/stage5_final.zmx"
    if not target.exists():
        pytest.skip("原始 ZMX 不在本机")
    assert hashlib.sha256(target.read_bytes()).hexdigest().startswith("16e09183a0b39ab9")
