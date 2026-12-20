"""Anthropic-style native theme: warm paper light, restrained dark, Inter font."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

from PySide6.QtGui import QFont, QFontDatabase

from . import config

log = logging.getLogger(__name__)

LIGHT = {
    "base": "#ECE9E0",
    "raised": "#DBD1C0",
    "paper": "#F7F5EF",
    "ink": "#201F1D",
    "text": "#454036",
    "muted": "#625F59",
    "faint": "#686358",
    "line": "rgba(69,64,54,0.16)",
    "line_strong": "rgba(69,64,54,0.30)",
    "accent": "#5E6AD2",
    "accent_ink": "#4A54B5",
    "accent_wash": "rgba(94,106,210,0.08)",
    "success": "#33573F",
    "warning": "#6F4E16",
    "danger": "#8A3324",
    "info": "#3F489E",
    "selection": "#E4E1D6",
    "input": "#F7F5EF",
    "hover": "#DBD1C0",
}

DARK = {
    "base": "#1B1A18",
    "raised": "#2A2621",
    "paper": "#22201D",
    "ink": "#F4F1EA",
    "text": "#D6CFC2",
    "muted": "#A8A093",
    "faint": "#928A7E",
    "line": "rgba(247,245,239,0.14)",
    "line_strong": "rgba(247,245,239,0.28)",
    "accent": "#8B95F0",
    "accent_ink": "#A7AEF5",
    "accent_wash": "rgba(139,149,240,0.12)",
    "success": "#A9D3B2",
    "warning": "#E2BC7E",
    "danger": "#E8A090",
    "info": "#B3BAF7",
    "selection": "#33302B",
    "input": "#22201D",
    "hover": "#2A2621",
}


def resolve_theme(setting: str) -> str:
    if setting == "dark":
        return "dark"
    if setting == "light":
        return "light"
    return "dark" if system_is_dark() else "light"


def system_is_dark() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        )
        with key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return int(value) == 0
    except Exception:
        return False


def load_fonts() -> str:
    """Load bundled Inter; return the resolved family name."""
    font_path = config.RESOURCE_DIR / "fonts" / "Inter-Variable.ttf"
    if font_path.exists():
        fid = QFontDatabase.addApplicationFont(str(font_path))
        families = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
        if "Inter" in families:
            return "Inter"
    return "Segoe UI"


def app_font(family: str, size: int = 10, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFont(family, size)
    f.setWeight(weight)
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return f


def _qss(p: dict, dark: bool = False) -> str:
    return f"""
* {{
    font-family: "Inter", "Noto Sans SC", "Microsoft YaHei UI";
    outline: none;
}}
QWidget {{
    background: {p['base']};
    color: {p['text']};
    font-size: 12px;
}}
QMainWindow, QDialog {{
    background: {p['base']};
}}
QLabel {{
    background: transparent;
    color: {p['text']};
}}
QLabel#title {{
    color: {p['ink']};
    font-size: 23px;
    font-weight: 600;
}}
QLabel#subtitle {{
    color: {p['muted']};
    font-size: 12px;
}}
QLabel#sectionTitle {{
    color: {p['ink']};
    font-size: 17px;
    font-weight: 600;
}}
QLabel#kicker {{
    color: {p['faint']};
    font-size: 10px;
    font-weight: 500;
    text-transform: uppercase;
}}
QLabel#hint {{
    color: {p['muted']};
    font-size: 11px;
}}
QLabel#danger {{
    color: {p['danger']};
    font-size: 11px;
}}
QLabel#success {{
    color: {p['success']};
    font-size: 11px;
}}
QLabel#warning {{
    color: {p['warning']};
    font-size: 11px;
}}
QLabel#mono {{
    font-family: "Cascadia Mono", "Consolas", monospace;
    color: {p['muted']};
    font-size: 10px;
}}
QLabel#statusText {{
    color: {p['muted']};
    font-size: 11px;
}}
QLabel#statusValue {{
    color: {p['text']};
    font-size: 11px;
    font-weight: 500;
}}
QLabel#statusVersion {{
    color: {p['faint']};
    font-size: 10px;
}}
QFrame#card {{
    background: {p['paper']};
    border: 1px solid {p['line']};
    border-radius: 15px;
}}
QFrame#raisedCard {{
    background: {p['raised']};
    border: 1px solid {p['line']};
    border-radius: 15px;
}}
QFrame#statusSep {{
    background: {p['line']};
    max-width: 1px;
    min-width: 1px;
}}
QMenuBar {{
    background: {p['base']};
    color: {p['text']};
    padding: 2px 8px;
    border-bottom: 1px solid {p['line']};
    font-size: 12px;
}}
QMenuBar::item {{
    background: transparent;
    padding: 6px 10px;
    border-radius: 3px;
}}
QMenuBar::item:selected {{
    background: {p['raised']};
    color: {p['ink']};
}}
QMenu {{
    background: {p['paper']};
    color: {p['text']};
    border: 1px solid {p['line_strong']};
    border-radius: 3px;
    padding: 6px;
}}
QMenu::item {{
    padding: 7px 28px 7px 12px;
    border-radius: 3px;
}}
QMenu::item:selected {{
    background: {p['accent_wash']};
    color: {p['ink']};
}}
QMenu::separator {{
    height: 1px;
    background: {p['line']};
    margin: 6px 8px;
}}
QStatusBar {{
    background: {p['base']};
    border-top: 1px solid {p['line']};
    min-height: 32px;
    max-height: 32px;
}}
QStatusBar::item {{ border: 0; }}
QPushButton {{
    background: transparent;
    color: {p['ink']};
    border: 1px solid {p['line_strong']};
    border-radius: 3px;
    padding: 0 14px;
    min-height: 34px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton:hover {{
    background: {p['raised']};
}}
QPushButton:pressed {{
    background: {p['selection']};
}}
QPushButton:disabled {{
    color: {p['faint']};
    border-color: {p['line']};
    background: transparent;
}}
QPushButton[variant="primary"] {{
    background: {p['ink']};
    color: {p['paper']};
    border-color: {p['ink']};
}}
QPushButton[variant="primary"]:hover {{
    background: {'#35332F' if not dark else '#3A362F'};
}}
QPushButton[variant="danger"] {{
    color: {p['danger']};
    border-color: {p['danger']};
}}
QPushButton[variant="link"] {{
    border: 0;
    padding: 0 2px;
    min-height: 24px;
    color: {p['accent_ink']};
    background: transparent;
}}
QPushButton[variant="link"]:hover {{
    color: {p['ink']};
    background: transparent;
    text-decoration: underline;
}}
QFrame#statusChip {{
    background: transparent;
    border: 0;
    border-radius: 3px;
}}
QFrame#statusChip[hover="true"] {{
    background: {p['raised']};
}}
QListWidget#settingsNav {{
    background: {p['base']};
    border: 0;
    border-right: 1px solid {p['line']};
    border-radius: 0;
    padding: 18px 8px;
}}
QListWidget#settingsNav::item {{
    padding: 9px 12px;
    border-radius: 3px;
    color: {p['muted']};
    font-size: 12px;
}}
QListWidget#settingsNav::item:selected {{
    background: {p['paper']};
    color: {p['ink']};
    border-left: 2px solid {p['accent']};
}}
QPushButton#statusButton {{
    border: 0;
    background: transparent;
    padding: 3px 7px;
    min-height: 24px;
    color: {p['muted']};
    font-size: 11px;
}}
QPushButton#statusButton:hover {{
    background: {p['raised']};
    color: {p['ink']};
}}
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {p['input']};
    color: {p['ink']};
    border: 1px solid {p['line_strong']};
    border-radius: 3px;
    padding: 0 10px;
    min-height: 34px;
    selection-background-color: {p['accent']};
    selection-color: {p['paper']};
}}
QPlainTextEdit, QTextEdit {{
    padding: 10px;
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 2px solid {p['accent']};
    padding: 0 9px;
}}
QLineEdit:read-only {{
    background: {p['base']};
    color: {p['muted']};
}}
QLineEdit::placeholder {{
    color: {p['faint']};
}}
QComboBox::drop-down {{
    border: 0;
    width: 24px;
}}
QComboBox QAbstractItemView {{
    background: {p['paper']};
    color: {p['text']};
    border: 1px solid {p['line_strong']};
    selection-background-color: {p['accent_wash']};
    selection-color: {p['ink']};
    outline: 0;
}}
QCheckBox {{
    spacing: 8px;
    color: {p['text']};
    font-size: 12px;
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border: 1px solid {p['line_strong']};
    border-radius: 3px;
    background: {p['input']};
}}
QCheckBox::indicator:checked {{
    background: {p['accent']};
    border-color: {p['accent']};
}}
QRadioButton {{
    spacing: 8px;
    color: {p['text']};
    font-size: 12px;
}}
QTableWidget, QTableView {{
    background: {p['paper']};
    alternate-background-color: {p['paper']};
    color: {p['text']};
    border: 1px solid {p['line']};
    border-radius: 15px;
    gridline-color: {p['line']};
    selection-background-color: {p['accent_wash']};
    selection-color: {p['ink']};
    font-size: 12px;
}}
QTableWidget::item, QTableView::item {{
    padding: 6px 8px;
    border-bottom: 1px solid {p['line']};
}}
QHeaderView::section {{
    background: {p['base']};
    color: {p['faint']};
    border: 0;
    border-bottom: 1px solid {p['line']};
    padding: 8px;
    font-size: 10px;
    font-weight: 500;
    text-transform: uppercase;
}}
QListWidget {{
    background: {p['paper']};
    color: {p['text']};
    border: 1px solid {p['line']};
    border-radius: 15px;
    padding: 6px;
    outline: 0;
}}
QListWidget::item {{
    padding: 8px 10px;
    border-radius: 3px;
    min-height: 24px;
}}
QListWidget::item:selected {{
    background: {p['accent_wash']};
    color: {p['ink']};
}}
QListWidget::item:hover {{
    background: {p['raised']};
}}
QScrollArea {{
    border: 0;
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {p['line_strong']};
    border-radius: 3px;
    min-height: 24px;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: {p['line_strong']};
    border-radius: 3px;
    min-width: 24px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0;
}}
QProgressBar {{
    background: {p['line']};
    border: 0;
    border-radius: 3px;
    max-height: 4px;
    min-height: 4px;
    text-align: center;
    color: transparent;
}}
QProgressBar::chunk {{
    background: {p['accent']};
    border-radius: 3px;
}}
QTabWidget::pane {{
    border: 1px solid {p['line']};
    border-radius: 15px;
    background: {p['paper']};
    top: -1px;
}}
QTabBar::tab {{
    background: transparent;
    color: {p['muted']};
    padding: 8px 14px;
    border-bottom: 2px solid transparent;
    font-size: 12px;
}}
QTabBar::tab:selected {{
    color: {p['ink']};
    border-bottom-color: {p['accent']};
}}
QTabBar::tab:hover {{
    color: {p['ink']};
}}
QGroupBox {{
    border: 1px solid {p['line']};
    border-radius: 15px;
    margin-top: 14px;
    padding: 16px 14px 12px 14px;
    color: {p['ink']};
    font-size: 12px;
    font-weight: 500;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 14px;
    padding: 0 6px;
    background: {p['base']};
    color: {p['muted']};
    font-size: 10px;
    text-transform: uppercase;
}}
QToolTip {{
    background: {p['paper']};
    color: {p['ink']};
    border: 1px solid {p['line_strong']};
    border-radius: 3px;
    padding: 6px 8px;
    font-size: 11px;
}}
QMessageBox {{
    background: {p['paper']};
}}
QDialogButtonBox QPushButton {{
    min-width: 88px;
}}
QSplitter::handle {{
    background: {p['line']};
}}
QTextBrowser {{
    background: {p['paper']};
    color: {p['text']};
    border: 1px solid {p['line']};
    border-radius: 3px;
}}
"""


def qss(theme: str) -> str:
    return _qss(DARK if theme == "dark" else LIGHT, dark=theme == "dark")


def web_theme_css(theme: str) -> str:
    """CSS variable override injected into the existing web UI."""
    if theme != "dark":
        return ""
    return """
    :root {
      --surface-base: #1B1A18;
      --surface-raised: #2A2621;
      --surface-paper: #22201D;
      --surface-overlay: #0F0F10;
      --ink: #F4F1EA;
      --text: #D6CFC2;
      --muted: #A8A093;
      --faint: #928A7E;
      --accent: #8B95F0;
      --accent-ink: #A7AEF5;
      --line: rgba(247,245,239,0.14);
      --line-strong: rgba(247,245,239,0.28);
      --terracotta: #D98270;
      --sage: #8FB59A;
      --ochre: #D2A45E;
      --slate: #9AA6B2;
      --plum: #C98FA8;
      --success: #A9D3B2;
      --warning: #E2BC7E;
      --danger: #E8A090;
      --info: #B3BAF7;
      --success-text: #A9D3B2;
      --warning-text: #E2BC7E;
      --danger-text: #E8A090;
      --info-text: #B3BAF7;
      --data-1: #9AA6F2;
      --data-2: #D98270;
      --data-3: #8FB59A;
      --data-4: #D2A45E;
    }
    body { background: var(--surface-base); color: var(--text); }
    .rail, .topbar, .statusbar { background: var(--surface-base); }
    .panel, .figure, .metric-strip, .verdict, .kb-detail, .timeline,
    .recommend, .kb-card, .spot-panel, .prescription-wrap { background: var(--surface-paper); }
    .panel-raised, .verdict-side, .kb-card:hover, .nav-item:hover, .chip:hover { background: var(--surface-raised); }
    .statusbar { display: none; }
    .chart .data-point { stroke: var(--surface-paper); }
    .lens-svg .lens-body { fill: rgba(247,245,239,.08); }
    .lens-svg .ray { opacity: .62; }
    .wf-gap-box { background: repeating-linear-gradient(135deg, transparent 0 7px, rgba(247,245,239,.05) 7px 8px); }
    .zemax-export img { background: #fff; }
    """
