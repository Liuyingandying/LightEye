"""Logging setup and a Windows-friendly exception hook."""
from __future__ import annotations

import logging
import logging.handlers
import sys
import traceback
from pathlib import Path

from . import config

_LOGGER_READY = False


def setup_logging() -> Path:
    global _LOGGER_READY
    config.ensure_dirs()
    log_dir = config.LOG_DIR
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "app.log"
    root = logging.getLogger()
    if _LOGGER_READY:
        return log_file
    root.setLevel(logging.INFO)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    fh = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=2 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    fh.setFormatter(fmt)
    root.addHandler(fh)
    sh = logging.StreamHandler(sys.stderr)
    sh.setFormatter(fmt)
    root.addHandler(sh)
    logging.getLogger("PySide6").setLevel(logging.WARNING)
    _LOGGER_READY = True
    logging.getLogger(__name__).info(
        "%s %s started; python=%s", config.APP_NAME, config.APP_VERSION, sys.version.split()[0]
    )
    return log_file


def install_excepthook(on_error=None) -> None:
    """Log uncaught exceptions and show a recovery dialog if possible."""
    log = logging.getLogger("uncaught")

    def hook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        log.error("Uncaught exception:\n%s", text)
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox
            if QApplication.instance() is not None:
                box = QMessageBox()
                box.setIcon(QMessageBox.Icon.Critical)
                box.setWindowTitle("光眼 · LightEye — 异常")
                box.setText("程序遇到未处理的异常。")
                box.setInformativeText("已写入日志。可以打开日志目录查看详情，或重试当前操作。")
                box.setDetailedText(text[-8000:])
                box.setStandardButtons(QMessageBox.StandardButton.Open | QMessageBox.StandardButton.Close)
                box.button(QMessageBox.StandardButton.Open).setText("打开日志目录")
                box.button(QMessageBox.StandardButton.Close).setText("关闭")
                if box.exec() == QMessageBox.StandardButton.Open:
                    import os
                    os.startfile(str(config.LOG_DIR))  # type: ignore[attr-defined]
        except Exception:
            pass
        if on_error:
            try:
                on_error(text)
            except Exception:
                pass

    sys.excepthook = hook
