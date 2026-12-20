"""About dialog with versions, detected Zemax, skill attribution and licenses."""
from __future__ import annotations

import os
import platform
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

from .. import config, theme
from ..status import StatusService


class AboutDialog(QDialog):
    def __init__(self, status: StatusService, parent=None, theme_name: str = "light"):
        super().__init__(parent)
        self.status = status
        self.setWindowTitle("关于 光眼 · LightEye")
        self.setFixedWidth(600)
        self.setStyleSheet(theme.qss(theme_name))
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 20)
        root.setSpacing(10)

        top = QHBoxLayout()
        icon = QLabel()
        icon_path = config.RESOURCE_DIR / "icon.png"
        if icon_path.exists():
            icon.setPixmap(QPixmap(str(icon_path)).scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio,
                                                          Qt.TransformationMode.SmoothTransformation))
        top.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        titles = QVBoxLayout()
        name = QLabel(config.APP_NAME)
        name.setObjectName("title")
        cn = QLabel(config.APP_NAME_CN + " · 开源 AI 光学设计平台")
        cn.setObjectName("subtitle")
        ver = QLabel(f"版本 {config.APP_VERSION} · Build {config.APP_BUILD}")
        ver.setObjectName("hint")
        titles.addWidget(name)
        titles.addWidget(cn)
        titles.addWidget(ver)
        top.addLayout(titles, 1)
        root.addLayout(top)

        line = QLabel()
        line.setFixedHeight(1)
        line.setStyleSheet("background: rgba(69,64,54,.18);")
        root.addWidget(line)

        snap = self.status.snapshot()
        zemax = snap.get("zemax", {})
        info = [
            ("共同创作者", "Liuyingandying   ·   HyuN-wwy"),
            ("项目主页", "https://github.com/Liuyingandying/LightEye"),
            ("运行环境", f"Python {sys.version.split()[0]} · {platform.platform()}"),
            ("Qt / PySide6", f"Qt {self._qt_version()} · PySide6 {self._pyside_version()}"),
            ("Zemax", (f"{zemax.get('version') or '已安装'} · {'运行中' if zemax.get('running') else '未运行'}"
                       if zemax.get("installed") else "未检测到")),
            ("工作区", snap.get("workspace", {}).get("path", "—")),
            ("UI Skill", "anthropic-ui-skills v1.0.0 · MIT"),
            ("字体", "Inter (OFL) · Noto Sans SC / Microsoft YaHei 回退"),
        ]
        for key, value in info:
            row = QHBoxLayout()
            k = QLabel(key)
            k.setObjectName("hint")
            k.setFixedWidth(110)
            v = QLabel(value)
            v.setWordWrap(True)
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            row.addWidget(k, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(v, 1)
            root.addLayout(row)

        note = QLabel(
            "For everyone who dreams in light.\n献给每一位追逐光的人。\n"
            "光学设计由 Z Code Harness 主导，光眼保存契约、分析与版本。"
            "卸载程序不会删除工作区与光学设计工程。"
        )
        note.setObjectName("hint")
        note.setWordWrap(True)
        root.addWidget(note)

        row = QHBoxLayout()
        row.addStretch(1)
        data = QPushButton("打开应用数据目录")
        data.clicked.connect(lambda: os.startfile(str(config.ODA_ROOT)))  # type: ignore[attr-defined]
        close = QPushButton("关闭")
        close.setProperty("variant", "primary")
        close.clicked.connect(self.accept)
        row.addWidget(data)
        row.addWidget(close)
        root.addLayout(row)

    def _qt_version(self):
        try:
            from PySide6.QtCore import qVersion
            return qVersion()
        except Exception:
            return "—"

    def _pyside_version(self):
        try:
            import PySide6
            return PySide6.__version__
        except Exception:
            return "—"
