"""Import from GnuCash: accounts first, then recurring items from past activity (§6.2)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from budgetbuddy.detect import detect_recurring_from
from budgetbuddy.errors import BookError, ValidationError
from budgetbuddy.gnucash import Book
from budgetbuddy.money import format_money, parse_money
from budgetbuddy.snapshot import load
from budgetbuddy.ui.widgets import Dialog, button, label, muted
from budgetbuddy.wizard import (
    GNUCASH_KIND,
    account_choices,
    account_summary,
    debt_defaults,
    import_book_accounts,
    import_recurring,
    linked_account_guids,
    linked_choice,
    load_wizard_book,
)

if TYPE_CHECKING:
    from budgetbuddy.ui.main import MainWindow

KEY_ROLE = Qt.ItemDataRole.UserRole
KIND_LABEL = {"BANK": "checking", "CREDIT": "card", "LIABILITY": "loan"}


def tick_table(headings: Sequence[str]) -> QTreeWidget:
    """Return a flat table whose first column holds a tick box per row."""
    tree = QTreeWidget()
    tree.setRootIsDecorated(False)
    tree.setHeaderLabels(list(headings))
    tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    tree.setUniformRowHeights(True)
    tree.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    tree.header().setStretchLastSection(True)
    return tree


def ticked_keys(tree: QTreeWidget) -> list[str]:
    """Return the keys of the ticked rows, in table order."""
    out = []
    for i in range(tree.topLevelItemCount()):
        item = tree.topLevelItem(i)
        if item is not None and item.checkState(0) == Qt.CheckState.Checked:
            out.append(str(item.data(0, KEY_ROLE)))
    return out


def set_ticks(tree: QTreeWidget, on: bool, skip: set[str] | None = None) -> None:
    """Tick (or clear) every tickable row, leaving the keys in ``skip`` clear."""
    for i in range(tree.topLevelItemCount()):
        item = tree.topLevelItem(i)
        if item is None or not item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
            continue
        key = str(item.data(0, KEY_ROLE))
        item.setCheckState(0, Qt.CheckState.Checked if on and key not in (skip or set()) else Qt.CheckState.Unchecked)


class GnuCashWizard(Dialog):
    """The Import from GnuCash dialog; its pages replace each other in place."""

    def __init__(self, host: MainWindow, book: Book, month: str) -> None:
        super().__init__(host, "Import from GnuCash", scroll=False)
        self.host, self.book, self.month = host, book, month
        self.store = host.store
        self.created_accounts: list[Any] = []
        self.page: QWidget | None = None
        self._select_all: Callable[[], None] = lambda: None
        self.select_all_shortcut = QShortcut(QKeySequence("Ctrl+A"), self)
        self.select_all_shortcut.activated.connect(lambda: self._select_all())
        self.next_button = button("Next", "", self._next, primary=True)
        self.skip_button = button("Skip", "Finish without adding recurring items.", lambda: self.finish(skip=True))
        self.skip_button.hide()
        self.buttons.addWidget(self.skip_button)
        self.buttons.addStretch(1)
        self.cancel_button = button("Cancel", "Close without importing (Escape).", self.reject)
        self.buttons.addWidget(self.cancel_button)
        self.buttons.addWidget(self.next_button)
        self._primary = self._next
        self._on_next = self.step1_next
        self.step1()
        self.resize(940, 600)

    def _next(self) -> None:
        self._on_next()

    def _set_page(self, page: QWidget) -> None:
        if self.page is not None:
            self.body.removeWidget(self.page)
            self.page.deleteLater()
        self.page = page
        self.body.addWidget(page, 1)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # In the wizard Enter also means Next / Import (§5.1b), except on a button or field.
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not isinstance(
                self.focusWidget(), (QPushButton, QLineEdit, QComboBox, QSpinBox)):
            self._next()
            return
        super().keyPressEvent(event)

    def reject(self) -> None:
        """Close; what was already imported stays (it is one undo step with the rest)."""
        self.book.close()
        self.host.refresh_all()
        super().reject()

    # -- step 1: accounts -----------------------------------------------------
    def step1(self) -> None:
        """List the book's bank, card and loan accounts with their day-1 balances."""
        page = QWidget()
        box = QGridLayout(page)
        box.setContentsMargins(0, 0, 0, 0)
        month = self.month
        box.addWidget(label("Step 1 of 2 — Accounts", "title"), 0, 0, 1, 3)
        box.addWidget(muted(f"Accounts to add in {month}. Tick BANK first if you also want cards or loans."), 1, 0, 1, 3)
        tree = self.accounts = tick_table(["", "Name", "Kind", f"Balance {month}-01", "Book path"])
        already = linked_account_guids(self.store.entities())
        data = load_wizard_book(self.book, month)
        self.unused: set[str] = set()
        day1: list[str] = []
        for acc in sorted(self.book.step1_accounts(), key=lambda a: a.path.casefold()):
            info = account_summary(data, acc.guid, month)
            if not info["used"]:
                self.unused.add(acc.guid)
                bal = "no transactions"
            else:
                bal = format_money(info["balance"])
            if info["day1_count"]:
                day1.append(acc.name)
                bal += " *"
            item = QTreeWidgetItem(["", acc.name, KIND_LABEL[acc.account_type], bal, acc.path])
            item.setData(0, KEY_ROLE, acc.guid)
            item.setTextAlignment(3, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if acc.guid in already:
                item.setText(0, "—")
                item.setToolTip(0, "Already linked to an account here.")
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            else:
                item.setCheckState(0, Qt.CheckState.Unchecked)
            tree.addTopLevelItem(item)
        tree.itemClicked.connect(self._toggle_on_click)
        actions = QHBoxLayout()
        actions.addWidget(button("Select all", "Tick every account that is not already linked and has transactions "
                                 "(Ctrl+A).", self.select_used))
        actions.addWidget(button("Deselect all", "Clear every tick.", lambda: set_ticks(tree, False)))
        actions.addStretch(1)
        box.addLayout(actions, 2, 0, 1, 3)
        box.addWidget(tree, 3, 0, 1, 3)
        box.setRowStretch(3, 1)
        hint = "Click a row to tick it. Next imports the ticked accounts, then scans bills and income."
        if day1:
            hint += (f"\n* {len(day1)} account(s) have transactions dated {month}-01 (e.g. opening balances). "
                     "Day-1 transactions aren't in the balance shown — pick the next month as start month to "
                     "include them.")
        self.err = muted(hint)
        box.addWidget(self.err, 4, 0, 1, 3)
        self._set_page(page)
        self._select_all = self.select_used
        self.next_button.setToolTip("Import ticked accounts, then scan recurring items (Enter).")

    def _toggle_on_click(self, item: QTreeWidgetItem, column: int) -> None:
        if column != 0 and item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
            on = item.checkState(0) == Qt.CheckState.Checked
            item.setCheckState(0, Qt.CheckState.Unchecked if on else Qt.CheckState.Checked)

    def select_used(self) -> None:
        """Tick every account with transactions (Select all, Ctrl+A)."""
        set_ticks(self.accounts, True, self.unused)

    def step1_next(self) -> None:
        """Import the ticked accounts; cards and loans first ask for their details."""
        ticked = set(ticked_keys(self.accounts))
        picked = [a for a in self.book.step1_accounts() if a.guid in ticked]
        if any(a.account_type != "BANK" for a in picked):
            self.step1_details(picked)
            return
        try:
            self.created_accounts = list(import_book_accounts(self.store, self.book, self.month, [a.guid for a in picked]))
        except ValidationError as exc:
            self.err.setText(str(exc))
            return
        self.host.refresh_all()
        self.step2()

    # -- step 1b: card and loan details ---------------------------------------
    def step1_details(self, picked: Sequence[Any]) -> None:
        """Ask APR, due day and Pay from for each card and loan (pre-filled from the book)."""
        self._select_all = lambda: None
        settings = self.store.settings()
        pct, abs_cents = str(settings["tolerance_pct"]), int(settings["tolerance_abs"])
        data = load_wizard_book(self.book, self.month)
        page = QWidget()
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.addWidget(label("Step 1 of 2 — Cards and loans", "title"), 0, 0, 1, 6)
        grid.addWidget(muted("Cards and loans need APR, due day and Pay from. Pre-filled from the book: a card "
                             f"from its last payment before {self.month}, a loan from its monthly payment."), 1, 0, 1, 6)
        for col, head in enumerate(("Name", "Kind", "APR %", "Due day", "Pay from", "Payment (loan)")):
            grid.addWidget(label(head.upper(), "caption"), 2, col)
        self.choices: list[tuple[str, int | str]] = [
            (e.name, e.id) for e in self.store.entities() if e.kind == "checking" and e.is_in_range(self.month)
        ]
        linked = {e.gnucash_account: e.id for e in self.store.entities() if e.kind == "checking" and e.gnucash_account}
        self.choices += [(f"{a.name} (new)", a.guid) for a in picked if a.account_type == "BANK"]
        self.detail_rows: dict[str, tuple[str, QLineEdit, QSpinBox, QComboBox, QLineEdit]] = {}
        r = 3
        for acc in picked:
            if acc.account_type == "BANK":
                continue
            kind = GNUCASH_KIND[acc.account_type]
            d = debt_defaults(data, acc.guid, self.month, kind=kind, pct=pct, abs_cents=abs_cents)
            apr = QLineEdit("0")
            due = QSpinBox()
            due.setRange(1, 31)
            due.setValue(int(d.get("due_day", 1)))
            pay = QComboBox()
            pay.setToolTip("Checking account the payment comes from.")
            for text, _value in self.choices:
                pay.addItem(text)
            guid = d.get("pay_from_guid")
            default = next((i for i, (_t, v) in enumerate(self.choices)
                            if v == guid or (guid and v == linked.get(guid))), 0 if self.choices else -1)
            pay.setCurrentIndex(default)
            amt = QLineEdit()
            if kind == "loan":
                if d.get("payment") is not None:
                    amt.setText(f"{d['payment'] / 100:.2f}")
                else:
                    amt.setToolTip("No payment found in the book — enter the monthly payment.")
                    amt.setPlaceholderText("monthly payment")
            else:
                amt.setText("Auto")
                amt.setEnabled(False)
            for col, widget in enumerate((label(acc.name), label(kind), apr, due, pay, amt)):
                grid.addWidget(widget, r, col)
            self.detail_rows[acc.guid] = (kind, apr, due, pay, amt)
            r += 1
        grid.setRowStretch(r, 1)
        self.err = label("", "error", wrap=True)
        grid.addWidget(self.err, r + 1, 0, 1, 6)
        self.picked = list(picked)
        self._set_page(page)
        self._on_next = self.details_next
        self.next_button.setToolTip("Import these accounts, then scan recurring items (Ctrl+Enter).")

    def details_next(self) -> None:
        """Import the accounts with the typed details."""
        details: dict[str, dict[str, Any]] = {}
        for guid, (kind, apr, due, pay, amt) in self.detail_rows.items():
            if pay.currentIndex() < 0:
                self.err.setText("Pick Pay from for every card and loan.")
                pay.setFocus()
                return
            value = self.choices[pay.currentIndex()][1]
            det: dict[str, Any] = {"apr": apr.text().strip() or "0", "due_day": str(due.value())}
            det["pay_from" if isinstance(value, int) else "pay_from_guid"] = value
            if kind == "loan":
                try:
                    if not amt.text().strip():
                        raise ValidationError("Payment is required.")
                    det["amount"] = parse_money(amt.text())
                except ValidationError as exc:
                    self.err.setText(f"Payment: {exc}")
                    amt.setFocus()
                    return
            details[guid] = det
        try:
            self.created_accounts = list(import_book_accounts(
                self.store, self.book, self.month, [a.guid for a in self.picked], details))
        except ValidationError as exc:
            self.err.setText(str(exc))
            return
        self.host.refresh_all()
        self.step2()

    # -- step 2: recurring items ----------------------------------------------
    def step2(self) -> None:
        """List recurring items found in the book; each needs a Pay from / Deposit to."""
        self.candidates = detect_recurring_from(self.store, self.book, self.month)
        self.data = load(self.store)
        self.names = {e.id: e.name for e in self.store.entities()}
        page = QWidget()
        box = QGridLayout(page)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(label("Step 2 of 2 — Recurring items", "title"), 0, 0, 1, 3)
        box.addWidget(muted(f"Bills and income found in the last 12–25 months ending {self.month}. Tick to add."),
                      1, 0, 1, 3)
        tree = self.items = tick_table(["", "Name", "Kind", "Frequency", "Amount", "Pay from / Deposit to"])
        self.picks: dict[str, int | None] = {}
        for idx, cand in enumerate(self.candidates):
            key = str(idx)
            self.picks[key] = linked_choice(self.data, self.month, cand)
            pick = self.picks[key]
            item = QTreeWidgetItem(["", cand.name, cand.kind, cand.frequency, format_money(cand.amount),
                                    self.names.get(pick, "") if pick is not None else "— pick —"])
            item.setData(0, KEY_ROLE, key)
            item.setCheckState(0, Qt.CheckState.Unchecked)
            item.setTextAlignment(4, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            tree.addTopLevelItem(item)
        tree.itemClicked.connect(self._toggle_on_click)
        tree.currentItemChanged.connect(lambda *_: self.show_pick())
        actions = QHBoxLayout()
        actions.addWidget(button("Select all", "Tick every recurring item (Ctrl+A).", lambda: set_ticks(tree, True)))
        actions.addWidget(button("Deselect all", "Clear every tick.", lambda: set_ticks(tree, False)))
        actions.addStretch(1)
        box.addLayout(actions, 2, 0, 1, 3)
        box.addWidget(tree, 3, 0, 1, 3)
        box.setRowStretch(3, 1)
        pick_row = QHBoxLayout()
        self.pick_label = label("Pay from / Deposit to for the selected row:")
        self.pick_box = QComboBox()
        self.pick_box.setMinimumContentsLength(24)
        self.pick_box.activated.connect(lambda _i: self.set_pick())
        self.pick_ids: list[int] = []
        pick_row.addWidget(self.pick_label)
        pick_row.addWidget(self.pick_box)
        pick_row.addStretch(1)
        box.addLayout(pick_row, 4, 0, 1, 3)
        self.err = label("" if self.candidates else "No recurring items found in that window.", "error", wrap=True)
        box.addWidget(self.err, 5, 0, 1, 3)
        self._set_page(page)
        self._select_all = lambda: set_ticks(tree, True)
        self._on_next = self.finish
        self.next_button.setText("Import")
        self.next_button.setToolTip("Add the ticked recurring items (Enter).")
        self.skip_button.show()

    def show_pick(self) -> None:
        """Offer the accounts the selected item may use."""
        item = self.items.currentItem()
        if item is None:
            return
        key = str(item.data(0, KEY_ROLE))
        cand = self.candidates[int(key)]
        options = account_choices(self.data, self.month, cand.kind)
        self.pick_ids = [e.id for e in options]
        self.pick_box.clear()
        self.pick_box.addItems([e.name for e in options])
        self.pick_label.setText(f"{'Pay from' if cand.kind == 'expense' else 'Deposit to'} for {cand.name}:")
        current = self.picks.get(key)
        self.pick_box.setCurrentIndex(self.pick_ids.index(current) if current in self.pick_ids else -1)

    def set_pick(self) -> None:
        """Use the picked account for the selected item."""
        item = self.items.currentItem()
        if item is None or self.pick_box.currentIndex() < 0:
            return
        key = str(item.data(0, KEY_ROLE))
        self.picks[key] = self.pick_ids[self.pick_box.currentIndex()]
        item.setText(5, self.names.get(self.picks[key] or 0, ""))

    def finish(self, skip: bool = False) -> None:
        """Add the ticked items and close with a summary."""
        rows = [] if skip else ticked_keys(self.items)
        missing = [self.candidates[int(k)].name for k in rows if self.picks.get(k) is None]
        if missing:
            self.err.setText("Pick Pay from / Deposit to (below the list) for: " + ", ".join(missing) + ".")
            return
        try:
            created = import_recurring(self.store, self.book, self.month, [self.candidates[int(k)] for k in rows],
                                       [self.picks[k] for k in rows])
        except ValidationError as exc:
            self.err.setText(str(exc))
            return
        self.book.close()
        self.host.refresh_all()
        self.accept()
        self.host.prompts.info(f"Imported {len(self.created_accounts)} account(s) and {len(created)} recurring "
                               f"item(s) starting {self.month}.")


def import_from_gnucash(host: MainWindow) -> None:
    """Open the wizard on the configured book for the selected month."""
    path = (host.store.settings().get("gnucash_book") or "").strip()
    month = host.selected_month
    if not month:
        host.prompts.error("Set a start month first.")
        return
    try:
        book = Book(path)
    except BookError as exc:
        host.prompts.error(str(exc))
        return
    GnuCashWizard(host, book, month).exec()
