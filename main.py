"""Entry point for the 光眼 · LightEye Windows desktop application."""
from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QTimer, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMessageBox, QSplashScreen

from app import config, theme
from app.logging_setup import install_excepthook, setup_logging
from app.settings import SettingsStore
from app.status import StatusService, TaskManager
from app.window import MainWindow
from app.workspace import WorkspaceError, WorkspaceManager

log = logging.getLogger(__name__)


def make_splash(font_family: str) -> QSplashScreen:
    w, h = 660, 340
    pm = QPixmap(w, h)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setBrush(QColor("#ECE9E0"))
    p.setPen(QColor("#D5CFC3"))
    p.drawRoundedRect(0, 0, w - 1, h - 1, 18, 18)
    icon = QPixmap(str(config.RESOURCE_DIR / "icon.png"))
    if not icon.isNull():
        p.drawPixmap(36, 42, icon.scaled(84, 84, Qt.AspectRatioMode.KeepAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation))
    p.setPen(QColor("#201F1D"))
    p.setFont(QFont(font_family, 22, QFont.Weight.DemiBold))
    p.drawText(140, 82, config.APP_NAME)
    p.setPen(QColor("#625F59"))
    p.setFont(QFont("Microsoft YaHei UI", 11))
    p.drawText(142, 110, config.APP_NAME_CN + " · 开源 AI 光学设计平台")
    p.setPen(QColor("#686358"))
    p.setFont(QFont(font_family, 9))
    p.drawText(142, 136, f"Version {config.APP_VERSION} · Build {config.APP_BUILD}")
    p.setPen(QColor("#454036"))
    p.setFont(QFont("Microsoft YaHei UI", 10))
    p.drawText(36, 206, "献给每一位追逐光的人。")
    p.setPen(QColor("#686358"))
    p.setFont(QFont(font_family, 8))
    p.drawText(36, 232, "For everyone who dreams in light.")
    p.setPen(QColor("#D5CFC3"))
    p.drawLine(36, 258, w - 36, 258)
    p.end()
    splash = QSplashScreen(pm)
    splash.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    splash.show()
    splash.showMessage("正在检查工作区…", Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft,
                       QColor("#625F59"))
    QApplication.processEvents()
    return splash


def bootstrap_workspace(settings: SettingsStore) -> WorkspaceManager:
    manager = WorkspaceManager(settings)
    manager.bootstrap()
    return manager


def main() -> int:
    config.configure_runtime()
    parser = argparse.ArgumentParser(description=config.APP_NAME)
    parser.add_argument("--smoke-test", action="store_true", help="start, wait, screenshot and exit")
    parser.add_argument("--screenshot", default="", help="save a window screenshot (smoke test)")
    parser.add_argument("--no-splash", action="store_true", help="skip splash screen")
    args, _ = parser.parse_known_args()
    if args.smoke_test:
        os.environ["ODA_SMOKE_TEST"] = "1"

    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                f"{config.APP_ID}.{config.APP_VERSION}")
        except Exception:
            pass

    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(config.APP_NAME)
    app.setApplicationDisplayName(config.app_title())
    app.setOrganizationName(config.APP_PUBLISHER)
    app.setApplicationVersion(config.APP_VERSION)
    app.setQuitOnLastWindowClosed(True)
    app.setStyle("Fusion")

    setup_logging()
    install_excepthook()
    font_family = theme.load_fonts()
    app.setFont(theme.app_font(font_family, 10))

    splash = None if args.no_splash else make_splash(font_family)
    if splash:
        splash.showMessage("正在读取设置…", Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft,
                           QColor("#625F59"))
        QApplication.processEvents()

    settings = SettingsStore()
    selected_zemax = Path(str(settings.get("zemax.path", "") or ""))
    if selected_zemax.is_file() and selected_zemax.name.lower() == "opticstudio.exe":
        selected_zemax = selected_zemax.parent
    if selected_zemax.is_absolute() and (selected_zemax / "ZOSAPI.dll").is_file():
        os.environ["ZEMAX_DIR"] = str(selected_zemax)
    app.setStyleSheet(theme.qss(theme.resolve_theme(settings.get("general.theme", "light"))))

    if splash:
        splash.showMessage("正在检查工作区…", Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft,
                           QColor("#625F59"))
        QApplication.processEvents()
    try:
        workspace = bootstrap_workspace(settings)
    except Exception as exc:
        log.exception("Workspace bootstrap failed")
        QMessageBox.critical(
            None, "工作区初始化失败",
            f"无法打开或创建默认工作区：\n{exc}\n\n"
            f"请检查 {config.WORKSPACES_DIR} 的读写权限和可用空间。\n日志保存在 {config.LOG_DIR}",
        )
        if splash:
            splash.close()
        return 2

    if splash:
        splash.showMessage("正在检测 OpticStudio / ZOS-API…",
                           Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft,
                           QColor("#625F59"))
        QApplication.processEvents()
    tasks = TaskManager()
    status = StatusService(settings, workspace, tasks)
    status.refresh_zemax()

    # Keep WebEngine data under the app's local data directory.
    try:
        from PySide6.QtWebEngineCore import QWebEngineProfile
        profile = QWebEngineProfile.defaultProfile()
        web_dir = config.LOCAL_APP_DIR / "webengine"
        web_dir.mkdir(parents=True, exist_ok=True)
        profile.setPersistentStoragePath(str(web_dir))
        profile.setCachePath(str(web_dir / "cache"))
        profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
    except Exception:
        log.exception("Failed to configure WebEngine profile")

    if splash:
        splash.showMessage("正在加载界面…", Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft,
                           QColor("#625F59"))
        QApplication.processEvents()
    window = MainWindow(settings, workspace, status, tasks, font_family)
    window.show()
    if splash:
        splash.finish(window)

    if args.smoke_test:
        def finish():
            try:
                if args.screenshot:
                    target = Path(args.screenshot)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    window.grab().save(str(target))
                    log.info("Smoke screenshot saved: %s", target)
                snap = status.snapshot()
                payload = {
                    "app": snap.get("app"),
                    "workspace": snap.get("workspace"),
                    "project": snap.get("project"),
                    "zemax": {k: snap.get("zemax", {}).get(k) for k in ("installed", "version", "running", "state", "label")},
                    "ai": snap.get("ai"),
                    "web_ready": bool(window._web_ready),
                }
                # Real QWebChannel round trip: the live page calls the bridge's
                # contractCall slot (read-only nextQuestion — never writes to
                # the user's project).  Proves web → bridge → service → response.
                if window._web_ready:
                    try:
                        from PySide6.QtCore import QEventLoop

                        def js(script: str, wait_ms: int = 300):
                            box = {}
                            window._web.page().runJavaScript(
                                script, lambda v: box.update(value=v))
                            loop = QEventLoop()
                            QTimer.singleShot(wait_ms, loop.quit)
                            loop.exec()
                            return box.get("value")

                        # stage markers let the report distinguish "bridge
                        # missing" from "slot never returned" honestly
                        kick = (
                            "(() => { try {"
                            "window.__smokeStage = 'kick';"
                            "const b = window.odaDesktop;"
                            "if (!b || !b.contractCall) {"
                            "  window.__smokeStage = 'no-bridge';"
                            "  window.__smokeRT = JSON.stringify({ok:false,error:'no bridge',"
                            "    oda: typeof window.odaDesktop, qt: typeof window.qt,"
                            "    qc: typeof QWebChannel}); return; }"
                            "window.__smokeStage = 'calling';"
                            "b.contractCall('nextQuestion',"
                            "  JSON.stringify({contract:{}, save:false}),"
                            "  (raw) => { window.__smokeStage = 'answered';"
                            "             window.__smokeRT = String(raw); });"
                            "b.getContext((ctx) => { window.__smokeCtx = String(ctx); });"
                            "window.__smokeKeys = Object.keys(b).join(',');"
                            "window.__smokeSig = String(b.contractCall).slice(0, 120);"
                            "window.__smokeStage = 'awaiting';"
                            "} catch (e) { window.__smokeStage = 'throw:' + e; } })()"
                        )
                        js(kick)
                        rt_raw = None
                        for _ in range(10):
                            rt_raw = js("window.__smokeRT || null", 400)
                            if rt_raw:
                                break
                        stage = js("window.__smokeStage || null", 200)
                        ctx_raw = js("window.__smokeCtx || null", 300)
                        try:
                            rt = json.loads(rt_raw) if isinstance(rt_raw, str) and rt_raw else None
                        except (TypeError, ValueError):
                            rt = {"ok": False, "error": "roundtrip unparsable"}
                        payload["qwebchannel_roundtrip"] = {
                            "bridge_present": bool(rt),
                            "ok": bool(rt and rt.get("ok")),
                            "question_key": (rt or {}).get("question", {}).get("key") if rt else None,
                            "stage": str(stage),
                            "ctx_ok": bool(ctx_raw and str(ctx_raw).startswith("{")),
                            "keys": str(js("window.__smokeKeys || null", 200)),
                            "sig": str(js("window.__smokeSig || null", 200))[:120],
                            "raw": (rt_raw if isinstance(rt_raw, str) else str(rt_raw))[:200],
                            "note": "read-only nextQuestion through the live QWebChannel bridge",
                        }
                    except Exception:
                        log.exception("QWebChannel round trip failed")
                        payload["qwebchannel_roundtrip"] = {"ok": False, "error": "exception (see log)"}
                if args.screenshot:
                    smoke_json = Path(args.screenshot).with_suffix(".json")
                else:
                    smoke_json = config.LOCAL_APP_DIR / "smoke.json"
                smoke_json.parent.mkdir(parents=True, exist_ok=True)
                smoke_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                try:
                    print(json.dumps(payload, ensure_ascii=False, indent=2))
                except Exception:
                    pass
            except Exception:
                log.exception("Smoke test failed")
            try:
                window.bridge.clear_dirty()
                window.close()
            except Exception:
                pass
            QTimer.singleShot(300, app.quit)
        QTimer.singleShot(6500, finish)

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
