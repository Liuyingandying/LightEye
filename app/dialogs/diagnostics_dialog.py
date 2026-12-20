"""Diagnostics dialog with redacted runtime status and export."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QVBoxLayout,
)

from .. import config, theme
from ..status import StatusService

log = logging.getLogger(__name__)


class DiagnosticsDialog(QDialog):
    def __init__(self, status: StatusService, parent=None, theme_name: str = "light"):
        super().__init__(parent)
        self.status = status
        self.setWindowTitle("诊断信息 — 光眼 · LightEye")
        self.resize(900, 680)
        self.setStyleSheet(theme.qss(theme_name))
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 16)
        root.setSpacing(10)
        k = QLabel("RUNTIME / DIAGNOSTICS")
        k.setObjectName("kicker")
        t = QLabel("诊断信息")
        t.setObjectName("title")
        s = QLabel("实时状态快照。API Key 不会出现在这里；settings 已脱敏。")
        s.setObjectName("hint")
        root.addWidget(k)
        root.addWidget(t)
        root.addWidget(s)

        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        f = QFont("Cascadia Mono", 9)
        f.setStyleHint(QFont.StyleHint.Monospace)
        self.text.setFont(f)
        root.addWidget(self.text, 1)

        row = QHBoxLayout()
        self.foot = QLabel("")
        self.foot.setObjectName("hint")
        row.addWidget(self.foot, 1)
        refresh = QPushButton("刷新")
        refresh.clicked.connect(self.refresh)
        copy = QPushButton("复制")
        copy.clicked.connect(self._copy)
        export = QPushButton("导出诊断包…")
        export.clicked.connect(self._export)
        logs = QPushButton("打开日志目录")
        logs.clicked.connect(self._open_logs)
        close = QPushButton("关闭")
        close.setProperty("variant", "primary")
        close.clicked.connect(self.accept)
        row.addWidget(refresh)
        row.addWidget(copy)
        row.addWidget(export)
        row.addWidget(logs)
        row.addWidget(close)
        root.addLayout(row)
        self.refresh()

    def _payload(self):
        snap = self.status.snapshot()
        snap["settings"] = self.status.settings.redacted()
        return snap

    def refresh(self):
        self.text.setPlainText(json.dumps(self._payload(), ensure_ascii=False, indent=2))
        self.foot.setText(f"更新于 {self.status.snapshot().get('zemax', {}).get('checked_at', '—')}")

    def _copy(self):
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(self.text.toPlainText())
        self.foot.setText("已复制诊断 JSON")

    def _export(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "导出诊断包", str(config.LOG_DIR / "oda_diagnostics.zip"), "ZIP (*.zip)")
        if not path:
            return
        try:
            self.status.export_diagnostics(Path(path))
            self.foot.setText(f"已导出：{path}")
        except Exception as exc:
            self.foot.setText(f"导出失败：{exc}")

    def _open_logs(self):
        log_dir = Path(self.status.settings.get("data.log_dir", config.LOG_DIR))
        log_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(log_dir))  # type: ignore[attr-defined]
