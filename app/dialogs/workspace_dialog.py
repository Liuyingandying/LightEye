"""Workspace Manager: create, open, switch, list projects, import ZMX."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFileDialog, QFrame, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .. import config, theme
from ..settings import SettingsStore
from ..workspace import (
    Project, WorkspaceError, WorkspaceManager, format_updated, human_size,
)

log = logging.getLogger(__name__)

STATUS_LABEL = {
    "ready": ("就绪 · 可打开", "#33573F"),
    "empty": ("未采集", "#8A3324"),
    "imported": ("已导入 ZMX", "#6F4E16"),
    "analysis-only": ("仅分析数据", "#6F4E16"),
    "unknown": ("未知", "#625F59"),
}


class WorkspaceDialog(QDialog):
    def __init__(self, settings: SettingsStore, manager: WorkspaceManager, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.manager = manager
        self.changed = False
        self.setWindowTitle("工作区管理器 — 光眼 · LightEye")
        self.setModal(True)
        self.resize(1080, 720)
        self.setMinimumSize(900, 620)
        self.setStyleSheet(theme.qss(theme.resolve_theme(settings.get("general.theme", "light"))))
        self._build()
        self._refresh()

    # ------------------------------------------------------------------ #
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 16)
        root.setSpacing(14)

        head = QHBoxLayout()
        title_box = QVBoxLayout()
        k = QLabel("WORKSPACE MANAGER")
        k.setObjectName("kicker")
        t = QLabel("工作区管理器")
        t.setObjectName("title")
        s = QLabel("工作区是项目、设计、分析、参考与迭代记录的隔离边界。切换时会明确显示目标路径。")
        s.setObjectName("subtitle")
        s.setWordWrap(True)
        title_box.addWidget(k)
        title_box.addWidget(t)
        title_box.addWidget(s)
        head.addLayout(title_box, 1)
        close = QPushButton("关闭")
        close.clicked.connect(self.reject)
        head.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(16)
        # left: current + recent
        left = QVBoxLayout()
        left.setSpacing(12)
        self.current_card = QFrame()
        self.current_card.setObjectName("card")
        cl = QVBoxLayout(self.current_card)
        cl.setContentsMargins(18, 16, 18, 16)
        cl.setSpacing(4)
        self.ws_name = QLabel("—")
        self.ws_name.setObjectName("sectionTitle")
        self.ws_path = QLabel("—")
        self.ws_path.setObjectName("hint")
        self.ws_path.setWordWrap(True)
        self.ws_stats = QLabel("—")
        self.ws_stats.setObjectName("hint")
        cl.addWidget(self.ws_name)
        cl.addWidget(self.ws_path)
        cl.addWidget(self.ws_stats)
        browse_ws = QPushButton("在资源管理器中打开工作区")
        browse_ws.setMaximumWidth(240)
        browse_ws.clicked.connect(self._open_workspace_folder)
        cl.addWidget(browse_ws, 0, Qt.AlignmentFlag.AlignLeft)
        left.addWidget(self.current_card)

        recent_box = QFrame()
        recent_box.setObjectName("card")
        rb = QVBoxLayout(recent_box)
        rb.setContentsMargins(18, 16, 18, 16)
        rb.setSpacing(8)
        rb.addWidget(QLabel("最近使用"))
        self.recent = QListWidget()
        self.recent.setMinimumHeight(180)
        self.recent.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.recent.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.recent.itemDoubleClicked.connect(lambda _: self._switch_selected_recent())
        rb.addWidget(self.recent)
        row = QHBoxLayout()
        sw = QPushButton("切换到所选")
        sw.clicked.connect(self._switch_selected_recent)
        rm = QPushButton("从列表移除")
        rm.clicked.connect(self._remove_recent)
        row.addWidget(sw)
        row.addWidget(rm)
        rb.addLayout(row)
        left.addWidget(recent_box, 1)

        new_row = QHBoxLayout()
        new_ws = QPushButton("新建工作区…")
        new_ws.clicked.connect(self._new_workspace)
        open_ws = QPushButton("打开其他工作区…")
        open_ws.clicked.connect(self._open_workspace)
        new_row.addWidget(new_ws)
        new_row.addWidget(open_ws)
        left.addLayout(new_row)
        body.addLayout(left, 0)

        # right: projects
        right = QVBoxLayout()
        right.setSpacing(10)
        prow = QHBoxLayout()
        ptitle = QLabel("项目")
        ptitle.setObjectName("sectionTitle")
        self.project_count = QLabel("")
        self.project_count.setObjectName("hint")
        prow.addWidget(ptitle)
        prow.addWidget(self.project_count)
        prow.addStretch(1)
        refresh = QPushButton("刷新")
        refresh.clicked.connect(self._refresh)
        prow.addWidget(refresh)
        right.addLayout(prow)

        hint = QLabel("仅“就绪 · 可打开”的项目绑定了五页分析数据。其他项目已建立隔离目录，"
                      "但尚未采集分析结果——打开时会显示项目占位页，不会显示其他项目的数据。")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        right.addWidget(hint)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["项目", "类型", "状态", "最近更新", "目录"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setStretchLastSection(True)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.setColumnWidth(0, 210)
        self.table.setColumnWidth(1, 100)
        self.table.setColumnWidth(2, 110)
        self.table.setColumnWidth(3, 130)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.itemDoubleClicked.connect(lambda _: self._activate_selected())
        right.addWidget(self.table, 1)

        arow = QHBoxLayout()
        self.btn_new_project = QPushButton("新建项目…")
        self.btn_new_project.clicked.connect(self._new_project)
        self.btn_open_zmx = QPushButton("打开 ZMX 工程…")
        self.btn_open_zmx.clicked.connect(self._open_zmx)
        self.btn_activate = QPushButton("激活项目")
        self.btn_activate.setProperty("variant", "primary")
        self.btn_activate.clicked.connect(self._activate_selected)
        self.btn_folder = QPushButton("打开项目目录")
        self.btn_folder.clicked.connect(self._open_project_folder)
        arow.addWidget(self.btn_new_project)
        arow.addWidget(self.btn_open_zmx)
        arow.addStretch(1)
        arow.addWidget(self.btn_folder)
        arow.addWidget(self.btn_activate)
        right.addLayout(arow)
        body.addLayout(right, 1)
        root.addLayout(body, 1)

        self.status = QLabel("")
        self.status.setObjectName("hint")
        root.addWidget(self.status)

    # ------------------------------------------------------------------ #
    def _refresh(self):
        ws = self.manager.workspace
        if ws:
            self.ws_name.setText(ws.name)
            self.ws_path.setText(str(ws.path))
            self.ws_stats.setText(f"{len(ws.projects)} 个项目 · {human_size(self.manager.workspace_size())}")
        else:
            self.ws_name.setText("未打开工作区")
            self.ws_path.setText("—")
            self.ws_stats.setText("—")
        self.recent.clear()
        for p in self.manager.recent_workspaces():
            item = QListWidgetItem(str(p))
            item.setData(Qt.ItemDataRole.UserRole, str(p))
            self.recent.addItem(item)
        self._fill_table()
        self._update_buttons()

    def _fill_table(self):
        ws = self.manager.workspace
        projects = ws.projects if ws else []
        self.table.setRowCount(len(projects))
        for row, p in enumerate(projects):
            name = QTableWidgetItem(p.name)
            name.setData(Qt.ItemDataRole.UserRole, p.project_id)
            kind = QTableWidgetItem(p.kind)
            label, color = STATUS_LABEL.get(p.status, STATUS_LABEL["unknown"])
            status = QTableWidgetItem(label)
            status.setForeground(QColor(color))
            updated = QTableWidgetItem(format_updated(p.updated_at))
            try:
                rel = str(p.path.relative_to(ws.path)) if ws else str(p.path)
            except Exception:
                rel = p.path.name
            path = QTableWidgetItem(rel)
            path.setToolTip(str(p.path))
            for col, item in enumerate([name, kind, status, updated, path]):
                self.table.setItem(row, col, item)
        self.project_count.setText(f"· {len(projects)} 个")

    def _selected_project(self) -> Project | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        if not item:
            return None
        pid = item.data(Qt.ItemDataRole.UserRole)
        ws = self.manager.workspace
        if not ws:
            return None
        return next((p for p in ws.projects if p.project_id == pid), None)

    def _update_buttons(self):
        p = self._selected_project()
        self.btn_activate.setEnabled(bool(p))
        self.btn_folder.setEnabled(bool(p))

    # ------------------------------------------------------------------ #
    def _new_workspace(self):
        parent = QFileDialog.getExistingDirectory(
            self, "选择工作区父目录",
            self.settings.get("workspace.default_parent", str(config.WORKSPACES_DIR))
        )
        if not parent:
            return
        name, ok = QInputDialog.getText(self, "新建工作区", "工作区名称：")
        if not ok or not name.strip():
            return
        seed = QMessageBox.question(
            self, "示例工程",
            "是否将示例 Cooke Triplet 与 Microscope 工程复制到新工作区？\n\n"
            "选择“否”可得到一个完全空的工作区；之后仍可通过“打开 ZMX 工程”导入。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        ) == QMessageBox.StandardButton.Yes
        try:
            ws = self.manager.create_workspace(Path(parent), name.strip(), switch=True, import_samples=seed)
        except Exception as exc:
            QMessageBox.warning(self, "新建工作区失败", str(exc))
            return
        self.settings.add_recent_workspace(ws.path)
        self.status.setText(f"已创建工作区并切换：{ws.path}")
        self.changed = True
        self.accept()

    def _open_workspace(self):
        path = QFileDialog.getExistingDirectory(self, "打开工作区目录",
                                                self.settings.get("workspace.default_parent", ""))
        if not path:
            return
        p = Path(path)
        if not (p / "workspace.json").exists():
            answer = QMessageBox.question(
                self, "初始化工作区",
                f"该目录还没有 workspace.json：\n{p}\n\n是否将其初始化为 光眼 · LightEye 工作区？\n"
                "已存在的文件不会被删除。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        answer = QMessageBox.question(
            self, "切换工作区",
            f"将切换到：\n{p}\n\n不同工作区的项目、分析结果和历史记录相互隔离。\n继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            ws = self.manager.adopt_workspace(p, import_samples=False)
            self.settings.add_recent_workspace(ws.path)
        except Exception as exc:
            QMessageBox.warning(self, "切换工作区失败", str(exc))
            return
        self.status.setText(f"已切换工作区：{ws.path}")
        self.changed = True
        self.accept()

    def _switch_selected_recent(self):
        item = self.recent.currentItem()
        if not item:
            return
        path = Path(item.data(Qt.ItemDataRole.UserRole) or item.text())
        answer = QMessageBox.question(
            self, "切换工作区",
            f"将切换到：\n{path}\n\n不同工作区的项目、分析结果和历史记录相互隔离。\n继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            ws = self.manager.switch(path)
            self.settings.add_recent_workspace(ws.path)
        except Exception as exc:
            QMessageBox.warning(self, "切换失败", str(exc))
            return
        self.status.setText(f"已切换工作区：{ws.path}")
        self.changed = True
        self.accept()

    def _remove_recent(self):
        item = self.recent.currentItem()
        if not item:
            return
        path = item.data(Qt.ItemDataRole.UserRole) or item.text()
        self.manager.remove_recent(path)
        self._refresh()

    def _new_project(self):
        name, ok = QInputDialog.getText(self, "新建项目", "项目名称：")
        if not ok or not name.strip():
            return
        try:
            p = self.manager.create_project(name.strip())
        except Exception as exc:
            QMessageBox.warning(self, "新建项目失败", str(exc))
            return
        self.status.setText(f"已创建项目：{p.path}")
        self.changed = True
        self.accept()

    def _open_zmx(self):
        path, _ = QFileDialog.getOpenFileName(self, "打开 ZMX 工程", "", "Zemax 工程 (*.zmx)")
        if not path:
            return
        try:
            p = self.manager.import_zmx(Path(path))
        except Exception as exc:
            QMessageBox.warning(self, "导入 ZMX 失败", str(exc))
            return
        self.status.setText(f"已导入 ZMX 并创建项目：{p.path}")
        self.changed = True
        self.accept()

    def _activate_selected(self):
        p = self._selected_project()
        if not p:
            return
        try:
            self.manager.set_current_project(p.project_id)
        except Exception as exc:
            QMessageBox.warning(self, "激活项目失败", str(exc))
            return
        self.changed = True
        self.accept()

    def _open_project_folder(self):
        p = self._selected_project()
        if not p:
            return
        try:
            os.startfile(str(p.path))  # type: ignore[attr-defined]
        except Exception as exc:
            QMessageBox.warning(self, "打开目录失败", str(exc))

    def _open_workspace_folder(self):
        if self.manager.workspace:
            try:
                os.startfile(str(self.manager.workspace.path))  # type: ignore[attr-defined]
            except Exception as exc:
                QMessageBox.warning(self, "打开目录失败", str(exc))
