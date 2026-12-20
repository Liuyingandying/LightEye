"""Minimal native status bar: workspace / project / Zemax / AI / task."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QStatusBar, QWidget

COLORS = {
    "success": "#3F6B4F",
    "warning": "#8A6420",
    "danger": "#A8442E",
    "info": "#5E6AD2",
    "neutral": "#8F8778",
}


def dot_pixmap(color: str, size: int = 6) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setBrush(QColor(color))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(0, 0, size, size)
    p.end()
    return pm


class StatusChip(QFrame):
    clicked = Signal()

    def __init__(self, key: str, value: str = "—", color: str = "neutral", parent=None):
        super().__init__(parent)
        self.setObjectName("statusChip")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(24)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(7, 0, 7, 0)
        lay.setSpacing(5)
        self.dot = QLabel()
        self.dot.setFixedSize(6, 6)
        self.dot.setPixmap(dot_pixmap(COLORS.get(color, COLORS["neutral"])))
        self.dot.setStyleSheet("background: transparent;")
        self.key = QLabel(key)
        self.key.setObjectName("statusText")
        self.key.setStyleSheet("background: transparent;")
        self.value = QLabel(value)
        self.value.setObjectName("statusValue")
        self.value.setStyleSheet("background: transparent;")
        lay.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.key, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.value, 0, Qt.AlignmentFlag.AlignVCenter)

    def set_status(self, value: str, color: str, tooltip: str = "") -> None:
        self.value.setText(value)
        self.dot.setPixmap(dot_pixmap(COLORS.get(color, COLORS["neutral"])))
        for w in (self, self.key, self.value):
            w.setToolTip(tooltip)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def enterEvent(self, event):
        self.setProperty("hover", True)
        self.style().unpolish(self)
        self.style().polish(self)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.setProperty("hover", False)
        self.style().unpolish(self)
        self.style().polish(self)
        super().leaveEvent(event)


class AppStatusBar(QStatusBar):
    workspaceClicked = Signal()
    projectClicked = Signal()
    zemaxClicked = Signal()
    aiClicked = Signal()
    taskClicked = Signal()

    def __init__(self, version: str, parent=None):
        super().__init__(parent)
        self.setSizeGripEnabled(False)
        self.setFixedHeight(28)
        self.setContentsMargins(6, 0, 6, 0)

        self.workspace = StatusChip("工作区", "—", "neutral")
        self.project = StatusChip("项目", "未选择", "neutral")
        self.zemax = StatusChip("Zemax", "检测中", "neutral")
        self.ai = StatusChip("AI", "未配置", "neutral")
        self.task = StatusChip("任务", "空闲", "neutral")
        self.acq = StatusChip("采集", "—", "neutral")
        self.progress = QProgressBar()
        self.progress.setFixedWidth(56)
        self.progress.setFixedHeight(4)
        self.progress.setTextVisible(False)
        self.progress.hide()

        left = QWidget()
        lh = QHBoxLayout(left)
        lh.setContentsMargins(0, 0, 0, 0)
        lh.setSpacing(0)
        lh.addWidget(self.workspace)
        lh.addWidget(self._sep())
        lh.addWidget(self.project)
        lh.addStretch(1)
        self.addWidget(left, 1)

        right = QWidget()
        rh = QHBoxLayout(right)
        rh.setContentsMargins(0, 0, 0, 0)
        rh.setSpacing(0)
        for w in (self.zemax, self._sep(), self.ai, self._sep(), self.acq,
                  self._sep(), self.task, self.progress):
            rh.addWidget(w)
        self.addPermanentWidget(right)

        self.workspace.clicked.connect(self.workspaceClicked)
        self.project.clicked.connect(self.projectClicked)
        self.zemax.clicked.connect(self.zemaxClicked)
        self.ai.clicked.connect(self.aiClicked)
        self.task.clicked.connect(self.taskClicked)

    def _sep(self) -> QFrame:
        f = QFrame()
        f.setObjectName("statusSep")
        f.setFixedWidth(1)
        f.setFixedHeight(12)
        return f

    def update_snapshot(self, snap: dict) -> None:
        ws = snap.get("workspace", {})
        pr = snap.get("project", {})
        zm = snap.get("zemax", {})
        ai = snap.get("ai", {})
        task = snap.get("task")

        self.workspace.set_status(ws.get("name", "—"), "success" if ws.get("valid") else "danger",
                                  ws.get("path", ""))
        self.project.set_status(pr.get("name", "未选择项目"),
                                "success" if pr.get("data_ready") else "neutral",
                                f"{pr.get('path', '')}\n{pr.get('meta', '')}")

        if zm.get("state") == "checking":
            zc, zv = "neutral", "检测中"
        elif not zm.get("installed"):
            zc, zv = "neutral", "未检测到"
        elif zm.get("running"):
            zc, zv = "success", f"{zm.get('version') or ''} · 运行中"
        else:
            zc, zv = "warning", f"{zm.get('version') or ''} · 未运行"
        engines = snap.get("engines") or {}
        eng_tip = ""
        if engines:
            o = engines.get("optiland") or {}
            zeng = engines.get("zemax") or {}
            eng_tip = (f"\n引擎推荐：{engines.get('recommended', 'none')}"
                       f"\nZemax/ZOS-API：{'可用' if zeng.get('available') else '不可用'}"
                       f"\nOptiland 开源：{'v' + str(o.get('version') or '') if o.get('available') else '不可用'}"
                       f"（无需商业许可）")
            if engines.get("recommended") == "optiland":
                zv = f"开源引擎 Optiland {o.get('version') or ''}".strip()
                zc = "success"
        self.zemax.set_status(zv, zc,
                              f"安装路径：{zm.get('path') or '—'}\n"
                              f"ZOS-API：{'可用' if zm.get('zosapi', {}).get('available') else '不可用'}\n"
                              f"检查：{zm.get('checked_at', '')}" + eng_tip)

        acq = snap.get("acquisition") or {}
        if acq.get("state"):
            color = {"SUCCEEDED": "success", "FAILED": "danger", "CANCELLED": "warning",
                     "TIMED_OUT": "danger", "RUNNING": "info", "CHECKING": "info",
                     "COLLECTING": "info", "VALIDATING": "info"}.get(acq["state"], "neutral")
            self.acq.set_status(acq["state"], color,
                                f"最近采集：{acq.get('finished_at') or '—'}\n"
                                f"最近 Bundle：{acq.get('last_bundle') or '—'}\n"
                                f"CLI：{acq.get('cli_version') or '—'}")

        ai_color = {"ok": "success", "configured": "info", "failed": "danger",
                    "missing_key": "warning"}.get(ai.get("state"), "neutral")
        self.ai.set_status(ai.get("label", "未配置"), ai_color,
                           f"Provider：{ai.get('provider')}\nModel：{ai.get('model') or '—'}\n"
                           f"Endpoint：{ai.get('endpoint') or '—'}")

        st = (task or {}).get("status")
        ttip = (task or {}).get("tooltip") or (task or {}).get("message") or ""
        if task and st in ("running", "pausing", "paused", "blocked", "stopped",
                           "interrupted"):
            label = task.get("message") or {
                "running": "运行中", "pausing": "正在暂停…", "paused": "已暂停",
                "blocked": "等待外部处理", "stopped": "已停止",
                "interrupted": "已中断",
            }.get(st, "运行中")
            color = "warning" if st in ("pausing", "paused", "blocked", "stopped",
                                        "interrupted") else "info"
            self.task.set_status(label, color, ttip)
            if st == "running" and task.get("progress") is not None:
                self.progress.setValue(int(task.get("progress", 0)))
                self.progress.show()
            else:
                self.progress.hide()
        else:
            label = "空闲"
            color = "neutral"
            if task:
                label = "已完成" if st == "done" else "失败"
                color = "success" if st == "done" else "danger"
            self.task.set_status(label, color, ttip)
            self.progress.hide()
