"""Shared set-up for the Qt window tests: offscreen Qt, a temp data folder, fake prompts.

The tests run without a display (``QT_QPA_PLATFORM=offscreen``) and are
skipped when PySide6 isn't installed.
"""

from __future__ import annotations

import contextlib
import importlib.util
import os
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

HAVE_QT = importlib.util.find_spec("PySide6") is not None


def qt_app() -> Any:
    """Return the shared QApplication (created once, offscreen)."""
    from budgetbuddy.ui.app import application

    return application()


def process(times: int = 3) -> None:
    """Let Qt handle pending events (posted repaints, single-shot timers)."""
    from PySide6.QtWidgets import QApplication

    for _ in range(times):
        QApplication.processEvents()


class FakePrompts:
    """Answers message boxes and file pickers without showing them, and records them."""

    def __init__(self) -> None:
        self.infos: list[str] = []
        self.warnings: list[str] = []
        self.errors: list[str] = []
        self.asked: list[str] = []
        self.answers: list[bool] = []
        self.open_path: Path | None = None
        self.save_path: Path | None = None

    def info(self, text: str, title: str = "") -> None:
        self.infos.append(text)

    def warn(self, text: str, title: str = "") -> None:
        self.warnings.append(text)

    def error(self, text: str, title: str = "") -> None:
        self.errors.append(text)

    def ask(self, text: str, title: str = "", *, ok: str = "OK", danger: bool = False) -> bool:
        self.asked.append(text)
        return self.answers.pop(0) if self.answers else True

    def open_file(self, title: str, filters: str) -> Path | None:
        return self.open_path

    def save_file(self, title: str, filters: str, suggested: str = "") -> Path | None:
        return self.save_path


class QtCase(unittest.TestCase):
    """A test with a temp data folder, an open database and (after :meth:`open`) the main window."""

    month = "2026-01"

    def setUp(self) -> None:
        if not HAVE_QT:
            self.skipTest("PySide6 is not installed")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        saved = {k: os.environ.get(k) for k in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME")}

        def put_back() -> None:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

        self.addCleanup(put_back)
        for var, sub in (("XDG_DATA_HOME", "data"), ("XDG_CONFIG_HOME", "config"), ("XDG_STATE_HOME", "state")):
            os.environ[var] = str(Path(self.tmp.name) / sub)
        from budgetbuddy.db import create_new_db
        from budgetbuddy.model import Store

        self.app = qt_app()
        self.conn = create_new_db()
        self.addCleanup(self._close_db)  # before the temp folder goes: Windows can't delete an open file
        self.store = Store(self.conn)
        self.dialog_errors: list[BaseException] = []
        self.addCleanup(lambda: self.assertEqual(self.dialog_errors, []))

    def open(self, **prefs_over: Any) -> Any:
        """Open the main window on ``self.month`` with the given prefs changes."""
        from budgetbuddy.db import InstanceLock
        from budgetbuddy.prefs import default_prefs
        from budgetbuddy.ui.main import MainWindow
        from budgetbuddy.ui.widgets import Theme

        self.lock = InstanceLock()
        self.lock.acquire()
        prefs = default_prefs()
        prefs["last_viewed_month"] = self.month
        prefs["month_group"] = "section"  # the older tests read the fixed sections; Group by Account has its own
        prefs.update(prefs_over)
        self.theme = Theme(self.app, str(prefs["theme"]), int(prefs["text_size"]))
        self.prompts = FakePrompts()
        self.win = MainWindow(self.conn, prefs, self.lock, self.theme, self.prompts)  # type: ignore[arg-type]
        self.win.resize(1400, 900)
        self.win.show()
        self.win.activateWindow()
        from PySide6.QtTest import QTest

        QTest.qWaitForWindowActive(self.win, 1000)  # real X11 without a window manager may never say so
        process()
        self.addCleanup(self._close)
        return self.win

    def _close_db(self) -> None:
        with contextlib.suppress(Exception):
            self.conn.close()
        lock = getattr(self, "lock", None)
        if lock is not None:
            with contextlib.suppress(Exception):
                lock.release()

    def _close(self) -> None:
        with contextlib.suppress(Exception):
            self.win.close()
        with contextlib.suppress(Exception):
            self.win.deleteLater()
        process()

    def on_dialog(self, action: Callable[[Any], None], kind: Any = None) -> None:
        """Run ``action(dialog)`` once a modal dialog is showing.

        A failing action closes the dialog (so the test can't hang) and its
        error is reported when the test ends. ``kind`` waits for a dialog of that class.
        """
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication

        tries = {"n": 0}

        def poll() -> None:
            dlg = QApplication.activeModalWidget()
            if dlg is None or not dlg.isVisible() or (kind is not None and not isinstance(dlg, kind)):
                tries["n"] += 1
                if tries["n"] < 300:
                    QTimer.singleShot(10, poll)
                return
            try:
                action(dlg)
            except Exception as exc:  # noqa: BLE001 - reported by the test
                self.dialog_errors.append(exc)
                dlg.reject()

        QTimer.singleShot(0, poll)

    def item_of(self, entity_id: int) -> Any:
        """Return the Month table row of ``entity_id``."""
        item = self.win.month_page._item_of(entity_id)
        self.assertIsNotNone(item)
        return item

    def select(self, entity_id: int) -> None:
        """Select ``entity_id``'s row in the Month table."""
        self.assertTrue(self.win.month_page.select_entity(entity_id))
        process(1)

    def rows(self) -> int:
        """Return how many entity rows the Month table shows."""
        tree = self.win.month_page.tree
        total = 0
        for i in range(tree.topLevelItemCount()):
            top = tree.topLevelItem(i)
            total += top.childCount() if top is not None else 0
        return total

    def key(self, widget: Any, key: Any, modifiers: Any = None) -> None:
        """Send a key press to ``widget``."""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        QTest.keyClick(widget, key, modifiers if modifiers is not None else Qt.KeyboardModifier.NoModifier)
        process(2)


def seed_basic(store: Any) -> tuple[Any, Any, Any]:
    """Add a checking account, a card and Rent starting 2026-01; return them."""
    t = {x.name: x.id for x in store.types()}
    chk = store.add_entity({"type_id": t["Checking Account"], "name": "Main Bank", "start_month": "2026-01",
                            "balance": "1000", "balance_as_of": "2026-01"})
    card = store.add_entity({"type_id": t["Credit Card"], "name": "Amex", "start_month": "2026-01",
                             "balance": "0", "balance_as_of": "2026-01", "apr": "20", "due_day": "5",
                             "pay_from": chk.id})
    rent = store.add_entity({"type_id": t["Monthly Expense"], "name": "Rent", "start_month": "2026-01",
                             "amount": "900", "due_day": "1", "pay_from": chk.id})
    return chk, card, rent


def children(widget: Any, kind: Any, text: str | None = None) -> list[Any]:
    """Return the widgets of ``kind`` inside ``widget`` (with button / label ``text`` if given)."""
    found = widget.findChildren(kind)
    if text is None:
        return list(found)
    return [w for w in found if hasattr(w, "text") and w.text() == text]
