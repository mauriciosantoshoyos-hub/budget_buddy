"""What-if dialog (§7): scratch edits, live preview against the baseline, Apply."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from budgetbuddy import whatif
from budgetbuddy.errors import ValidationError
from budgetbuddy.money import format_money
from budgetbuddy.monthview import card_charges_total
from budgetbuddy.projection import simulate
from budgetbuddy.snapshot import load
from budgetbuddy.ui.charts import LineChart
from budgetbuddy.ui.logic import whatif_series
from budgetbuddy.ui.widgets import Dialog, label, muted

if TYPE_CHECKING:
    from budgetbuddy.ui.main import MainWindow

KEY_ROLE = Qt.ItemDataRole.UserRole

Edits = dict[tuple[int, str], tuple[whatif.WhatIfRow, int | None]]


class WhatIfDialog(Dialog):
    """Edit amounts and balances on a scratch copy and compare with the saved data."""

    def __init__(self, host: MainWindow, start: str, horizon: int) -> None:
        super().__init__(host, f"What-if — from {start}, {horizon} months", scroll=False)
        self.host = host
        self.store = host.store
        self.start, self.horizon = start, horizon
        self.applied = False
        self.data = load(self.store)
        self.rows = whatif.rows(self.data, start, horizon)
        self.by_key = {f"{r.entity_id}:{r.field}": r for r in self.rows}
        self.edits: Edits = {}
        self.baseline = simulate(self.data, start, horizon)
        self.current: str | None = None
        self.body.addWidget(label("What-if", "title"))
        self.body.addWidget(muted(f"Change amounts and balances from {start} on and compare with your saved "
                                  "plan. Nothing is saved until Apply."))
        row = QHBoxLayout()
        row.setSpacing(16)
        row.addLayout(self._editor_side(), 5)
        row.addLayout(self._preview_side(), 6)
        self.body.addLayout(row, 1)
        self.set_buttons("Apply", self.apply, primary_tip="Save these amounts and balances (Ctrl+Enter). One undo step.")
        self.cancel_button.setToolTip("Discard the What-if changes (Escape).")
        self.fill()
        self.preview()
        self.resize(1180, 720)

    def _editor_side(self) -> QVBoxLayout:
        side = QVBoxLayout()
        edit = QHBoxLayout()
        self.edit_label = label("Select a row", "caption")
        self.entry = QLineEdit()
        self.entry.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.entry.setEnabled(False)
        self.entry.setToolTip("Enter or leaving the field applies it to the preview. Card payment: blank = auto.")
        self.entry.returnPressed.connect(self.commit)
        self.entry.editingFinished.connect(self.commit)
        self.tree = QTreeWidget()
        self.tree.setRootIsDecorated(False)
        self.tree.setHeaderLabels(["Name", "Amount / Balance", "Note"])
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.header().setStretchLastSection(True)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.headerItem().setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.tree.currentItemChanged.connect(lambda *_: self.select())
        self.tree.itemDoubleClicked.connect(lambda *_: self.entry.setFocus())
        side.addWidget(self.tree, 1)
        edit.addWidget(self.edit_label)
        edit.addWidget(self.entry, 1)
        side.addLayout(edit)
        self.hint = muted("")
        self.err = label("", "error", wrap=True)
        side.addWidget(self.hint)
        side.addWidget(self.err)
        return side

    def _preview_side(self) -> QVBoxLayout:
        side = QVBoxLayout()
        side.setSpacing(10)
        self.chart_checking = LineChart(self.host.theme, "Checking")
        self.chart_debt = LineChart(self.host.theme, "Total debt")
        side.addWidget(self.chart_checking, 1)
        side.addWidget(self.chart_debt, 1)
        self.payoff = QTreeWidget()
        self.payoff.setRootIsDecorated(False)
        self.payoff.setHeaderLabels(["Name", "Baseline payoff", "What-if payoff"])
        self.payoff.header().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.payoff.setMaximumHeight(self.payoff.fontMetrics().height() * 9)
        side.addWidget(self.payoff)
        return side

    # -- table ----------------------------------------------------------------
    def value_of(self, row: whatif.WhatIfRow) -> int | None:
        """Return the row's value: its edit, else the saved value."""
        key = (row.entity_id, row.field)
        return self.edits[key][1] if key in self.edits else row.value

    def text_of(self, row: whatif.WhatIfRow) -> str:
        """Return the shown value: "auto" for a card on auto, "*" after an edit."""
        v = self.value_of(row)
        if v is None:
            return "auto"
        return format_money(v) + (" *" if (row.entity_id, row.field) in self.edits else "")

    def fill(self) -> None:
        """List every row."""
        self.tree.clear()
        for key, r in self.by_key.items():
            item = QTreeWidgetItem([r.label, self.text_of(r), r.note])
            item.setData(0, KEY_ROLE, key)
            item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tree.addTopLevelItem(item)

    def item_of(self, key: str) -> QTreeWidgetItem | None:
        """Return the table row of ``key`` ("<entity id>:<field>")."""
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            if item is not None and item.data(0, KEY_ROLE) == key:
                return item
        return None

    def choose(self, key: str) -> None:
        """Select the row ``key`` and load it into the editor."""
        item = self.item_of(key)
        if item is not None:
            self.tree.setCurrentItem(item)

    def select(self) -> None:
        """Load the selected row into the editor (committing the previous one first)."""
        if self.current is not None and not self.commit():
            return
        item = self.tree.currentItem()
        if item is None:
            return
        self.current = str(item.data(0, KEY_ROLE))
        row = self.by_key[self.current]
        v = self.value_of(row)
        self.entry.blockSignals(True)
        self.entry.setText("" if v is None else format_money(v))
        self.entry.blockSignals(False)
        self.entry.setEnabled(True)
        self.edit_label.setText(f"{row.label} from {row.effective}")
        hint = ""
        if row.kind == "card" and row.field == "amount":
            auto = card_charges_total(self.data, row.entity_id, row.effective)
            hint = f"Blank = auto (auto {format_money(auto)} in {row.effective})"
        self.hint.setText(hint)
        self.err.setText("")

    def commit(self) -> bool:
        """Validate the editor (§4.0d) and update the scratch copy and preview."""
        if self.current is None:
            return True
        row = self.by_key[self.current]
        try:
            value = whatif.parse_cell(row, self.entry.text())
        except ValidationError as exc:
            self.err.setText(str(exc))
            return False
        self.err.setText("")
        key = (row.entity_id, row.field)
        old = self.edits.get(key)
        if value == row.value:
            self.edits.pop(key, None)
        else:
            self.edits[key] = (row, value)
        item = self.item_of(self.current)
        if item is not None:
            item.setText(1, self.text_of(row))
            font = QFont(item.font(1))
            font.setBold(key in self.edits)
            item.setFont(1, font)
        if self.edits.get(key) != old:
            self.preview()
        return True

    # -- preview --------------------------------------------------------------
    def preview(self) -> None:
        """Redraw the charts and payoff comparison from the scratch copy."""
        data, typed = whatif.scratch(self.data, self.edits)
        sim = simulate(data, self.start, self.horizon, typed=typed)
        checking, debt, labels = whatif_series(self.baseline, sim)
        accounts = [(s.name.removesuffix(" What-if"), s.color_index, False) for s in checking if not s.dashed]
        legend = (*accounts, ("What-if", -1, False), ("Baseline", -1, True))
        self.chart_checking.set_data(checking, labels, legend)
        self.chart_debt.set_data(debt, labels)
        base = {p.entity_id: p.text for p in self.baseline.payoff}
        self.payoff.clear()
        for p in sim.payoff:
            self.payoff.addTopLevelItem(QTreeWidgetItem([p.name, base.get(p.entity_id, ""), p.text]))

    # -- apply ----------------------------------------------------------------
    def apply(self) -> None:
        """Save the edited amounts and balances as one undo step."""
        if not self.commit():
            return
        if not self.edits:
            self.reject()
            return
        try:
            with self.host.undo.action(self.store.conn):
                told = whatif.apply(self.store, self.edits)
        except ValidationError as exc:
            self.err.setText(str(exc))
            return
        self.applied = True
        self.accept()
        self.host.refresh_all()
        if told:
            self.host.prompts.info("\n".join(told), "What-if")

    def keyPressEvent(self, event: object) -> None:
        from PySide6.QtGui import QKeyEvent

        assert isinstance(event, QKeyEvent)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.focusWidget() is self.entry \
                and not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.commit()
            return
        super().keyPressEvent(event)


def whatif_dialog(host: MainWindow, start: str, horizon: int, *, modal: bool = True) -> WhatIfDialog:
    """Open the What-if dialog; ``modal=False`` shows it without waiting (tests)."""
    dlg = WhatIfDialog(host, start, horizon)
    if modal:
        dlg.exec()
    else:
        dlg.show()
    return dlg

