"""Main window: header (nav, Light / Dark, A− / A+) over the Month, Projections and Settings tabs."""

from __future__ import annotations

import contextlib
import sqlite3
import sys
from collections.abc import Callable
from types import TracebackType
from typing import Any

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QCloseEvent, QKeyEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from budgetbuddy import APP_NAME, SCHEMA_VERSION
from budgetbuddy.applog import log_exception
from budgetbuddy.db import (
    InstanceLock,
    connect,
    dump_app_data,
    export_json,
    list_backups,
    load_app_data_into,
    migrate,
    parse_export,
    quick_check,
    rotate_backups,
)
from budgetbuddy.errors import BookError, BudgetError
from budgetbuddy.importdata import empty_dump, validated_dump
from budgetbuddy.model import Store
from budgetbuddy.paths import backup_path
from budgetbuddy.prefs import MAX_TEXT_SIZE, MIN_TEXT_SIZE, save_prefs
from budgetbuddy.ui.dialogs import (
    ask_month,
    ask_year,
    restore_backup_dialog,
    types_dialog,
)
from budgetbuddy.ui.logic import skipped_text
from budgetbuddy.ui.month_page import MonthPage
from budgetbuddy.ui.palette import THEME_IDS, THEME_LABELS
from budgetbuddy.ui.proj_page import ProjPage
from budgetbuddy.ui.settings_page import SettingsPage
from budgetbuddy.ui.widgets import FocusTips, Prompts, Theme, button, is_typing, label
from budgetbuddy.undo import UndoStack

TABS = ("Month", "Projections", "Settings")


class AppKeys(QObject):
    """Text-size and theme keys everywhere, dialogs included, unless typing (§5.1a, §5.1b)."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.window = window

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() != QEvent.Type.KeyPress or not isinstance(event, QKeyEvent):
            return False
        if not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            return False
        if event.modifiers() & (Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier) and \
                event.key() not in (Qt.Key.Key_Plus,):
            return False
        actions: dict[int, Callable[[], None]] = {
            Qt.Key.Key_Minus: lambda: self.window.bump_text(-1),
            Qt.Key.Key_Plus: lambda: self.window.bump_text(1),
            Qt.Key.Key_Equal: lambda: self.window.bump_text(1),
            Qt.Key.Key_0: self.window.reset_text,
            Qt.Key.Key_T: self.window.toggle_theme,
        }
        action = actions.get(event.key())
        typing = is_typing(QApplication.focusWidget()) or (isinstance(obj, QWidget) and is_typing(obj))
        if action is None or typing:
            return False
        action()
        return True


class MainWindow(QMainWindow):
    """The one window (§5.1).

    Args:
        conn: the open database.
        prefs: the loaded prefs (changed in place and saved on every change).
        lock: the single-instance lock, released on close.
        theme: the app's theme (Light / Dark, text size).
        prompts: message boxes and file pickers; tests pass answering fakes.
    """

    def __init__(self, conn: sqlite3.Connection, prefs: dict[str, Any], lock: InstanceLock, theme: Theme,
                 prompts: Prompts | None = None) -> None:
        super().__init__()
        self.conn = conn
        self.prefs = prefs
        self.lock = lock
        self.theme = theme
        self.store = Store(conn)
        self.undo = UndoStack()
        self.prompts = prompts or Prompts(self)
        self.selected_month: str | None = prefs.get("last_viewed_month")
        self.closed = False
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(900, 600)
        central = QWidget()
        central.setObjectName("Page")
        box = QVBoxLayout(central)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addWidget(self._header())
        self.stack = QStackedWidget()
        box.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.month_page = MonthPage(self)
        self.proj_page = ProjPage(self)
        self.settings_page = SettingsPage(self)
        for page in (self.month_page, self.proj_page, self.settings_page):
            self.stack.addWidget(page)
        self._shortcuts()
        self.keys = AppKeys(self)
        self.focus_tips = FocusTips(self)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.installEventFilter(self.keys)
            app.installEventFilter(self.focus_tips)
        theme.changed.connect(self._theme_changed)
        self._sync_header()
        self._restore_geometry()
        self.select_tab(0)

    # -- header ---------------------------------------------------------------
    def _header(self) -> QFrame:
        header = QFrame()
        header.setObjectName("Header")
        row = QHBoxLayout(header)
        row.setContentsMargins(22, 12, 22, 12)
        row.setSpacing(10)
        logo = QLabel("B")
        logo.setObjectName("Logo")
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setFixedSize(logo.fontMetrics().height() * 2 + 4, logo.fontMetrics().height() * 2 + 4)
        self.logo = logo
        title = QLabel(APP_NAME)
        title.setObjectName("AppTitle")
        row.addWidget(logo)
        row.addWidget(title)
        row.addSpacing(26)
        self.nav = QButtonGroup(self)
        self.nav.setExclusive(True)
        self.nav_buttons: list[QPushButton] = []
        for i, text in enumerate(TABS):
            b = QPushButton(text)
            b.setObjectName("NavButton")
            b.setCheckable(True)
            b.setAutoDefault(False)
            b.setToolTip(f"{text} (Ctrl+{i + 1})")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self.nav.addButton(b, i)
            self.nav_buttons.append(b)
            row.addWidget(b)
        self.nav.idClicked.connect(self.select_tab)
        row.addStretch(1)
        self.theme_group = QButtonGroup(self)
        self.theme_buttons: dict[str, QPushButton] = {}
        for i, tid in enumerate(THEME_IDS):
            b = QPushButton(THEME_LABELS[tid])
            b.setCheckable(True)
            b.setAutoDefault(False)
            b.setProperty("segment", "left" if i == 0 else "right")
            b.setToolTip("Light or Dark colors, everywhere at once. Ctrl+T switches.")
            self.theme_group.addButton(b, i)
            self.theme_buttons[tid] = b
            row.addWidget(b)
            if i == 0:
                row.addSpacing(-row.spacing())
        self.theme_group.idClicked.connect(lambda i: self.set_theme(THEME_IDS[i]))
        row.addSpacing(14)
        self.btn_smaller = button("A−", "Smaller text (Ctrl+−)", lambda: self.bump_text(-1))
        self.btn_reset = button("A", "Reset text size (Ctrl+0)", self.reset_text)
        self.btn_larger = button("A+", "Larger text (Ctrl++)", lambda: self.bump_text(1))
        for b in (self.btn_smaller, self.btn_reset, self.btn_larger):
            b.setProperty("flat", True)
            row.addWidget(b)
        self.size_label = label("", "caption")
        self.size_label.setToolTip("Text size in points (8–32).")
        row.addWidget(self.size_label)
        return header

    def _sync_header(self) -> None:
        self.theme_buttons[self.theme.theme].setChecked(True)
        self.btn_smaller.setEnabled(self.theme.size > MIN_TEXT_SIZE)
        self.btn_larger.setEnabled(self.theme.size < MAX_TEXT_SIZE)
        self.size_label.setText(f"{self.theme.size} pt")
        fm = self.logo.fontMetrics()
        self.logo.setFixedSize(fm.height() * 2 + 4, fm.height() * 2 + 4)

    def _theme_changed(self) -> None:
        self.prefs["theme"] = self.theme.theme
        self.prefs["text_size"] = self.theme.size
        save_prefs(self.prefs)
        self._sync_header()

    def set_theme(self, theme: str) -> None:
        """Use Light or Dark."""
        self.theme.set_theme(theme)

    def toggle_theme(self) -> None:
        """Ctrl+T: switch Light / Dark."""
        self.theme.toggle()

    def bump_text(self, delta: int) -> None:
        """A− / A+: one point smaller or larger (8–32)."""
        self.theme.bump(delta)

    def reset_text(self) -> None:
        """Back to the default text size."""
        self.theme.reset_size()

    def select_tab(self, index: int) -> None:
        """Show the Month (0), Projections (1) or Settings (2) tab."""
        self.stack.setCurrentIndex(index)
        self.nav_buttons[index].setChecked(True)

    def current_tab(self) -> int:
        """Return the index of the tab shown."""
        return self.stack.currentIndex()

    # -- keys -----------------------------------------------------------------
    def _shortcuts(self) -> None:
        def add(seq: str, action: Callable[[], None]) -> None:
            sc = QShortcut(QKeySequence(seq), self)
            sc.activated.connect(action)

        add("Ctrl+Z", self.undo_last)
        add("Ctrl+1", lambda: self._tab_key(0))
        add("Ctrl+2", lambda: self._tab_key(1))
        add("Ctrl+3", lambda: self._tab_key(2))
        add("Ctrl+N", self._add_key)
        add("Alt+Left", lambda: self.month_step(-1))
        add("Alt+Right", lambda: self.month_step(1))
        add("Ctrl+Shift+A", self._audit_key)

    def _blocked(self) -> bool:
        return is_typing(QApplication.focusWidget()) or QApplication.activeModalWidget() is not None

    def _tab_key(self, index: int) -> None:
        if not self._blocked():
            self.select_tab(index)

    def _add_key(self) -> None:
        if not self._blocked() and self.current_tab() == 0:
            self.month_page.add()

    def month_step(self, delta: int) -> None:
        """Alt+Left / Alt+Right: previous / next month (Month tab only)."""
        if not self._blocked() and self.current_tab() == 0:
            self.month_page.step(delta)

    def _audit_key(self) -> None:
        if not self._blocked() and self.current_tab() == 0:
            self.month_page.toggle_audit()

    def undo_last(self) -> None:
        """Ctrl+Z: undo the last action of this session."""
        if self._blocked():
            return
        if self.undo.undo():
            self.refresh_all()
        else:
            QApplication.beep()

    # -- refresh --------------------------------------------------------------
    def refresh_projections(self) -> None:
        """Redraw the Projections tab (it may not exist yet during start-up)."""
        page = getattr(self, "proj_page", None)
        if page is not None:
            page.refresh()

    def refresh_all(self) -> None:
        """Redraw the Month and Projections tabs from the database."""
        self.month_page.refresh()

    # -- settings actions -----------------------------------------------------
    def browse_book(self) -> None:
        """Choose a GnuCash book and save its path."""
        path = self.prompts.open_file("GnuCash book", "GnuCash (*.gnucash);;SQLite (*.sqlite *.db);;All files (*)")
        if path is None:
            return
        self.settings_page.book.setText(str(path))
        self.save_book_path()

    def save_book_path(self) -> None:
        """Save the typed book path and say how many accounts can be imported."""
        path = self.settings_page.book.text().strip()
        try:
            self.store.update_settings(gnucash_book=path)
        except BudgetError as exc:
            self.fail(exc)
            return
        if not path:
            return
        from budgetbuddy.gnucash import Book

        try:
            book = Book(path)
        except BookError as exc:
            self.prompts.error(str(exc))
            return
        n = len(book.step1_accounts())
        book.close()
        self.prompts.info(f"Book saved. {n} checking/card/loan account(s) can be imported.\n"
                          "Use Import from GnuCash… to scan them into the selected month.")

    def change_start_month(self) -> None:
        """Pick another month to show."""
        month = ask_month(self, self.selected_month)
        if month:
            self.month_page.set_month(month)

    def import_gnucash(self) -> None:
        """Open the Import from GnuCash wizard (one undo step for the whole import)."""
        from budgetbuddy.ui.wizard import import_from_gnucash

        with self.undo.action(self.conn):
            import_from_gnucash(self)
        self.refresh_all()

    def open_types(self) -> None:
        """Open the Types dialog (one undo step)."""
        with self.undo.action(self.conn):
            types_dialog(self, self.store, self.refresh_all)
        self.refresh_all()

    def export_json(self) -> None:
        """Export all data to a JSON file."""
        self.prompts.info("The export file includes notes.", "Export")
        path = self.prompts.save_file("Export JSON", "JSON (*.json);;All files (*)", "budgetbuddy.json")
        if path is None:
            return
        try:
            export_json(self.conn, path)
        except OSError as exc:
            self.fail(exc)

    def import_json(self) -> None:
        """Replace all data from a JSON export, after a confirmation (not undoable)."""
        path = self.prompts.open_file("Import JSON", "JSON (*.json);;All files (*)")
        if path is None:
            return
        try:
            migrated = validated_dump(parse_export(path.read_text(encoding="utf-8")))
        except (OSError, BudgetError, ValueError) as exc:
            self.prompts.error(str(exc))
            return
        healthy = quick_check(self.conn)
        extra = ("A backup of the current database is made first." if healthy
                 else "The current database failed an integrity check, so it will not be backed up.")
        if not self.prompts.ask(f"Import replaces everything. This cannot be undone. {extra}", "Import JSON",
                                ok="Import", danger=True):
            return
        self._replace_data(lambda: load_app_data_into(self.conn, migrated), healthy)

    def reset_all(self) -> None:
        """Empty every item, amount, status and note, after a backup."""
        healthy = quick_check(self.conn)
        note = ("A backup is made first (Settings → Restore backup… brings it back)." if healthy
                else "The database failed an integrity check, so no backup can be made.")
        if not self.prompts.ask("Delete ALL items, amounts, Paid/Due and notes and start empty?\n\n" + note,
                                "Reset all data", ok="Delete everything", danger=True):
            return
        self._replace_data(lambda: load_app_data_into(self.conn, empty_dump()), healthy)

    def restore_backup(self) -> None:
        """Replace the database with a chosen backup (not undoable)."""
        backups = list_backups()
        if not backups:
            self.prompts.info("No backups yet.")
            return
        n = restore_backup_dialog(self, backups, self.prompts)
        if n is None:
            return
        try:
            src = connect(backup_path(n), readonly=True)
            data = dump_app_data(src)
            src.close()
            if int(data["schema_version"]) > SCHEMA_VERSION:
                raise BudgetError("That backup is from a newer version.")
        except Exception as exc:  # noqa: BLE001 - nothing was changed; report it
            self.fail(exc)
            return

        def write() -> None:
            load_app_data_into(self.conn, data)
            if int(data["schema_version"]) < SCHEMA_VERSION:
                migrate(self.conn)

        self._replace_data(write, quick_check(self.conn))

    def _replace_data(self, write: Callable[[], None], healthy: bool) -> None:
        try:
            if healthy:
                rotate_backups(self.conn)
            write()
            self.conn.commit()
            self.undo.clear()
            self.store = Store(self.conn)
        except Exception as exc:  # noqa: BLE001 - roll back any failure, then report it
            self.conn.rollback()
            self.fail(exc)
            return
        self.data_replaced()

    def data_replaced(self) -> None:
        """JSON import / Reset / Restore: clear findings and redraw everything (§6.4)."""
        self.settings_page.reload()
        self.month_page.audit.clear()
        self.month_page.fill_months()
        self.refresh_all()
        self.prompts.info("Data replaced.")

    def import_sheet(self) -> None:
        """Import a .ods budget spreadsheet (one sheet per month), after a backup."""
        from budgetbuddy.sheet_import import apply_plan, plan_from_file, year_from_name

        path = self.prompts.open_file("Import budget spreadsheet",
                                      "OpenDocument spreadsheet (*.ods);;All files (*)")
        if path is None:
            return
        # §1.1: never fall back to the clock's year; ask when the name has none.
        year = year_from_name(str(path))
        if year is None:
            year = ask_year(self, path)
            if year is None:
                return
        try:
            plan = plan_from_file(str(path), self.store, year)
        except BudgetError as exc:
            self.prompts.error(str(exc))
            return
        kinds: dict[str, int] = {}
        for item in plan.items:
            kinds[item.kind] = kinds.get(item.kind, 0) + 1
        summary = ", ".join(f"{n} {k}" for k, n in kinds.items())
        if not self.prompts.ask(
            f"Add {len(plan.items)} items from {plan.first} to {plan.last} ({summary})?\n\n"
            "Items whose name already exists are kept as they are. A backup is made first. "
            "Balances aren't in the spreadsheet: set them with Edit afterwards." + skipped_text(plan.skipped),
            "Import budget spreadsheet", ok="Import",
        ):
            return
        try:
            if quick_check(self.conn):
                rotate_backups(self.conn)
            counts = apply_plan(self.store, plan)  # puts every table back when it fails part-way
        except Exception as exc:  # noqa: BLE001 - nothing was kept; report it
            self.conn.rollback()
            self.refresh_all()
            if isinstance(exc, BudgetError):
                self.prompts.error(str(exc))
            else:
                self.fail(exc)
            return
        # Like JSON import, a spreadsheet import isn't an undo step (a backup is made instead).
        self.undo.clear()
        self.month_page.audit.clear()
        moved = ""
        if not self.selected_month or self.selected_month < plan.first:
            self.month_page.set_month(plan.first)
            moved = f"\n\nShowing {plan.first}, the first imported month."
        else:
            self.month_page.fill_months()
            self.refresh_all()
        self.prompts.info(f"Added {counts['created']} items ({counts['reused']} already existed).{moved}")

    # -- start-up and close ---------------------------------------------------
    def maybe_first_run_month(self) -> bool:
        """Ask for the start month on first run; False when cancelled (the app then exits)."""
        if self.selected_month:
            return True
        month = ask_month(self)
        if month is None:
            return False
        self.month_page.set_month(month)
        return True

    def fail(self, exc: BaseException) -> None:
        """Log an unexpected error and say so."""
        with contextlib.suppress(OSError):
            log_exception(exc)
        self.prompts.error("Something went wrong — details in the log")

    def _restore_geometry(self) -> None:
        screen = self.screen().availableGeometry() if self.screen() is not None else None
        width, height = 1320, 860
        if screen is not None:
            width, height = min(width, screen.width() - 40), min(height, screen.height() - 60)
        self.resize(width, height)

    def closeEvent(self, event: QCloseEvent) -> None:
        self.shutdown()
        super().closeEvent(event)

    def shutdown(self) -> None:
        """Close the database and release the lock (once)."""
        if self.closed:
            return
        self.closed = True
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.removeEventFilter(self.keys)
            app.removeEventFilter(self.focus_tips)
        with contextlib.suppress(sqlite3.Error):
            self.conn.close()
        with contextlib.suppress(OSError):
            self.lock.release()


def install_excepthook(window: MainWindow) -> None:
    """Log an exception a slot didn't handle and show a short message instead of a traceback."""

    def hook(kind: type[BaseException], exc: BaseException, tb: TracebackType | None) -> None:
        with contextlib.suppress(OSError):
            log_exception(exc)
        with contextlib.suppress(Exception):
            window.store.conn.rollback()
        window.prompts.error("Something went wrong — details in the log")

    sys.excepthook = hook
