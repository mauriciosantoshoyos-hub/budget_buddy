"""Small modal dialogs: start month, year, types, restore, past months, notes,
deactivate, bi-weekly paychecks and the Add type picker (§5).

Each dialog is a :class:`~budgetbuddy.ui.widgets.Dialog`; the ``ask_*`` /
``*_dialog`` functions open one, wait for it and return the answer.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QFormLayout,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QRadioButton,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from budgetbuddy import paychecks
from budgetbuddy.errors import BudgetError, ValidationError
from budgetbuddy.model import KINDS, Entity, Store
from budgetbuddy.money import parse_money
from budgetbuddy.months import YEAR_MAX, YEAR_MIN, parse_month
from budgetbuddy.ui.logic import KIND_LABELS, month_title, parse_year, plain_money
from budgetbuddy.ui.widgets import Dialog, Prompts, button, label, muted
from budgetbuddy.undo import capture, restore


def _error() -> Any:
    lbl = label("", "error", wrap=True)
    return lbl


class MonthDialog(Dialog):
    """Ask which month to start on (first run, Change start month…) (§5.1)."""

    def __init__(self, parent: QWidget | None, initial: str | None) -> None:
        super().__init__(parent, "Start month", scroll=False)
        self.month: str | None = None
        self.body.addWidget(label("Which month should BudgetBuddy start on?", "heading"))
        self.body.addWidget(muted("Type it as YYYY-MM. BudgetBuddy never reads today's date, so pick any month."))
        self.entry = QLineEdit(initial or "")
        self.entry.setPlaceholderText("YYYY-MM")
        self.entry.setToolTip("Start month as YYYY-MM.")
        self.body.addWidget(self.entry)
        self.err = _error()
        self.body.addWidget(self.err)
        self.set_buttons("Save", self.save, primary_tip="Save the start month (Ctrl+Enter).")
        self.fit(440)
        self.entry.setFocus()

    def save(self) -> None:
        """Check the month and close with it."""
        try:
            self.month = parse_month(self.entry.text().strip())
        except ValidationError as exc:
            self.err.setText(str(exc))
            return
        self.accept()


def ask_month(parent: QWidget | None, initial: str | None = None) -> str | None:
    """Return the chosen start month, or None when cancelled."""
    dlg = MonthDialog(parent, initial)
    return dlg.month if dlg.exec() else None


class YearDialog(Dialog):
    """Ask which year a budget spreadsheet is for; the field starts empty (§1.1)."""

    def __init__(self, parent: QWidget | None, path: str | Path) -> None:
        super().__init__(parent, "Spreadsheet year", scroll=False)
        self.year: int | None = None
        self.body.addWidget(label(f"Which year is {Path(path).name} for?", "heading", wrap=True))
        self.body.addWidget(muted("YYYY (its file name has no year)"))
        self.entry = QLineEdit()
        self.entry.setPlaceholderText("YYYY")
        self.entry.setToolTip("Year of the month sheets, e.g. 2026.")
        self.body.addWidget(self.entry)
        self.err = _error()
        self.body.addWidget(self.err)
        self.set_buttons("Import", self.save, primary_tip="Read the spreadsheet for this year (Ctrl+Enter).")
        self.fit(440)
        self.entry.setFocus()

    def save(self) -> None:
        """Check the year and close with it."""
        year = parse_year(self.entry.text())
        if year is None:
            self.err.setText(f"Year must be {YEAR_MIN}–{YEAR_MAX}.")
            return
        self.year = year
        self.accept()


def ask_year(parent: QWidget | None, path: str | Path) -> int | None:
    """Return the spreadsheet's year (1900–2999), or None when cancelled."""
    dlg = YearDialog(parent, path)
    return dlg.year if dlg.exec() else None


class TypesDialog(Dialog):
    """Add, rename or remove types (§4.0); Cancel puts everything back."""

    def __init__(self, parent: QWidget | None, store: Store, on_change: Callable[[], None]) -> None:
        super().__init__(parent, "Types", scroll=False)
        self.store = store
        self.on_change = on_change
        self.opened = capture(store.conn)
        self.body.addWidget(label("Types", "heading"))
        self.body.addWidget(muted("Kinds are fixed; a type is your label on a kind. Expense and income types "
                                  "carry the frequency."))
        self.tree = QTreeWidget()
        self.tree.setRootIsDecorated(False)
        self.tree.setHeaderLabels(["Name", "Kind", "Frequency"])
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.setMinimumHeight(240)
        self.tree.currentItemChanged.connect(lambda *_: self._picked())
        self.body.addWidget(self.tree, 1)
        form = QFormLayout()
        self.name = QLineEdit()
        self.kind = QComboBox()
        self.kind.addItems(list(KINDS))
        self.kind.setCurrentText("expense")
        self.freq = QComboBox()
        self.freq.addItems(["monthly", "yearly", ""])
        form.addRow("Name", self.name)
        form.addRow("Kind", self.kind)
        form.addRow("Frequency", self.freq)
        self.body.addLayout(form)
        self.err = _error()
        self.body.addWidget(self.err)
        extra = [
            button("Add", "Add a type from the form.", self.add, primary=True),
            button("Rename", "Rename the selected type.", self.rename, tone="edit"),
            button("Remove", "Remove the selected type if unused.", self.remove, danger=True),
        ]
        self.set_buttons("Save", self.accept, primary_tip="Keep the changes (Ctrl+Enter).", extra=extra)
        self.cancel_button.setToolTip("Discard every change made in this dialog (Escape).")
        self.fill()
        self.resize(640, 520)

    def fill(self) -> None:
        """List the types."""
        self.tree.clear()
        for t in self.store.types():
            item = QTreeWidgetItem([t.name, t.kind, t.frequency or "—"])
            item.setData(0, Qt.ItemDataRole.UserRole, t.id)
            self.tree.addTopLevelItem(item)

    def _picked(self) -> None:
        item = self.tree.currentItem()
        if item is not None:
            self.name.setText(item.text(0))

    def _selected_id(self) -> int | None:
        item = self.tree.currentItem()
        return None if item is None else int(item.data(0, Qt.ItemDataRole.UserRole))

    def _run(self, action: Callable[[], object]) -> None:
        try:
            action()
        except (ValidationError, BudgetError) as exc:
            self.err.setText(str(exc))
            return
        self.err.setText("")
        self.fill()
        self.on_change()

    def add(self) -> None:
        """Add a type from the form."""
        kind = self.kind.currentText()
        freq = (self.freq.currentText().strip() or None) if kind in ("expense", "income") else None
        self._run(lambda: self.store.add_type(self.name.text(), kind, freq))

    def rename(self) -> None:
        """Rename the selected type."""
        tid = self._selected_id()
        if tid is not None:
            self._run(lambda: self.store.update_type(tid, name=self.name.text()))

    def remove(self) -> None:
        """Remove the selected type (refused while it's in use)."""
        tid = self._selected_id()
        if tid is not None:
            self._run(lambda: self.store.delete_type(tid))

    def reject(self) -> None:
        """Cancel: put every table back as it was when the dialog opened (§5.2)."""
        if capture(self.store.conn) != self.opened:
            restore(self.store.conn, self.opened)
            self.on_change()
        super().reject()


def types_dialog(parent: QWidget | None, store: Store, on_change: Callable[[], None]) -> bool:
    """Open the Types dialog; True when closed with Save."""
    return bool(TypesDialog(parent, store, on_change).exec())


class RestoreDialog(Dialog):
    """Pick a backup to restore (§5.1 Restore backup…)."""

    def __init__(self, parent: QWidget | None, backups: Sequence[dict[str, Any]], prompts: Prompts) -> None:
        super().__init__(parent, "Restore backup")
        self.prompts = prompts
        self.chosen: int | None = None
        self.body.addWidget(label("Restore a backup", "heading"))
        self.body.addWidget(muted("Restoring replaces the database. This cannot be undone."))
        self.group = QButtonGroup(self)
        first_usable: QRadioButton | None = None
        for item in backups:
            when = datetime.fromtimestamp(item["mtime"], tz=UTC).strftime("%Y-%m-%d %H:%M UTC")
            text = f"Backup {item['n']} — {when} — {item['entity_count']} entities"
            if not item["usable"]:
                text += f" ({item['reason']})"
            radio = QRadioButton(text)
            radio.setEnabled(bool(item["usable"]))
            self.group.addButton(radio, int(item["n"]))
            self.body.addWidget(radio)
            if item["usable"] and first_usable is None:
                first_usable = radio
        if first_usable is not None:
            first_usable.setChecked(True)
        self.body.addStretch(1)
        self.set_buttons("Restore", self.save,
                         primary_tip="Replace the database with the selected backup (Ctrl+Enter).")
        self.fit(560)

    def save(self) -> None:
        """Confirm and close with the chosen backup number."""
        n = self.group.checkedId()
        if n <= 0:
            return
        if not self.prompts.ask(
            "Restoring replaces the database. This cannot be undone. A backup of the current database "
            "is made first when it passes an integrity check.", "Restore backup", ok="Restore", danger=True,
        ):
            return
        self.chosen = n
        self.accept()


def restore_backup_dialog(parent: QWidget | None, backups: Sequence[dict[str, Any]], prompts: Prompts) -> int | None:
    """Return the backup number to restore, or None."""
    dlg = RestoreDialog(parent, backups, prompts)
    return dlg.chosen if dlg.exec() else None


class ForkDialog(Dialog):
    """The past-months question (§4.0c): Everywhere / From <month> on."""

    def __init__(self, parent: QWidget | None, month: str) -> None:
        super().__init__(parent, "Past months", scroll=False)
        self.choice: str | None = None
        self.body.addWidget(label("This change affects earlier months", "heading"))
        self.body.addWidget(muted(
            f"Apply it everywhere (every month, past ones included), or only from {month} on "
            "(earlier months keep the old setup)?"))
        everywhere = button("Everywhere", "Apply this change to every month, past ones included.",
                            lambda: self._choose("everywhere"))
        self.set_buttons(f"From {month} on", lambda: self._choose("from"), extra=[everywhere],
                         primary_tip=f"Keep earlier months as they were; apply from {month} on (Ctrl+Enter).")
        self.cancel_button.setToolTip("Don't save the change (Escape).")
        self.fit(480)
        self.primary_button.setFocus()

    def _choose(self, value: str) -> None:
        self.choice = value
        self.accept()


def ask_fork(parent: QWidget | None, month: str) -> str | None:
    """Return "everywhere", "from" or None (cancelled)."""
    dlg = ForkDialog(parent, month)
    return dlg.choice if dlg.exec() else None


class NotesDialog(Dialog):
    """This-month and Always notes of one entity (§5.2a)."""

    def __init__(self, parent: QWidget | None, store: Store, entity: Entity, month: str) -> None:
        super().__init__(parent, f"Notes — {entity.name}", scroll=False)
        self.store, self.entity, self.month = store, entity, month
        self.body.addWidget(label(f"Notes for {entity.name}", "heading"))
        self.body.addWidget(label(f"This month ({month_title(month)})", "caption"))
        self.this = QPlainTextEdit()
        self.this.setPlaceholderText("e.g. confirmation number, date paid")
        self.body.addWidget(self.this, 1)
        self.body.addWidget(label("Always (shown in every month)", "caption"))
        self.always = QPlainTextEdit()
        self.always.setPlaceholderText("e.g. account number hint, phone, login site")
        self.body.addWidget(self.always, 1)
        row = store.conn.execute(
            "SELECT note FROM month_entries WHERE entity_id = ? AND month = ?", (entity.id, month)
        ).fetchone()
        if row and row["note"]:
            self.this.setPlainText(row["note"])
        if entity.notes:
            self.always.setPlainText(entity.notes)
        self.set_buttons("Save", self.save, primary_tip="Save both notes (Ctrl+Enter).")
        self.watch_keys(self.this, self.always)
        self.resize(560, 460)
        self.this.setFocus()

    def save(self) -> None:
        """Save both notes."""
        self.store.save_notes(self.entity.id, self.month, self.this.toPlainText().rstrip("\n"),
                              self.always.toPlainText().rstrip("\n"))
        self.accept()


def notes_dialog(parent: QWidget | None, store: Store, entity: Entity, month: str) -> bool:
    """Open the Notes dialog; True when saved."""
    return bool(NotesDialog(parent, store, entity, month).exec())


class DeactivateDialog(Dialog):
    """Set an entity's end month (§5.2 Deactivate…), warning about dependents."""

    def __init__(self, parent: QWidget | None, store: Store, entity: Entity, month: str) -> None:
        super().__init__(parent, f"Deactivate — {entity.name}", scroll=False)
        self.store, self.entity, self.month = store, entity, month
        self.body.addWidget(label(f"Stop {entity.name}", "heading"))
        self.body.addWidget(muted(f"{entity.name} stops after the end month. Earlier months keep it."))
        form = QFormLayout()
        self.entry = QLineEdit(month)
        self.entry.setPlaceholderText("YYYY-MM")
        self.entry.setToolTip("Last month this entity is shown and simulated.")
        form.addRow("End month", self.entry)
        self.body.addLayout(form)
        self.warn = _error()
        self.body.addWidget(self.warn)
        self.entry.textChanged.connect(lambda _t: self.show_dependents())
        self.show_dependents()
        self.set_buttons("Deactivate", self.save, primary_tip="Set the end month (Ctrl+Enter).")
        self.fit(460)
        self.entry.setFocus()
        self.entry.selectAll()

    def show_dependents(self) -> None:
        """Warn when a checking account or card is still used after the end month (§4.0)."""
        if self.entity.kind not in ("checking", "card"):
            return
        try:
            end = parse_month(self.entry.text().strip())
        except ValidationError:
            return
        deps = [d for d in self.store.dependents(self.entity.id) if d.end_month is None or d.end_month > end]
        self.warn.setText(("Still used after that month by: " + ", ".join(d.name for d in deps)) if deps else "")

    def save(self) -> None:
        """Set the end month; a blank one is refused (it would reactivate)."""
        try:
            end = parse_month(self.entry.text().strip())
            self.store.update_entity(self.entity.id, {"end_month": end}, selected_month=self.month)
        except ValidationError as exc:
            self.warn.setText(str(exc))
            return
        self.accept()


def deactivate_dialog(parent: QWidget | None, store: Store, entity: Entity, month: str) -> bool:
    """Open the Deactivate dialog; True when saved."""
    return bool(DeactivateDialog(parent, store, entity, month).exec())


class PaycheckDialog(Dialog):
    """Bi-weekly paychecks: build income rows month by month (§5.2b)."""

    def __init__(self, parent: QWidget | None, store: Store, entity: Entity, month: str) -> None:
        self.start = paychecks.defaults(store, entity, month)
        super().__init__(parent, f"Bi-weekly paychecks — {self.start.base}")
        self.store = store
        self.body.addWidget(label("Bi-weekly paychecks", "heading"))
        self.body.addWidget(muted(
            "Starting in the first paycheck's month, each paycheck of a month gets its own income row. "
            "Going month by month to the final month, rows move to the new day, and a third row appears "
            "only when three paychecks land in a month. After the final month the rows carry on. "
            "Run it again any time to recalculate."))
        form = QFormLayout()
        self.fields: dict[str, QLineEdit] = {}
        for key, text, value, tip in (
            ("first", "First paycheck", self.start.first.isoformat(),
             "Date of the first paycheck (YYYY-MM-DD); rows start in its month."),
            ("amount", "Amount per paycheck", plain_money(self.start.amount), "Each paycheck's amount."),
            ("every", "Days between paychecks", str(self.start.every),
             "15 by default; 14 is a strict every-other-week schedule."),
            ("final", "Final month", self.start.final, "Last month adjusted (YYYY-MM); later months keep its days."),
        ):
            entry = QLineEdit(value)
            entry.setToolTip(tip)
            entry.textChanged.connect(lambda _t: self.update_preview())
            self.fields[key] = entry
            form.addRow(text, entry)
        self.body.addLayout(form)
        self.preview = muted("")
        self.body.addWidget(self.preview)
        self.warn = _error()
        self.body.addWidget(self.warn)
        self.update_preview()
        self.set_buttons("Calculate", self.save, primary_tip="Build the rows (Ctrl+Enter).")
        self.fit(520)
        self.fields["amount"].setFocus()

    def read(self) -> paychecks.Plan:
        """Return the plan typed in the form; raises ValidationError with the reason."""
        v = {k: e.text().strip() for k, e in self.fields.items()}
        try:
            first = date.fromisoformat(v["first"])
        except ValueError:
            raise ValidationError("First paycheck must be a date like 2027-01-02.") from None
        try:
            every = int(v["every"])
        except ValueError:
            raise ValidationError("Days between paychecks must be a whole number.") from None
        amount = parse_money(v["amount"], allow_negative=False)
        assert amount is not None  # allow_blank is off: blank text raises
        return replace(self.start, first=first, amount=amount, every=every, final=parse_month(v["final"]))

    def update_preview(self) -> None:
        """Show the paycheck count, rows used and three-paycheck months, or the problem."""
        try:
            text = paychecks.describe(self.store, self.read())
        except ValidationError as exc:
            self.preview.setText("")
            self.warn.setText(str(exc))
            return
        self.warn.setText("")
        self.preview.setText(text)

    def save(self) -> None:
        """Build the rows (all or nothing)."""
        try:
            paychecks.apply_plan(self.store, self.read())
        except ValidationError as exc:
            self.warn.setText(str(exc))
            return
        self.accept()


def paycheck_dialog(parent: QWidget | None, store: Store, entity: Entity, month: str) -> bool:
    """Open the Bi-weekly dialog; True when the rows were built."""
    return bool(PaycheckDialog(parent, store, entity, month).exec())


class TypePicker(Dialog):
    """Step 1 of Add: choose a type, grouped by kind."""

    ORDER = ("expense", "income", "checking", "card", "loan")

    def __init__(self, parent: QWidget | None, store: Store) -> None:
        super().__init__(parent, "Add", scroll=False)
        self.type_id: int | None = None
        self.body.addWidget(label("What do you want to add?", "heading"))
        types = sorted(store.types(),
                       key=lambda t: (self.ORDER.index(t.kind) if t.kind in self.ORDER else 9, t.name.casefold()))
        self.combo = QComboBox()
        self.combo.setToolTip("Type of the new entity.")
        for t in types:
            self.combo.addItem(f"{t.name}  ·  {KIND_LABELS[t.kind]}", t.id)
        self.body.addWidget(self.combo)
        self.set_buttons("Next", self.save, primary_tip="Continue with this type (Ctrl+Enter).")
        self.fit(440)
        self.combo.setFocus()

    def save(self) -> None:
        """Close with the chosen type."""
        data = self.combo.currentData()
        self.type_id = None if data is None else int(data)
        self.accept()


def pick_type(parent: QWidget | None, store: Store) -> int | None:
    """Return the type id for a new entity, or None when cancelled."""
    dlg = TypePicker(parent, store)
    return dlg.type_id if dlg.exec() else None

