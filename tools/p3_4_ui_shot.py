# -*- coding: utf-8 -*-
"""P3-4 UI 截图（真实窗口，不触发采集）：打开 ODA_Workspace → 分析页 → 截图。"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from app.settings import SettingsStore  # noqa: E402
from app.status import StatusService, TaskManager  # noqa: E402
from app.window import MainWindow  # noqa: E402
from app.workspace import WorkspaceManager  # noqa: E402

WORK = REPO / "_work" / "p3_4"
WS = (Path(__file__).resolve().parents[3] / "ODA_Workspace")


def main() -> int:
    app = QApplication.instance() or QApplication([])
    QMessageBox.information = staticmethod(lambda *a, **k: None)
    QMessageBox.warning = staticmethod(lambda *a, **k: None)
    settings = SettingsStore(WORK / "settings.json")
    workspace = WorkspaceManager(settings)
    workspace.adopt_workspace(WS, import_samples=False)
    workspace.set_current_project("Initial_Design_Lab")
    tasks = TaskManager()
    status = StatusService(settings, workspace, tasks)
    win = MainWindow(settings, workspace, status, tasks, "Microsoft YaHei UI")
    win.resize(1440, 960)
    win.show()
    deadline = time.time() + 20
    while time.time() < deadline and not win._web_ready:
        app.processEvents()
        time.sleep(0.1)
    # 等首屏渲染 + 切到 analysis
    for _ in range(40):
        app.processEvents()
        time.sleep(0.1)
    win._navigate("analysis")
    for _ in range(40):
        app.processEvents()
        time.sleep(0.1)
    shot = WORK / "p3_4_analysis_real.png"
    win.grab().save(str(shot))
    # 滚到 Bundle 段并核验卡片数量
    js = """(() => { const cards = document.querySelectorAll('.bundle-card');
        if (cards.length) cards[cards.length-1].scrollIntoView({block:'start'});
        else window.scrollTo(0, document.body.scrollHeight);
        return cards.length; })()"""
    box = {}
    win._web.page().runJavaScript(js, lambda v: box.update(count=v))
    for _ in range(20):
        app.processEvents(); time.sleep(0.1)
    shot2 = WORK / "p3_4_bundle_real.png"
    win.grab().save(str(shot2))
    print("bundle cards:", box.get("count"), "| shot:", shot2)
    print("bundles in payload:", len((win._payload or {}).get("analysis_bundles") or []))
    win.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
