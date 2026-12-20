# -*- coding: utf-8 -*-
"""P3-4 真实验收：桌面窗口（offscreen）→ 一键 Zemax 采集 → Bundle 自动生成。

约束：
* 1 次真实 Zemax 采集；0 次模型调用（复用 P3-3 Agent 记录）；
* 原始 ZMX 只读（复制到 ODA_Workspace 项目 Designs/，哈希记录）；
* 不使用用户默认工作区（用 ODA_Workspace/Initial_Design_Lab）。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from app import analysis_bundle as AB  # noqa: E402
from app.settings import SettingsStore  # noqa: E402
from app.status import StatusService, TaskManager  # noqa: E402
from app.window import MainWindow  # noqa: E402
from app.workspace import WorkspaceManager  # noqa: E402

WORK = REPO / "_work" / "p3_4"
WS = (Path(__file__).resolve().parents[3] / "ODA_Workspace")
ORIGINAL = (Path(__file__).resolve().parents[3] / "microscope_100x/lenses/stage5_final.zmx")
AGENT_RAW = REPO / "_work" / "p3_3" / "agent_analysis_raw.json"


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    # 对话框不阻塞 offscreen 验收
    QMessageBox.information = staticmethod(lambda *a, **k: None)
    QMessageBox.warning = staticmethod(lambda *a, **k: None)
    QMessageBox.critical = staticmethod(lambda *a, **k: None)

    original_sha = sha(ORIGINAL)
    settings = SettingsStore(WORK / "settings.json")
    workspace = WorkspaceManager(settings)
    ws = workspace.adopt_workspace(WS, import_samples=False)
    workspace.set_current_project("Initial_Design_Lab")
    project = workspace.current_project()
    assert project is not None

    # 1) 复制原始 ZMX 到项目 Designs/（只读源，副本独立）
    designs = project.path / "Designs"
    designs.mkdir(parents=True, exist_ok=True)
    fixture = designs / "stage5_final.zmx"
    shutil.copy2(ORIGINAL, fixture)
    fixture_sha = sha(fixture)
    assert fixture_sha == original_sha, "副本与原始哈希不一致"

    # 2) 归档 P3-3 Agent 记录（按源哈希配对；0 次模型调用）
    raw = json.loads(AGENT_RAW.read_text(encoding="utf-8"))
    AB.archive_agent_analysis(project.path, raw, original_sha)

    # 3) 真实窗口 + 一键采集
    tasks = TaskManager()
    status = StatusService(settings, workspace, tasks)
    win = MainWindow(settings, workspace, status, tasks, "Microsoft YaHei UI")
    win.show()
    app.processEvents()
    states = []
    win.acquisition.stateChanged.connect(lambda s, d: states.append({"state": s, "detail": d[:200]}))
    t0 = time.time()
    win.run_ingest()          # UI 同一路径
    deadline = time.time() + 900
    while time.time() < deadline and win.acquisition.state not in (
            "SUCCEEDED", "FAILED", "CANCELLED", "TIMED_OUT"):
        app.processEvents()
        time.sleep(0.2)
    app.processEvents()
    elapsed = time.time() - t0

    out = {
        "original_sha256": original_sha,
        "fixture_sha256": fixture_sha,
        "original_unchanged": sha(ORIGINAL) == original_sha,
        "final_state": win.acquisition.state,
        "states": states,
        "elapsed_s": round(elapsed, 1),
        "bundle": "",
        "bundle_status": "",
        "screenshot": "",
    }
    bundles = AB.load_bundles(project.path)
    if bundles:
        latest = sorted(bundles, key=lambda b: b.get("acquisition_timestamp", ""))[-1]
        out["bundle"] = latest.get("case_id", "")
        out["bundle_status"] = latest.get("status", "")
        out["bundle_sha256"] = latest.get("bundle_sha256", "")
        out["bundle_source_matches"] = latest.get("source_zmx_sha256") == original_sha

    # 4) 截图（analysis 页，含 Bundle 段）
    win._navigate("analysis")
    for _ in range(30):
        app.processEvents()
        time.sleep(0.1)
    shot = WORK / "p3_4_analysis.png"
    win.grab().save(str(shot))
    out["screenshot"] = str(shot)
    (WORK / "acceptance.json").write_text(json.dumps(out, ensure_ascii=False, indent=1),
                                          encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    win.close()
    return 0 if out["final_state"] == "SUCCEEDED" else 1


if __name__ == "__main__":
    sys.exit(main())
