"""Agent 运行器对话框（P3-1 最小接入）——不重做 UI，只提供任务控制能力。

能力：创建只读测试任务 / 启动 / 状态与实时日志 / 取消 / 产物清单 / 孤儿恢复。
"""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
    QPlainTextEdit, QVBoxLayout, QWidget, QMessageBox, QComboBox,
)

from ..agent_gateway import GatewayAgent, TaskRecorder, EXECUTION_MODES
from ..project_data import _read_json


class AgentRunsDialog(QDialog):
    def __init__(self, gateway: GatewayAgent, project, parent=None):
        super().__init__(parent)
        self.gateway = gateway
        self.project = project
        self.setWindowTitle("Agent 任务运行器（P3-1）")
        self.resize(980, 640)
        self._build()
        self._refresh()
        self.gateway.statusChanged.connect(self._on_status)
        self.gateway.logLine.connect(self._on_log)

    # ------------------------------------------------------------------ UI
    def _build(self):
        root = QVBoxLayout(self)

        top = QHBoxLayout()
        self.lbl_project = QLabel(f"项目：{self.project.name if self.project else '未选择'}")
        self.cmb_mode = QComboBox()
        # 由后端真实能力决定：当前 Gateway 仅允许 L0 plan
        self.cmb_mode.addItem("plan（L0 只读）", "plan")
        self.cmb_mode.setCurrentIndex(0)
        self.btn_start = QPushButton("创建并启动只读测试任务")
        self.btn_start.clicked.connect(self._start_probe_task)
        self.btn_cancel = QPushButton("取消选中任务")
        self.btn_cancel.clicked.connect(self._cancel_selected)
        self.btn_manifest = QPushButton("查看产物清单")
        self.btn_manifest.clicked.connect(self._show_manifest)
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.clicked.connect(self._refresh)
        for w in (self.lbl_project, QLabel("执行模式："), self.cmb_mode,
                  self.btn_start, self.btn_cancel, self.btn_manifest, self.btn_refresh):
            top.addWidget(w)
        top.addStretch(1)
        root.addLayout(top)

        mid = QHBoxLayout()
        self.list_runs = QListWidget()
        self.list_runs.currentRowChanged.connect(self._on_select)
        mid.addWidget(self.list_runs, 3)

        right = QVBoxLayout()
        self.txt_log = QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        self.txt_log.setFont(mono)
        right.addWidget(self.txt_log, 1)
        w = QWidget()
        w.setLayout(right)
        mid.addWidget(w, 7)
        root.addLayout(mid, 1)

        self.txt_detail = QPlainTextEdit()
        self.txt_detail.setReadOnly(True)
        self.txt_detail.setMaximumHeight(150)
        root.addWidget(self.txt_detail)

    # ------------------------------------------------------------- actions
    def _start_probe_task(self):
        if not self.project:
            QMessageBox.information(self, "Agent 任务", "请先选择项目。")
            return
        prompt = ("读取当前任务工作区的目录结构，检查允许访问的测试文件，"
                  "返回简短的 JSON 格式执行报告。不要创建、修改或删除任何文件，"
                  "不要启动 Zemax。")
        try:
            task = self.gateway.start_task(
                self.project.path, self.project.project_id, prompt,
                mode=str(self.cmb_mode.currentData() or "plan"), timeout_seconds=600)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "启动失败", str(exc))
            return
        self._refresh()
        QMessageBox.information(
            self, "任务已启动",
            f"task_id={task.task_id}\n模式={task.mode}\n目录={task.workspace.root}\n\n"
            "提示：--cwd 只是工作目录，不是文件系统安全沙箱。")

    def _cancel_selected(self):
        task_id = self._selected_task_id()
        if not task_id:
            return
        try:
            info = self.gateway.cancel_task(task_id)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "取消失败", str(exc))
            return
        self._append_detail(f"取消结果：{json.dumps(info, ensure_ascii=False)}")
        self._refresh()

    def _show_manifest(self):
        task_id = self._selected_task_id()
        if not task_id:
            return
        mf = self.project.path / "AgentRuns" / task_id / "manifest.json"
        if not mf.exists():
            QMessageBox.information(self, "产物清单", "该任务还没有 manifest.json。")
            return
        self.txt_detail.setPlainText(mf.read_text(encoding="utf-8"))

    def _refresh(self):
        self.list_runs.clear()
        runs = self.project.path / "AgentRuns" if self.project else None
        if not (runs and runs.exists()):
            return
        for d in sorted(runs.iterdir()):
            if not d.is_dir():
                continue
            data = TaskRecorder.load(d)
            if not data:
                continue
            mc = (data.get("model_check") or {}).get("status", "UNKNOWN")
            item = QListWidgetItem(
                f"{data['task_id']}  [{data['final_status']}]  "
                f"mode={data['execution_mode']}  exit={data.get('exit_code')}  "
                f"model={mc}")
            item.setData(Qt.ItemDataRole.UserRole, data["task_id"])
            self.list_runs.addItem(item)

    # ------------------------------------------------------------ internals
    def _selected_task_id(self) -> str:
        item = self.list_runs.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else ""

    def _on_select(self, _row):
        task_id = self._selected_task_id()
        if not task_id or not self.project:
            return
        d = self.project.path / "AgentRuns" / task_id
        log = d / "logs" / "stdout.log"
        if log.exists():
            self.txt_log.setPlainText(log.read_text(encoding="utf-8", errors="replace")[-20000:])
        data = TaskRecorder.load(d)
        if data:
            self.txt_detail.setPlainText(json.dumps(data, ensure_ascii=False, indent=1))

    def _on_status(self, task_id: str, status: str):
        self._append_detail(f"[{task_id}] 状态 → {status}")
        for i in range(self.list_runs.count()):
            if self.list_runs.item(i).data(Qt.ItemDataRole.UserRole) == task_id:
                self.list_runs.item(i).setText(
                    self.list_runs.item(i).text().split("  [")[0] + f"  [{status}]")

    def _on_log(self, task_id: str, stream: str, line: str):
        if self._selected_task_id() == task_id:
            self.txt_log.appendPlainText(f"[{stream}] {line}")

    def _append_detail(self, text: str):
        self.txt_detail.appendPlainText(text)
