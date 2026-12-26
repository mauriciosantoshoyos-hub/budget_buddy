"""The Settings tab: book path, audit settings, data tools, imports, shortcuts (§5.1)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from budgetbuddy.errors import BudgetError
from budgetbuddy.ui.logic import SHORTCUTS, audit_setting_texts
from budgetbuddy.ui.widgets import Card, button, label, muted

if TYPE_CHECKING:
    from budgetbuddy.ui.main import MainWindow

AUDIT_FIELDS = (
    ("match_window_days", "Match window (days)",
     "Days either side of the due date a GnuCash transaction can match (0–31)."),
    ("tolerance_pct", "Tolerance %", "Amount drift only beyond max(this % of the amount, the $ below). 0–100."),
    ("tolerance_abs", "Tolerance $", "Minimum drift in dollars before it's reported."),
    ("stale_months", "Stale months", "Flag a monthly item with no GnuCash match in this many months (1–24)."),
)


class SettingsPage(QWidget):
    """Everything on the Settings tab; scrolls when large text makes it tall (§5.1a)."""

    def __init__(self, host: MainWindow) -> None:
        super().__init__()
        self.setObjectName("Page")
        self.host = host
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(self.scroll_area)
        inner = QWidget()
        inner.setObjectName("Page")
        self.scroll_area.setWidget(inner)
        box = QVBoxLayout(inner)
        box.setContentsMargins(24, 18, 24, 24)
        box.setSpacing(14)
        box.addWidget(label("Settings", "title"))
        box.addWidget(muted("Light / Dark and the text size (A− / A+) are in the header and are remembered."))
        columns = QHBoxLayout()
        columns.setSpacing(14)
        left = QVBoxLayout()
        left.setSpacing(14)
        right = QVBoxLayout()
        right.setSpacing(14)
        left.addWidget(self._book_card())
        left.addWidget(self._audit_card())
        left.addWidget(self._import_card())
        left.addStretch(1)
        right.addWidget(self._data_card())
        right.addWidget(self._shortcuts_card())
        right.addStretch(1)
        columns.addLayout(left, 1)
        columns.addLayout(right, 1)
        box.addLayout(columns)
        box.addStretch(1)

    # -- cards ----------------------------------------------------------------
    def _book_card(self) -> Card:
        card = Card("GnuCash book", "BudgetBuddy reads your GnuCash SQLite book to set itself up and to audit "
                    "each month. It never writes to it.")
        row = QHBoxLayout()
        self.book = QLineEdit(self.host.store.settings().get("gnucash_book") or "")
        self.book.setPlaceholderText("/path/to/books.gnucash")
        self.book.setToolTip("SQLite GnuCash book. The app never writes to it.")
        self.book.returnPressed.connect(self.host.save_book_path)
        row.addWidget(self.book, 1)
        row.addWidget(button("Browse…", "Choose a .gnucash SQLite book.", self.host.browse_book))
        row.addWidget(button("Save path", "Save the typed book path.", self.host.save_book_path, primary=True))
        card.body.addLayout(row)
        return card

    def _audit_card(self) -> Card:
        card = Card("Audit", "How BudgetBuddy matches your plan to the book. Each field saves when you press "
                    "Enter or leave it.")
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        current = audit_setting_texts(self.host.store.settings())
        self.fields: dict[str, QLineEdit] = {}
        self.last: dict[str, str] = {}
        for i, (key, text, tip) in enumerate(AUDIT_FIELDS):
            entry = QLineEdit(current[key])
            entry.setToolTip(tip)
            entry.setMaximumWidth(entry.fontMetrics().horizontalAdvance("0000000000") + 24)
            entry.returnPressed.connect(lambda k=key: self.save_audit_setting(k))
            entry.installEventFilter(self)
            self.fields[key] = entry
            self.last[key] = current[key]
            grid.addWidget(label(text), i // 2, (i % 2) * 2)
            grid.addWidget(entry, i // 2, (i % 2) * 2 + 1)
        grid.setColumnStretch(4, 1)
        card.body.addLayout(grid)
        self.err = label("", "error", wrap=True)
        card.body.addWidget(self.err)
        return card

    def _data_card(self) -> Card:
        card = Card("Your data", "Everything lives in one database with three rotating backups.")
        grid = QGridLayout()
        grid.setSpacing(8)
        items = (
            ("Types…", "Add, rename, or remove types.", self.host.open_types, "edit"),
            ("Change start month…", "Change the month BudgetBuddy starts on (YYYY-MM).",
             self.host.change_start_month, "edit"),
            ("Export JSON…", "Export all data to JSON (includes notes).", self.host.export_json, "tool"),
            ("Import JSON…", "Replace all data from a JSON export.", self.host.import_json, "tool"),
            ("Restore backup…", "Restore a rotated database backup.", self.host.restore_backup, "tool"),
        )
        for i, (text, tip, action, tone) in enumerate(items):
            grid.addWidget(button(text, tip, action, tone=tone), i // 2, i % 2)
        reset = button("Reset all data…", "Delete every item, amount, status and note and start empty. "
                       "A backup is made first.", self.host.reset_all, danger=True)
        grid.addWidget(reset, 2, 1)
        card.body.addLayout(grid)
        return card

    def _import_card(self) -> Card:
        card = Card("Import", "Bring in what you already have. Each import is added to what's here.")
        row = QHBoxLayout()
        row.addWidget(button("Import from GnuCash…",
                             "Scan the book and add checking, cards, loans, bills and income for the selected month.",
                             self.host.import_gnucash, tone="tool"))
        row.addWidget(button("Import budget spreadsheet…",
                             "Read a .ods budget with one sheet per month (January … December) and add every row: "
                             "bills, loans, cards, card charges and income, with each month's amount, Paid/Due "
                             "and notes.", self.host.import_sheet, tone="tool"))
        row.addStretch(1)
        card.body.addLayout(row)
        return card

    def _shortcuts_card(self) -> Card:
        card = Card("Keyboard shortcuts", "Everything works without a mouse. Shortcuts don't fire while you type "
                    "in a field.")
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)
        for i, (keys, what) in enumerate(SHORTCUTS):
            caps = QHBoxLayout()
            caps.setSpacing(4)
            for part in keys.split(" / "):
                caps.addWidget(label(part, "kbd"))
            caps.addStretch(1)
            grid.addLayout(caps, i, 0)
            grid.addWidget(label(what), i, 1)
        grid.setColumnStretch(1, 1)
        card.body.addLayout(grid)
        self.shortcuts_text = "\n".join(f"{k} — {v}" for k, v in SHORTCUTS)
        return card

    # -- audit settings -------------------------------------------------------
    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.FocusOut:
            for key, entry in self.fields.items():
                if entry is obj:
                    self.save_audit_setting(key)
        return False

    def save_audit_setting(self, key: str) -> None:
        """Validate and save one audit field (Enter or focus-out); marks findings out of date."""
        raw = self.fields[key].text().strip()
        if raw == self.last[key]:
            return
        try:
            self.host.store.update_settings(**{key: raw})
        except BudgetError as exc:
            self.err.setText(str(exc))
            return
        self.err.setText("")
        self.last[key] = raw
        self.host.month_page.audit.data_changed(self.host.selected_month)

    def reload(self) -> None:
        """Show the stored Settings again after the data was replaced."""
        stored = self.host.store.settings()
        for key, text in audit_setting_texts(stored).items():
            self.fields[key].setText(text)
            self.last[key] = text
        self.err.setText("")
        self.book.setText(stored.get("gnucash_book") or "")

    def scroll_to_bottom(self) -> None:
        """Scroll to the end (tests check the page scrolls at large text)."""
        bar = self.scroll_area.verticalScrollBar()
        bar.setValue(bar.maximum())

