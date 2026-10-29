"""Launch the native Qt desktop client."""

from __future__ import annotations

import logging
import os
import shutil
import sys
from pathlib import Path


def _macos_reexec_dock_name(name: str) -> None:
    """Relaunch via a same-directory hardlink so the Dock tooltip is not python3.12.

    Launch Services uses the executable's file name for an unpackaged process.
    A hardlink inside the venv ``bin`` keeps ``pyvenv.cfg`` discovery working.
    """
    if sys.platform != "darwin" or getattr(sys, "frozen", False):
        return
    if os.environ.get("BMAHS_DOCK_NAMED") == "1":
        return
    current = Path(sys.executable)
    if current.name == name:
        os.environ["BMAHS_DOCK_NAMED"] = "1"
        return
    bin_dir = Path(sys.prefix) / "bin"
    named = bin_dir / name
    try:
        bin_dir.mkdir(parents=True, exist_ok=True)
        target = current.resolve()
        if named.exists() and not named.samefile(target):
            named.unlink()
        if not named.exists():
            try:
                os.link(target, named)
            except OSError:
                shutil.copy2(target, named)
                os.chmod(named, 0o755)
        os.environ["BMAHS_DOCK_NAMED"] = "1"
        os.execv(str(named), [str(named), *sys.argv])
    except OSError:
        logging.getLogger("bmahs.desktop").debug("dock name reexec failed", exc_info=True)


def _macos_set_app_name(name: str) -> None:
    """macOS menu bar uses the process/bundle name, which is `python` when unbundled."""
    if sys.platform != "darwin":
        return
    try:
        from AppKit import NSProcessInfo
        from Foundation import NSBundle
    except ImportError:
        return
    try:
        info = NSBundle.mainBundle().infoDictionary()
        if info is not None:
            info["CFBundleName"] = name
            info["CFBundleDisplayName"] = name
            info.setdefault(
                "NSMicrophoneUsageDescription",
                "用于语音输入，把说话内容转成文字发给智能体。",
            )
            info.setdefault("NSAudioCaptureUsageDescription", "用于语音输入录音。")
        NSProcessInfo.processInfo().setProcessName_(name)
    except Exception:  # noqa: BLE001
        logging.getLogger("bmahs.desktop").debug("macos app name failed", exc_info=True)


def _macos_fix_app_menu(name: str) -> None:
    if sys.platform != "darwin":
        return
    try:
        from AppKit import NSApp
    except ImportError:
        return
    try:
        menu = NSApp.mainMenu()
        if menu is None or menu.numberOfItems() < 1:
            return
        item = menu.itemAtIndex_(0)
        if item is None:
            return
        item.setTitle_(name)
        submenu = item.submenu()
        if submenu is not None:
            submenu.setTitle_(name)
    except Exception:  # noqa: BLE001
        logging.getLogger("bmahs.desktop").debug("macos menu title failed", exc_info=True)


def run() -> int:
    from bmahs.desktop.names import APP_DOCK_NAME

    # Before Qt starts the Cocoa app, or the Dock keeps the python3.12 name.
    _macos_reexec_dock_name(APP_DOCK_NAME)
    try:
        from PySide6.QtCore import QCoreApplication, QTimer
        from PySide6.QtWidgets import QApplication
    except ImportError as exc:
        print(
            "未安装桌面依赖。请先执行: pip install -e .\n"
            f"原始错误: {exc}",
            file=sys.stderr,
        )
        return 1

    from bmahs.agent.config import Settings
    from bmahs.agent.locale import set_ui_language
    from bmahs.desktop.names import APP_MENU_NAME, APP_NAME
    from bmahs.desktop.theme import apply_to_app
    from bmahs.desktop.window import MainWindow, make_icon
    from bmahs.logutil import apply_log_settings, install_qt_logging, setup_logging

    settings = Settings.load()
    set_ui_language(settings.app.ui_language)
    setup_logging(enabled=settings.app.log_enabled, level=settings.app.log_level)
    apply_log_settings(enabled=settings.app.log_enabled, level=settings.app.log_level)
    install_qt_logging()
    log = logging.getLogger("bmahs.desktop")
    log.info("starting desktop app")

    _macos_set_app_name(APP_DOCK_NAME)
    if sys.argv:
        sys.argv[0] = APP_MENU_NAME
    QCoreApplication.setApplicationName(APP_MENU_NAME)

    app = QApplication(sys.argv)
    app.setApplicationName(APP_MENU_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName("BMAHS")
    app.setWindowIcon(make_icon())
    app.setStyle("Fusion")
    apply_to_app(settings.app.theme)

    window = MainWindow()
    window.show()
    window.start_bridge()
    _macos_fix_app_menu(APP_MENU_NAME)
    QTimer.singleShot(0, lambda: _macos_fix_app_menu(APP_MENU_NAME))
    code = app.exec()
    log.info("desktop app exit code=%s", code)
    return code
