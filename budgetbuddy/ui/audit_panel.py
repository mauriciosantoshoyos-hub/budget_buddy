"""Audit findings panel under the Month table (§6.4)."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from budgetbuddy.audit import (
    FINDING_TYPES,
    Finding,
    ignore_finding,
    run_audit_from,
    sync_balance,
    unignore_finding,
    update_amount,
)
from budgetbuddy.errors import BookError, ValidationError
from budgetbuddy.gnucash import Book
from budgetbuddy.snapshot import load
from budgetbuddy.ui.logic import (
    FINDING_LABELS,
    audit_buttons,
    audit_status,
    finding_detail,
    finding_item,
)
from budgetbuddy.ui.widgets import button, label, muted

if TYPE_CHECKING:
    from budgetbuddy.ui.main import MainWindow


def open_book(path: str) -> tuple[Book | None, str | None]:
    """Open the configured book; ``(None, message)`` when it can't be used (§6.0)."""
    path = (path or "").strip()
    if not path:
        return None, "No book set — choose one in Settings."
    try:
        return Book(path), None
    except BookError as exc:
        return None, str(exc)
    except Exception as exc:  # noqa: BLE001 - any other read failure is shown, not raised
        return None, f"Can't read book: {exc}"


class AuditPanel(QWidget):
    """Findings list with Show ignored and the per-finding actions.

    Findings belong to one month. Changing month clears them; any other data
    change marks them out of date (the data actions are disabled until re-run).
    """

    def __init__(self, host: MainWindow, on_changed: Callable[[], None], on_hide: Callable[[], None]) -> None:
        super().__init__()
        self.host = host
        self.on_changed = on_changed
        self.month: str | None = None
        self.findings: list[Finding] = []
        self.not_linked = 0
        self.out_of_date = False
        self.busy = False
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        head = QHBoxLayout()
        self.title = label("Audit", "heading")
        self.status = muted("", wrap=False)
        self.show_ignored = QCheckBox("Show ignored")
        self.show_ignored.setToolTip("Also list findings you've ignored (Unignore brings them back).")
        self.show_ignored.toggled.connect(lambda _on: self.fill())
        hide = button("Hide", "Hide the findings panel (Ctrl+Shift+A).", on_hide)
        hide.setProperty("flat", True)
        head.addWidget(self.title)
        head.addSpacing(10)
        head.addWidget(self.status, 1)
        head.addWidget(self.show_ignored)
        head.addWidget(hide)
        box.addLayout(head)
        self.tree = QTreeWidget()
        self.tree.setRootIsDecorated(False)
        self.tree.setHeaderLabels(["Finding", "Item", "Detail", ""])
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setStretchLastSection(False)
        self.tree.setColumnWidth(0, 130)
        self.tree.setColumnWidth(1, 200)
        self.tree.itemSelectionChanged.connect(self.update_buttons)
        self.tree.itemDoubleClicked.connect(lambda *_: self.default_action())
        box.addWidget(self.tree, 1)
        bar = QHBoxLayout()
        self.btn_add = button("Add as entity", "Create an expense or income from this recurring transaction.",
                              self.add_as_entity, tone="edit")
        self.btn_update = button("Update amount", "Set this month's amount to the matched GnuCash amount.",
                                 self.update_amount, tone="edit")
        self.btn_sync = button("Sync balance", "Set the balance to GnuCash's balance on day 1 of the selected month.",
                               self.sync_balance, tone="edit")
        self.btn_ignore = button("Ignore", "Hide this finding (scope depends on the finding type).",
                                 self.toggle_ignore)
        self.btn_rerun = button("Run again", "Audit the selected month against the book again.", self.run,
                                tone="tool")
        for b in (self.btn_add, self.btn_update, self.btn_sync, self.btn_ignore):
            bar.addWidget(b)
        bar.addStretch(1)
        bar.addWidget(self.btn_rerun)
        box.addLayout(bar)
        self.update_buttons()

    # -- lifecycle ------------------------------------------------------------
    def data_changed(self, month: str | None) -> None:
        """Called on every Month refresh: clear on a month change, else mark out of date."""
        if self.busy or self.month is None:
            return
        if month != self.month:
            self.clear()
        elif not self.out_of_date:
            self.out_of_date = True
            self.header()
            self.update_buttons()

    def clear(self) -> None:
        """Forget the findings."""
        self.month = None
        self.findings = []
        self.out_of_date = False
        self.fill()

    def run(self) -> bool:
        """Audit the selected month; False (with the reason shown) when there's no usable book."""
        month = self.host.selected_month
        book, problem = open_book(self.host.store.settings().get("gnucash_book") or "")
        if book is None or month is None:
            self.month = month
            self.findings = []
            self.out_of_date = False
            self.fill()
            self.status.setText(problem or "")
            return False
        try:
            result = run_audit_from(self.host.store, month, book)
        except Exception as exc:  # noqa: BLE001 - a corrupt book etc. is shown, not raised
            self.status.setText(f"Can't read book: {exc}")
            return False
        finally:
            book.close()
        self.month = month
        self.findings = list(result.findings)
        self.not_linked = result.not_linked
        self.out_of_date = False
        self.fill()
        return True

    # -- view -----------------------------------------------------------------
    def header(self) -> None:
        """Show the title and the status line."""
        shown = sum(1 for f in self.findings if not f.ignored)
        title, status = audit_status(self.month, shown, len(self.findings) - shown, self.not_linked,
                                     self.out_of_date)
        self.title.setText(title)
        self.status.setText(status)

    def fill(self) -> None:
        """List the findings in finding-type order (ignored ones only with Show ignored)."""
        selected = self.selected()
        self.tree.clear()
        names = {e.id: e.name for e in self.host.store.entities()}
        order = {t: i for i, t in enumerate(FINDING_TYPES)}
        for index, f in sorted(enumerate(self.findings), key=lambda pair: order.get(pair[1].finding_type, 99)):
            if f.ignored and not self.show_ignored.isChecked():
                continue
            item = QTreeWidgetItem([
                FINDING_LABELS.get(f.finding_type, f.finding_type),
                finding_item(names.get(f.entity_id or 0, "") if f.entity_id else "",
                             f.candidate.name if f.candidate is not None else None, f.description),
                finding_detail(f.message, bool(f.entity_id)),
                "ignored" if f.ignored else "",
            ])
            item.setData(0, Qt.ItemDataRole.UserRole, index)
            item.setToolTip(2, f.message)
            self.tree.addTopLevelItem(item)
            if selected is f:
                item.setSelected(True)
                self.tree.setCurrentItem(item)
        self.header()
        self.update_buttons()

    def selected(self) -> Finding | None:
        """Return the selected finding, if any."""
        items = self.tree.selectedItems()
        if not items:
            return None
        index = items[0].data(0, Qt.ItemDataRole.UserRole)
        return self.findings[int(index)] if index is not None and int(index) < len(self.findings) else None

    def update_buttons(self) -> None:
        """Enable the actions that apply to the selected finding."""
        f = self.selected()
        state = audit_buttons(None if f is None else f.finding_type, bool(f and f.ignored),
                              bool(f and f.can_update_amount), self.out_of_date)
        self.btn_add.setEnabled(state.add)
        self.btn_update.setEnabled(state.update)
        self.btn_sync.setEnabled(state.sync)
        self.btn_ignore.setEnabled(state.ignore)
        self.btn_ignore.setText(state.ignore_label)
        self.btn_rerun.setEnabled(self.host.selected_month is not None)

    def default_action(self) -> None:
        """Double-click: open the entity of a Link broken / Missing / Stale finding."""
        f = self.selected()
        if f is not None and f.finding_type in ("link_broken", "missing", "stale") and f.entity_id:
            self.host.month_page.edit_entity(f.entity_id)

    # -- actions --------------------------------------------------------------
    def changed(self) -> None:
        """Redraw the Month table after an action and mark the findings out of date."""
        self.busy = True
        try:
            self.on_changed()
        finally:
            self.busy = False
        self.out_of_date = True
        self.fill()

    def toggle_ignore(self) -> None:
        """Ignore or Unignore the selected finding (one undo step)."""
        f = self.selected()
        if f is None:
            return
        with self.host.undo.action(self.host.store.conn):
            if f.ignored:
                unignore_finding(self.host.store, f)
            else:
                ignore_finding(self.host.store, f)
        flipped = dataclasses.replace(f, ignored=not f.ignored)
        self.findings = [flipped if x is f else x for x in self.findings]
        self.changed()
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            if item is not None and self.findings[int(item.data(0, Qt.ItemDataRole.UserRole))] is flipped:
                self.tree.setCurrentItem(item)
                item.setSelected(True)

    def update_amount(self) -> None:
        """Write the matched amount as this month's amount."""
        f = self.selected()
        if f is None or self.out_of_date:
            return
        try:
            with self.host.undo.action(self.host.store.conn):
                update_amount(self.host.store, f)
        except ValidationError as exc:
            self.status.setText(str(exc))
            return
        self.changed()

    def sync_balance(self) -> None:
        """Set the account's balance from the book."""
        f = self.selected()
        if f is None or self.out_of_date or self.month is None:
            return
        with self.host.undo.action(self.host.store.conn):
            told = sync_balance(self.host.store, f, self.month)
        self.changed()
        if told:
            self.host.prompts.info(told, "Sync balance")

    def add_as_entity(self) -> None:
        """Open Add with the Untracked group's fields filled in."""
        f = self.selected()
        if f is None or self.out_of_date or self.month is None or f.candidate is None:
            return
        from budgetbuddy.ui.entity_dialog import entity_dialog
        from budgetbuddy.wizard import candidate_fields

        fields = candidate_fields(load(self.host.store), self.month, f.candidate)
        type_id = int(fields.pop("type_id"))
        with self.host.undo.action(self.host.store.conn):
            saved = entity_dialog(self.host, self.host.store, self.host.prompts, month=self.month,
                                  type_id=type_id, prefill=fields)
        if saved:
            self.changed()
