"""Native settings center: General, Workspace, OpticStudio, AI Provider, Data."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from .. import config, theme
from ..i18n import tr
from ..settings import SettingsStore
from ..status import StatusService, probe_ai_connection
from ..workspace import WorkspaceManager, human_size

log = logging.getLogger(__name__)

PAGES = ["home", "assistant", "review", "knowledge", "analysis", "iteration"]


class AITestThread(QThread):
    done = Signal(dict)

    def __init__(self, settings: SettingsStore):
        super().__init__()
        self.settings = settings

    def run(self):
        self.done.emit(probe_ai_connection(self.settings))


class SettingsDialog(QDialog):
    def __init__(self, settings: SettingsStore, workspace: WorkspaceManager,
                 status: StatusService, font_family: str, parent=None,
                 on_clear_cache=None, on_export_diagnostics=None,
                 on_open_data=None, on_open_workspace=None,
                 on_open_workspace_manager=None, on_reset=None, on_uninstall=None):
        super().__init__(parent)
        self.settings = settings
        self.workspace = workspace
        self.status = status
        self.font_family = font_family
        self.on_clear_cache = on_clear_cache
        self.on_export_diagnostics = on_export_diagnostics
        self.on_open_data = on_open_data
        self.on_open_workspace = on_open_workspace
        self.on_open_workspace_manager = on_open_workspace_manager
        self.on_reset = on_reset
        self.on_uninstall = on_uninstall
        self._ai_thread: AITestThread | None = None
        self._clear_key = False
        self._test_result = settings.get("ai.last_status", "unconfigured")

        self.setWindowTitle("设置 — 光眼 · LightEye")
        self.setModal(True)
        self.resize(980, 720)
        self.setMinimumSize(860, 620)
        self.setStyleSheet(theme.qss(theme.resolve_theme(settings.get("general.theme", "light"))))

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.nav = QListWidget()
        self.nav.setObjectName("settingsNav")
        self.nav.setFixedWidth(196)
        self.nav.setFrameShape(QFrame.Shape.NoFrame)
        for label in ["General", "Workspace", "OpticStudio", "AI Provider", "Data & Diagnostics"]:
            self.nav.addItem(QListWidgetItem(label))
        self.nav.currentRowChanged.connect(self._switch)
        root.addWidget(self.nav)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(28, 22, 28, 16)
        rv.setSpacing(12)
        self.stack = QStackedWidget()
        self.stack.addWidget(self._page_general())
        self.stack.addWidget(self._page_workspace())
        self.stack.addWidget(self._page_opticstudio())
        self.stack.addWidget(self._page_ai())
        self.stack.addWidget(self._page_data())
        rv.addWidget(self.stack, 1)

        foot = QHBoxLayout()
        self.foot_status = QLabel("")
        self.foot_status.setObjectName("hint")
        foot.addWidget(self.foot_status, 1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        save = QPushButton("保存")
        save.setProperty("variant", "primary")
        save.clicked.connect(self._save)
        foot.addWidget(cancel)
        foot.addWidget(save)
        rv.addLayout(foot)
        root.addWidget(right, 1)

        self.nav.setCurrentRow(0)

    # ------------------------------------------------------------------ #
    def _switch(self, index: int):
        self.stack.setCurrentIndex(index)
        self.foot_status.setText("")

    def _page(self) -> tuple[QScrollArea, QVBoxLayout]:
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 8, 24)
        lay.setSpacing(16)
        area.setWidget(body)
        return area, lay

    def _header(self, kicker: str, title: str, subtitle: str) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        k = QLabel(kicker)
        k.setObjectName("kicker")
        t = QLabel(title)
        t.setObjectName("title")
        s = QLabel(subtitle)
        s.setObjectName("subtitle")
        s.setWordWrap(True)
        v.addWidget(k)
        v.addWidget(t)
        v.addWidget(s)
        return w

    def _group(self, title: str) -> tuple[QGroupBox, QFormLayout]:
        box = QGroupBox(title)
        form = QFormLayout(box)
        form.setContentsMargins(16, 20, 16, 14)
        form.setHorizontalSpacing(20)
        form.setVerticalSpacing(12)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        return box, form

    def _row_path(self, value: str, browse: bool = True) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        edit = QLineEdit(value)
        edit.setReadOnly(True)
        h.addWidget(edit, 1)
        if browse:
            btn = QPushButton("打开")
            btn.clicked.connect(lambda: self._open_path(edit.text()))
            h.addWidget(btn)
        return w

    def _open_path(self, path: str):
        if path and Path(path).exists():
            import os
            os.startfile(path)  # type: ignore[attr-defined]

    # ------------------------------------------------------------------ #
    def _page_general(self):
        area, lay = self._page()
        lay.addWidget(self._header("SETTINGS / GENERAL", "常规",
                                   "启动、语言、主题与窗口行为。设置保存在用户配置目录，不会写入工作区。"))
        box, form = self._group("启动与外观")
        self.cb_page = QComboBox()
        page_choices = [("chat", "00 对话工作台"), ("home", "Home · 需求助手"),
                        ("assistant", "01 Design Assistant"), ("review", "02 Requirement Review"),
                        ("knowledge", "03 Knowledge Base"), ("analysis", "04 Imaging Analysis"),
                        ("iteration", "05 Design Iteration")]
        for key, label in page_choices:
            self.cb_page.addItem(label, key)
        cur = self.settings.get("general.start_page", "chat")
        self.cb_page.setCurrentIndex(max(0, self.cb_page.findData(cur)))
        form.addRow("默认启动页面", self.cb_page)

        self.cb_lang = QComboBox()
        self.cb_lang.addItem("简体中文", "zh_CN")
        self.cb_lang.addItem("English (shell)", "en_US")
        lang = self.settings.get("general.language", "zh_CN")
        self.cb_lang.setCurrentIndex(1 if lang == "en_US" else 0)
        form.addRow("界面语言", self.cb_lang)

        self.cb_theme = QComboBox()
        self.cb_theme.addItem("浅色", "light")
        self.cb_theme.addItem("深色", "dark")
        self.cb_theme.addItem("跟随系统", "system")
        th = self.settings.get("general.theme", "light")
        self.cb_theme.setCurrentIndex({"light": 0, "dark": 1, "system": 2}.get(th, 0))
        form.addRow("主题", self.cb_theme)

        self.cb_startup = QComboBox()
        self.cb_startup.addItem("恢复上次页面", "restore")
        self.cb_startup.addItem("打开默认页面", "default")
        self.cb_startup.addItem("打开工作区管理器", "workspace")
        sb = self.settings.get("general.startup_behavior", "restore")
        self.cb_startup.setCurrentIndex({"restore": 0, "default": 1, "workspace": 2}.get(sb, 0))
        form.addRow("启动行为", self.cb_startup)
        lay.addWidget(box)

        box2, form2 = self._group("窗口")
        self.chk_remember = QCheckBox("记住窗口尺寸与位置")
        self.chk_remember.setChecked(bool(self.settings.get("general.remember_window", True)))
        form2.addRow("窗口记忆", self.chk_remember)
        note = QLabel("窗口位置会做屏幕边界校正，拔掉外接显示器后不会把窗口恢复到屏幕外。")
        note.setObjectName("hint")
        note.setWordWrap(True)
        form2.addRow("", note)
        lay.addWidget(box2)
        lay.addStretch(1)
        return area

    def _page_workspace(self):
        area, lay = self._page()
        lay.addWidget(self._header("SETTINGS / WORKSPACE", "工作区",
                                   "工作区决定项目、设计、分析、参考与迭代记录的隔离边界。"))
        box, form = self._group("当前工作区")
        ws = self.workspace.workspace
        self.ws_path = QLineEdit(str(ws.path) if ws else "—")
        self.ws_path.setReadOnly(True)
        form.addRow("路径", self.ws_path)
        info = QLabel(f"{ws.name if ws else '—'} · {len(ws.projects) if ws else 0} 个项目 · "
                      f"{human_size(self.workspace.workspace_size())}")
        info.setObjectName("hint")
        form.addRow("概况", info)
        btn = QPushButton("管理工作区…")
        btn.setMaximumWidth(160)
        btn.clicked.connect(self._workspace_manager)
        form.addRow("", btn)
        lay.addWidget(box)

        box2, form2 = self._group("默认位置与缓存")
        self.default_parent = QLineEdit(self.settings.get("workspace.default_parent",
                                                          str(config.WORKSPACES_DIR)))
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(self.default_parent, 1)
        b = QPushButton("浏览…")
        b.clicked.connect(self._browse_default_parent)
        h.addWidget(b)
        form2.addRow("默认工作区父目录", row)
        self.cache_edit = QLineEdit(self.settings.get("data.cache_dir", str(config.CACHE_DIR)))
        self.cache_edit.setReadOnly(True)
        form2.addRow("数据缓存目录", self.cache_edit)
        lay.addWidget(box2)

        box3, form3 = self._group("最近使用")
        recent = QListWidget()
        recent.setMinimumHeight(140)
        for p in self.workspace.recent_workspaces():
            item = QListWidgetItem(str(p))
            item.setToolTip(str(p))
            recent.addItem(item)
        form3.addRow(recent)
        lay.addWidget(box3)
        lay.addStretch(1)
        return area

    def _browse_default_parent(self):
        d = QFileDialog.getExistingDirectory(self, "选择默认工作区父目录", self.default_parent.text())
        if d:
            self.default_parent.setText(d)

    def _workspace_manager(self):
        self.accept()
        if self.on_open_workspace_manager:
            self.on_open_workspace_manager()

    # ------------------------------------------------------------------ #
    def _page_opticstudio(self):
        area, lay = self._page()
        lay.addWidget(self._header("SETTINGS / OPTICSTUDIO", "OpticStudio",
                                   "检测安装、进程与 ZOS-API 运行环境。应用启动时不会自动连接或启动 Zemax。"))
        box, form = self._group("安装与连接")
        self.zemax_path = QLineEdit(self.settings.get("zemax.path", ""))
        self.zemax_path.setPlaceholderText("自动检测；也可手动指定包含 OpticStudio.exe 的目录")
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(self.zemax_path, 1)
        b = QPushButton("浏览…")
        b.clicked.connect(self._browse_zemax)
        h.addWidget(b)
        form.addRow("安装路径", row)

        self.zemax_detect = QLabel("—")
        self.zemax_detect.setObjectName("hint")
        form.addRow("检测结果", self.zemax_detect)
        self.zemax_python = QLineEdit(self._resolved_python_label())
        self.zemax_python.setReadOnly(True)
        self.zemax_python.setReadOnly(True)
        form.addRow("Python 运行时", self.zemax_python)
        self.zosapi_state = QLabel("—")
        self.zosapi_state.setObjectName("hint")
        form.addRow("ZOS-API", self.zosapi_state)

        self.cb_mode = QComboBox()
        self.cb_mode.addItem("Extension（连接已运行的 OpticStudio）", "extension")
        self.cb_mode.addItem("Standalone（私有实例）", "standalone")
        mode = self.settings.get("zemax.connection_mode", "extension")
        self.cb_mode.setCurrentIndex(0 if mode == "extension" else 1)
        form.addRow("连接模式", self.cb_mode)

        test = QPushButton("检测环境")
        test.setMaximumWidth(140)
        test.clicked.connect(self._test_zemax)
        form.addRow("", test)
        lay.addWidget(box)

        box2, form2 = self._group("Copilot 采集后端")
        self.copilot_root = QLineEdit(self.settings.get("copilot.root", ""))
        self.copilot_root.setPlaceholderText("留空自动检测（安装目录 / 源码目录）")
        row2 = QWidget()
        h2 = QHBoxLayout(row2)
        h2.setContentsMargins(0, 0, 0, 0)
        h2.addWidget(self.copilot_root, 1)
        b2 = QPushButton("浏览…")
        b2.clicked.connect(self._browse_copilot)
        h2.addWidget(b2)
        form2.addRow("后端目录", row2)
        self.copilot_state = QLabel("—")
        self.copilot_state.setObjectName("hint")
        self.copilot_state.setWordWrap(True)
        form2.addRow("采集环境", self.copilot_state)
        lay.addWidget(box2)

        box3, form3 = self._group("Optiland 独立评价（可选）")
        self.optiland_python = QLineEdit(
            self.settings.get("evaluation.optiland_python", ""))
        self.optiland_python.setPlaceholderText(
            "独立 venv 的 python.exe（含 Optiland 0.6.3）")
        form3.addRow("Optiland Python", self.optiland_python)
        self.optiland_script = QLineEdit(
            self.settings.get("evaluation.optiland_script", ""))
        self.optiland_script.setPlaceholderText("tools/optiland_eval.py 路径")
        form3.addRow("评价脚本", self.optiland_script)
        lay.addWidget(box3)

        note = QLabel("连接测试只检查安装、进程与 DLL/Python 环境，不会启动 OpticStudio，也不会占用许可证。"
                      "真实采集会调用现有 Optical Design Copilot 后端（core.cli ingest），结果写入当前项目的 analyses 目录。")
        note.setObjectName("hint")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addStretch(1)
        self._refresh_zemax_labels()
        return area

    def _browse_copilot(self):
        d = QFileDialog.getExistingDirectory(self, "选择 Copilot 后端目录", self.copilot_root.text())
        if d:
            self.copilot_root.setText(d)
            self._refresh_copilot_labels()

    def _resolved_python_label(self) -> str:
        """Show the Python runtime the Copilot backend would actually use."""
        try:
            from app.copilot import CopilotEnvironment
            py = CopilotEnvironment(self.settings).python_exe()
            return str(py) if py else "未配置（使用时自动检测）"
        except Exception:
            return "未配置（使用时自动检测）"

    def _refresh_copilot_labels(self):
        from ..copilot import CopilotEnvironment
        from ..status import ZemaxDetector
        det = ZemaxDetector(self.settings)
        install, _ = det.find_install()
        env = CopilotEnvironment(self.settings, install)
        avail = env.availability()
        self.copilot_state.setText(
            f"后端 CLI：{'可用' if avail.get('copilot_cli') else '不可用'} · "
            f"Python：{'已配置' if avail.get('python_found') else '未找到'} · "
            f"ZOS-API：{'可用' if avail.get('zosapi_ready') else '不可用'} · "
            f"{'可以采集' if avail.get('ready') else (avail.get('reason') or '不可用')}"
        )
        if not self.copilot_root.text() and avail.get("copilot_root"):
            self.copilot_root.setText(avail.get("copilot_root", ""))

    def _browse_zemax(self):
        d = QFileDialog.getExistingDirectory(self, "选择 OpticStudio 安装目录", self.zemax_path.text())
        if d:
            self.zemax_path.setText(d)
            self._refresh_zemax_labels()

    def _test_zemax(self):
        self.settings.set("zemax.path", self.zemax_path.text().strip())
        self.settings.save()
        self._refresh_zemax_labels()
        self._refresh_copilot_labels()
        self.foot_status.setText("已重新检测 Zemax / ZOS-API / Copilot 环境")

    def _refresh_zemax_labels(self):
        snap = self.status.zemax.snapshot(force=True)
        if snap.get("installed"):
            self.zemax_detect.setText(f"已安装 · {snap.get('version') or '版本未知'} · "
                                      f"{'运行中' if snap.get('running') else '未运行'}")
            if not self.zemax_path.text():
                self.zemax_path.setText(snap.get("path", ""))
        else:
            self.zemax_detect.setText("未检测到 OpticStudio.exe。可手动指定安装目录。")
        zos = snap.get("zosapi", {})
        self.zosapi_state.setText(
            f"pythonnet {'可用' if zos.get('pythonnet') else '不可用'} · "
            f"ZOS-API DLL {'可用' if zos.get('dlls') else '缺失'} · "
            f"{'Zemax 已运行，可连接' if snap.get('running') else 'Zemax 未运行，未连接'}"
        )

    # ------------------------------------------------------------------ #
    def _page_ai(self):
        area, lay = self._page()
        lay.addWidget(self._header("SETTINGS / AI PROVIDERS", "AI 供应商与模型",
                                   "多供应商、多模型、API 格式与密钥统一在对话工作台管理；密钥由系统安全存储，默认遮蔽。"))
        box, form = self._group("当前配置")
        try:
            from ..provider_store import ProviderStore
            st = ProviderStore(self.settings).state()
            ap = (st.get("active") or {}).get("provider_id", "")
            am = (st.get("active") or {}).get("model_id", "")
            p = next((x for x in st.get("providers") or [] if x.get("id") == ap), None)
            summary = QLabel(
                (f"{p.get('name')} · {am} · {p.get('base_url')} · {p.get('api_format')} · "
                 f"密钥：{'已保存 ••••••••' if p.get('has_key') else '未配置'}")
                if p else "尚未配置 AI 供应商")
            summary.setWordWrap(True)
            form.addRow("活动供应商", summary)
            count = len(st.get("providers") or [])
            form.addRow("已配置供应商", QLabel(f"{count} 个"))
        except Exception as exc:
            form.addRow("状态", QLabel(f"读取供应商配置失败：{exc}"))
        note = QLabel(
            "请在主界面「对话工作台」右上角点击「供应商与模型」完成添加、编辑、删除、"
            "启用/禁用、模型切换与连接测试。这里不再使用单一固定 Provider 表单覆盖新配置。")
        note.setObjectName("hint")
        note.setWordWrap(True)
        form.addRow("", note)
        lay.addWidget(box)
        lay.addStretch(1)
        return area

    def _clear_key_clicked(self):
        self._clear_key = True
        self.ai_key.clear()
        self.ai_key.setPlaceholderText("保存后将清除已存储的 Key")
        self.foot_status.setText("保存后清除已存储的 API Key")

    def _test_ai(self):
        self._apply_ai_fields()
        if self._ai_thread and self._ai_thread.isRunning():
            return
        self.ai_status.setText("测试中…")
        self._ai_thread = AITestThread(self.settings)
        self._ai_thread.done.connect(self._on_ai_tested)
        self._ai_thread.start()

    def _on_ai_tested(self, result: dict):
        ok = bool(result.get("ok"))
        msg = result.get("message", "")
        self.settings.set("ai.last_test", config.now_iso())
        self.settings.set("ai.last_status", "ok" if ok else "failed")
        self.settings.save()
        self.ai_status.setText(("✓ " if ok else "✕ ") + msg)
        self.ai_status.setStyleSheet(f"color: {'#33573F' if ok else '#8A3324'};")
        self.foot_status.setText("AI 连接测试完成" if ok else "AI 连接测试失败，请检查配置")

    def _apply_ai_fields(self):
        self.settings.set("ai.provider", self.cb_provider.currentData())
        self.settings.set("ai.model", self.ai_model.text().strip())
        self.settings.set("ai.endpoint", self.ai_endpoint.text().strip())
        key = self.ai_key.text().strip()
        if self._clear_key:
            self.settings.clear_api_key()
        elif key:
            if not self.settings.set_api_key(key):
                QMessageBox.warning(self, "API Key", "无法安全保存 API Key（Credential Locker / DPAPI 均失败）。")
        self.settings.save()

    def _refresh_ai_caps(self):
        try:
            from ..zcode_adapter import MODEL_CAPABILITY_PRESETS
            key = f"{self.settings.get('ai.provider','')}/{self.settings.get('ai.model','')}"
            caps = MODEL_CAPABILITY_PRESETS.get(key)
            if caps:
                p = caps.get("properties", {})
                self.ai_caps.setText(
                    "contextWindow={} · image={} · pdf={} · jsonSchema={} · webSearch={} · reasoning={}".format(
                        p.get("contextWindow"), (p.get("inputFormat") or {}).get("supportsImage"),
                        (p.get("inputFormat") or {}).get("supportsPdf"),
                        p.get("supportsJsonSchemaOutput"), p.get("supportsNativeWebSearch"),
                        ",".join((caps.get("optionSpecs", {}).get("reasoningLevel", {}) or {}).get("values", []))))
            else:
                self.ai_caps.setText("未登记该 Provider/Model 的能力；按端点实际能力使用。")
        except Exception:
            self.ai_caps.setText("")

    def _refresh_ai_label(self):
        from ..status import ai_status
        snap = ai_status(self.settings)
        self.ai_status.setText(f"{snap['label']} · Provider {snap['provider']} · "
                               f"{'Key 已保存' if snap['key_saved'] else '无 Key'}")

    # ------------------------------------------------------------------ #
    def _page_data(self):
        area, lay = self._page()
        lay.addWidget(self._header("SETTINGS / DATA & DIAGNOSTICS", "数据与诊断",
                                   "日志、缓存、诊断导出与卸载。卸载应用不会删除工作区与光学设计工程。"))
        box, form = self._group("本地数据")
        form.addRow("工程根目录", self._path_row(str(config.ODA_ROOT)))
        form.addRow("运行数据目录", self._path_row(str(config.LOCAL_APP_DIR)))
        self.log_edit = QLineEdit(self.settings.get("data.log_dir", str(config.LOG_DIR)))
        self.log_edit.setReadOnly(True)
        form.addRow("日志目录", self._path_row(self.log_edit.text()))
        self.appdata_edit = QLineEdit(str(config.APP_DATA_DIR))
        self.appdata_edit.setReadOnly(True)
        form.addRow("应用配置目录", self._path_row(self.appdata_edit.text(), self.on_open_data))
        self.workspace_edit = QLineEdit(str(self.workspace.workspace.path) if self.workspace.workspace else "—")
        self.workspace_edit.setReadOnly(True)
        form.addRow("工作区目录", self._path_row(self.workspace_edit.text(), self.on_open_workspace))
        lay.addWidget(box)

        box2, form2 = self._group("维护")
        cache_size = human_size(self.workspace.workspace_size())
        self.cache_label = QLabel(cache_size)
        self.cache_label.setObjectName("hint")
        form2.addRow("工作区占用", self.cache_label)
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        b1 = QPushButton("清理缓存…")
        b1.clicked.connect(lambda: self.on_clear_cache and self.on_clear_cache())
        b2 = QPushButton("导出诊断包…")
        b2.clicked.connect(lambda: self.on_export_diagnostics and self.on_export_diagnostics())
        h.addWidget(b1)
        h.addWidget(b2)
        h.addStretch(1)
        form2.addRow("", row)
        lay.addWidget(box2)

        box3, form3 = self._group("重置与卸载")
        reset = QPushButton("恢复默认设置…")
        reset.clicked.connect(self._reset_clicked)
        form3.addRow("设置", reset)
        uninstall = QPushButton("卸载 光眼 · LightEye…")
        uninstall.setProperty("variant", "danger")
        uninstall.clicked.connect(lambda: self.on_uninstall and self.on_uninstall())
        form3.addRow("程序", uninstall)
        note = QLabel("卸载只会移除程序与应用配置/缓存/日志（需二次确认）。"
                      "工作区、项目、ZMX、分析结果和用户导入的外部文件始终保留。")
        note.setObjectName("hint")
        note.setWordWrap(True)
        form3.addRow("", note)
        lay.addWidget(box3)
        lay.addStretch(1)
        return area

    def _path_row(self, path: str, opener=None):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        edit = QLineEdit(path)
        edit.setReadOnly(True)
        edit.setToolTip(path)
        h.addWidget(edit, 1)
        btn = QPushButton("打开")
        btn.clicked.connect(lambda: opener() if opener else QDesktopServices.openUrl(QUrl.fromLocalFile(path)))
        h.addWidget(btn)
        return w

    def _reset_clicked(self):
        if QMessageBox.question(
            self, "恢复默认设置",
            "恢复默认设置会重置主题、语言、启动页、AI 与 Zemax 配置。\n"
            "工作区与项目不会被删除。\n\n继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes:
            self.accept()
            if self.on_reset:
                self.on_reset()

    # ------------------------------------------------------------------ #
    def _save(self):
        # General
        self.settings.set("general.start_page", self.cb_page.currentData())
        self.settings.set("general.language", self.cb_lang.currentData())
        self.settings.set("general.theme", self.cb_theme.currentData())
        self.settings.set("general.startup_behavior", self.cb_startup.currentData())
        self.settings.set("general.remember_window", self.chk_remember.isChecked())
        # Workspace
        self.settings.set("workspace.default_parent", self.default_parent.text().strip())
        # Zemax
        self.settings.set("zemax.path", self.zemax_path.text().strip())
        self.settings.set("copilot.root", self.copilot_root.text().strip())
        self.settings.set("evaluation.optiland_python", self.optiland_python.text().strip())
        self.settings.set("evaluation.optiland_script", self.optiland_script.text().strip())
        self.settings.set("zemax.connection_mode", self.cb_mode.currentData())
        # AI provider configuration is managed by ProviderStore in the chat workbench.
        self.settings.save()
        self.accept()
