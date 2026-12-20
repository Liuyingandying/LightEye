"""Background task viewer."""
from __future__ import annotations

import time

from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout,
)

from .. import theme
from ..status import TaskManager


class TasksDialog(QDialog):
    def __init__(self, tasks: TaskManager, parent=None, theme_name: str = "light"):
        super().__init__(parent)
        self.tasks = tasks
        self.setWindowTitle("后台任务 — 光眼 · LightEye")
        self.resize(760, 460)
        self.setStyleSheet(theme.qss(theme_name))
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 16)
        root.setSpacing(10)
        k = QLabel("BACKGROUND TASKS")
        k.setObjectName("kicker")
        t = QLabel("后台任务")
        t.setObjectName("title")
        s = QLabel("进度来自真实任务事件；没有真实进度时显示“运行中”，不伪造百分比。")
        s.setObjectName("hint")
        root.addWidget(k)
        root.addWidget(t)
        root.addWidget(s)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["任务", "状态", "进度", "消息"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 220)
        self.table.setColumnWidth(1, 100)
        self.table.setColumnWidth(2, 80)
        root.addWidget(self.table, 1)

        row = QHBoxLayout()
        self.foot = QLabel("")
        self.foot.setObjectName("hint")
        row.addWidget(self.foot, 1)
        refresh = QPushButton("刷新")
        refresh.clicked.connect(self.refresh)
        close = QPushButton("关闭")
        close.setProperty("variant", "primary")
        close.clicked.connect(self.accept)
        row.addWidget(refresh)
        row.addWidget(close)
        root.addLayout(row)
        self.tasks.changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        items = sorted(self.tasks.tasks.values(), key=lambda t: t.get("started_at", 0), reverse=True)
        self.table.setRowCount(len(items))
        for row, t in enumerate(items):
            self.table.setItem(row, 0, QTableWidgetItem(t.get("name", "")))
            self.table.setItem(row, 1, QTableWidgetItem({"running": "运行中", "done": "完成", "failed": "失败"}.get(t.get("status"), t.get("status", ""))))
            self.table.setItem(row, 2, QTableWidgetItem(f"{t.get('progress', 0)}%"))
            self.table.setItem(row, 3, QTableWidgetItem(t.get("message", "")))
        self.foot.setText(f"{len(items)} 个任务 · 当前 {self.tasks.active().get('name') if self.tasks.active() else '空闲'}")
