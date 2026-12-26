"""Create the Qt application and run the main window (shell)."""

from __future__ import annotations

import os
import sqlite3
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QMessageBox

from budgetbuddy import APP_NAME
from budgetbuddy.db import InstanceLock
from budgetbuddy.ui.main import MainWindow, install_excepthook
from budgetbuddy.ui.widgets import Theme


def application() -> QApplication:
    """Return the running QApplication, creating it (DPI-aware, Fusion style) if needed.

    High-DPI scaling is on by default in Qt 6; the rounding policy is set to
    pass fractional scale factors through so 125 % / 150 % screens stay sharp
    (§5.1a: fonts are in points and follow the screen's DPI).
    """
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    app = QApplication([APP_NAME])
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setStyle("Fusion")
    return app


def message(text: str, *, question: bool = False, warn: bool = False) -> bool:
    """Show a start-up message before the window exists; True for Yes on a question."""
    application()
    if question:
        icon = QMessageBox.Icon.Warning if warn else QMessageBox.Icon.Question
        box = QMessageBox(icon, APP_NAME, text, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No if warn else QMessageBox.StandardButton.Yes)
        return box.exec() == QMessageBox.StandardButton.Yes
    if warn:
        QMessageBox.critical(None, APP_NAME, text)
    else:
        QMessageBox.information(None, APP_NAME, text)
    return False


def startup_theme(prefs: dict[str, Any]) -> Theme:
    """Apply the saved theme and text size, so start-up messages already use them (§8)."""
    return Theme(application(), str(prefs.get("theme") or "light"), int(prefs.get("text_size") or 11))


def run_app(*, conn: sqlite3.Connection, prefs: dict[str, Any], lock: InstanceLock) -> int:
    """Show the main window and run until it closes; returns the exit code."""
    app = application()
    theme = startup_theme(prefs)
    window = MainWindow(conn, prefs, lock, theme)
    install_excepthook(window)
    if not window.maybe_first_run_month():
        window.shutdown()
        return 0
    window.show()
    code = app.exec()
    window.shutdown()
    return int(code)
