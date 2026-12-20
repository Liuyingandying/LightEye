"""Log viewer with real app.log tail, open folder and export."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QVBoxLayout,
)

from .. import config, theme

log = logging.getLogger(__name__)


class LogsDialog(QDialog):
    def __init__(self, log_dir: Path, parent=None, theme_name: str = "light"):
        super().__init__(parent)
        self.log_dir = Path(log_dir)
        self.setWindowTitle("日志查看器 — 光眼 · LightEye")
        self.resize(980, 680)
        self.setStyleSheet(theme.qss(theme_name))

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 16)
        root.setSpacing(10)
        k = QLabel("LOGS / DIAGNOSTICS")
        k.setObjectName("kicker")
        t = QLabel("日志查看器")
        t.setObjectName("title")
        s = QLabel(f"{self.log_dir / 'app.log'}")
        s.setObjectName("hint")
        s.setWordWrap(True)
        root.addWidget(k)
        root.addWidget(t)
        root.addWidget(s)

        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        f = QFont("Cascadia Mono", 9)
        f.setStyleHint(QFont.StyleHint.Monospace)
        self.text.setFont(f)
        root.addWidget(self.text, 1)

        row = QHBoxLayout()
        self.status = QLabel("")
        self.status.setObjectName("hint")
        row.addWidget(self.status, 1)
        refresh = QPushButton("刷新")
        refresh.clicked.connect(self.refresh)
        export = QPushButton("导出…")
        export.clicked.connect(self._export)
        open_dir = QPushButton("打开日志目录")
        open_dir.clicked.connect(self._open_dir)
        close = QPushButton("关闭")
        close.setProperty("variant", "primary")
        close.clicked.connect(self.reject)
        row.addWidget(refresh)
        row.addWidget(export)
        row.addWidget(open_dir)
        row.addWidget(close)
        root.addLayout(row)
        self.refresh()

    def refresh(self):
        path = self.log_dir / "app.log"
        if not path.exists():
            self.text.setPlainText("（日志文件尚未生成）")
            self.status.setText("无日志")
            return
        try:
            size = path.stat().st_size
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                if size > 512 * 1024:
                    fh.seek(-512 * 1024, os.SEEK_END)
                    data = fh.read()
                    data = data[data.find("\n") + 1:]
                else:
                    data = fh.read()
            self.text.setPlainText(data)
            self.text.verticalScrollBar().setValue(self.text.verticalScrollBar().maximum())
            self.status.setText(f"{size / 1024:.1f} KB · {len(data.splitlines())} 行")
        except Exception as exc:
            self.text.setPlainText(f"读取日志失败：{exc}")
            self.status.setText("读取失败")

    def _open_dir(self):
        self.log_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(self.log_dir))  # type: ignore[attr-defined]

    def _export(self):
        path, _ = QFileDialog.getSaveFileName(self, "导出日志", str(config.LOG_DIR / "oda_app_log.txt"),
                                               "Text (*.txt);;All files (*.*)")
        if not path:
            return
        try:
            Path(path).write_text(self.text.toPlainText(), encoding="utf-8")
            self.status.setText(f"已导出：{path}")
        except Exception as exc:
            self.status.setText(f"导出失败：{exc}")
