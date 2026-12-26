"""The Month tab: month picker, stat cards, the month table and the audit panel (§5.1)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

import shiboken6
from PySide6.QtCore import (
    QEvent,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QPoint,
    QRect,
    QRectF,
    Qt,
    QTimer,
)
from PySide6.QtGui import QBrush, QColor, QFont, QKeyEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolTip,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from budgetbuddy import inline, paychecks
from budgetbuddy.errors import ValidationError
from budgetbuddy.money import format_money
from budgetbuddy.months import add_months, parse_month, surrounding_months
from budgetbuddy.monthview import (
    SECTION_TITLES,
    SECTIONS,
    STATUS_DUE,
    STATUS_ON_CARD,
    STATUS_PAID,
    MonthRow,
    account_groups,
    all_rows,
    attach_kinds,
    build_month,
    nearest_month_with_items,
    type_names,
    with_type,
)
from budgetbuddy.paychecks import can_calculate
from budgetbuddy.prefs import (
    MONTH_GROUPS,
    clean_groups_open,
    save_prefs,
    valid_month_group,
)
from budgetbuddy.snapshot import BudgetData, load
from budgetbuddy.ui.audit_panel import AuditPanel
from budgetbuddy.ui.dialogs import (
    ask_fork,
    deactivate_dialog,
    notes_dialog,
    paycheck_dialog,
    pick_type,
)
from budgetbuddy.ui.entity_dialog import entity_dialog
from budgetbuddy.ui.logic import (
    GROUPING_LABELS,
    MONTH_COLUMNS,
    MONTH_HEADINGS,
    MONTH_NAMES,
    empty_month_hint,
    group_cells,
    month_stats,
    month_title,
    notes_tooltip,
    paid_share,
    row_sort_keys,
    row_texts,
    sections_with,
    step_buttons_enabled,
    totals_line,
)
from budgetbuddy.ui.palette import kind_chip
from budgetbuddy.ui.widgets import StatCard, Theme, button, label, muted

if TYPE_CHECKING:
    from budgetbuddy.ui.main import MainWindow

ENTITY_ROLE = Qt.ItemDataRole.UserRole
SECTION_ROLE = Qt.ItemDataRole.UserRole + 1
TIP_ROLE = Qt.ItemDataRole.UserRole + 2
KIND_ROLE = Qt.ItemDataRole.UserRole + 3  # entity rows: the entity's kind (colors the Type chip)
GROUP_ROLE = Qt.ItemDataRole.UserRole + 4  # account group rows: the group's key
COL = {key: i for i, key in enumerate(MONTH_COLUMNS)}
RIGHT_ALIGNED = ("amount", "day")
ALL_TYPES = "All types"


class MonthItem(QTreeWidgetItem):
    """A Month table row that sorts by real values (money, clamped day), not by text.

    Group and section rows keep their fixed order whichever way a column is sorted;
    entity rows sort by the column's key from :func:`row_sort_keys`.
    """

    def __init__(self, cells: list[str], order: int | tuple[tuple[Any, ...], ...]) -> None:
        super().__init__(cells)
        self.order = order  # group rows: their place; entity rows: one sort key per column

    def __lt__(self, other: QTreeWidgetItem) -> bool:
        mine, theirs = self.order, getattr(other, "order", None)
        tree = self.treeWidget()
        if isinstance(mine, int) and isinstance(theirs, int):
            descending = tree is not None and tree.header().sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
            return mine > theirs if descending else mine < theirs
        if isinstance(mine, tuple) and isinstance(theirs, tuple):
            column = tree.sortColumn() if tree is not None else COL["day"]
            return bool(mine[column] < theirs[column])
        return super().__lt__(other)


class CellDelegate(QStyledItemDelegate):
    """Draws the Status cell as a chip and the Notes cell as a dot (§5.2a, §5.3)."""

    def __init__(self, theme: Theme, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.theme = theme

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex) -> None:
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        background = index.data(Qt.ItemDataRole.BackgroundRole)
        if isinstance(background, QBrush) and not selected:
            # The style sheet's item rules ignore the model's background, so tints are filled here.
            painter.fillRect(option.rect, background)
        column = index.column()
        is_entity = index.sibling(index.row(), 0).data(ENTITY_ROLE) is not None
        if column not in (COL["status"], COL["notes"], COL["type"]) or not is_entity:
            super().paint(painter, option, index)
            return
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        opt.backgroundBrush = QBrush()
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)
        if not text:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if column == COL["notes"]:
            self._paint_note(painter, option.rect, text)
        elif column == COL["type"]:
            kind = str(index.sibling(index.row(), 0).data(KIND_ROLE) or "")
            fg, bg = kind_chip(self.theme.palette, kind)
            self._paint_chip(painter, option, text, fg, bg, bold=False)
        else:
            self._paint_status(painter, option, text)
        painter.restore()

    def _paint_note(self, painter: QPainter, rect: QRect, glyph: str) -> None:
        pal = self.theme.palette
        center = QRectF(rect).center()
        r = max(4.0, rect.height() / 7)
        if glyph == "●":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(pal.accent))
        else:
            painter.setPen(QPen(QColor(pal.muted), 1.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(center, r, r)

    def _paint_status(self, painter: QPainter, option: QStyleOptionViewItem, text: str) -> None:
        pal = self.theme.palette
        colors = {
            STATUS_PAID: (pal.paid, pal.paid_bg),
            STATUS_DUE: (pal.due, pal.due_bg),
            STATUS_ON_CARD: (pal.muted, pal.surface_alt),
        }
        if text not in colors:
            painter.setPen(QColor(pal.muted))
            painter.drawText(option.rect.adjusted(8, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, text)
            return
        fg, bg = colors[text]
        self._paint_chip(painter, option, text, fg, bg, bold=True)

    @staticmethod
    def _paint_chip(painter: QPainter, option: QStyleOptionViewItem, text: str, fg: str, bg: str, *,
                    bold: bool) -> None:
        """Draw ``text`` as a rounded chip at the left of the cell (cut to the cell's width)."""
        font = QFont(option.font)
        font.setBold(bold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        room = max(0, option.rect.width() - 12)
        shown = fm.elidedText(text, Qt.TextElideMode.ElideRight, max(0, room - 22))
        width = min(room, fm.horizontalAdvance(shown) + 22)
        height = fm.height() + 6
        rect = QRectF(option.rect.left() + 6, option.rect.center().y() - height / 2 + 0.5, width, height)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(rect, height / 2, height / 2)
        painter.setPen(QColor(fg))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, shown)


class MonthTree(QTreeWidget):
    """The month table: sections with their entities as children (§5.1).

    Row keys (§5.1b) call back into the page: Enter edits, F2 edits the
    Amount / Balance cell, Space switches Paid / Due, N opens notes, Delete
    deletes, Alt+Left / Alt+Right step the month.
    """

    def __init__(self, page: MonthPage) -> None:
        super().__init__()
        self.page = page
        self.setColumnCount(len(MONTH_COLUMNS))
        self.setHeaderLabels(list(MONTH_HEADINGS))
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setUniformRowHeights(True)
        self.setAnimated(True)
        self.setIndentation(18)
        self.setMouseTracking(True)
        self.setExpandsOnDoubleClick(False)
        header = self.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(COL["detail"], QHeaderView.ResizeMode.Stretch)
        self.headerItem().setTextAlignment(COL["amount"], Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.headerItem().setTextAlignment(COL["day"], Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        header.setSortIndicator(COL["day"], Qt.SortOrder.AscendingOrder)
        header.setSortIndicatorShown(True)
        header.setSectionsClickable(True)
        header.setToolTip("Click a column heading to sort each group by it; click again to reverse.")
        self.delegate = CellDelegate(page.host.theme, self)
        self.setItemDelegate(self.delegate)

    def drawBranches(self, painter: QPainter, rect: QRect, index: QModelIndex | QPersistentModelIndex) -> None:
        first = self.model().index(index.row(), 0, index.parent())
        background = first.data(Qt.ItemDataRole.BackgroundRole)
        if isinstance(background, QBrush) and not self.selectionModel().isSelected(first):
            painter.fillRect(rect, background)
        super().drawBranches(painter, rect, index)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)
        plain = not (mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier))
        page = self.page
        if alt and key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            page.host.month_step(-1 if key == Qt.Key.Key_Left else 1)
            return
        actions: dict[int, Callable[[], object]] = {
            Qt.Key.Key_Return: page.edit,
            Qt.Key.Key_Enter: page.edit,
            Qt.Key.Key_F2: page.inline_amount,
            Qt.Key.Key_Space: page.toggle_status,
            Qt.Key.Key_N: page.notes,
            Qt.Key.Key_Delete: page.delete,
        }
        if plain and key in actions:
            actions[key]()
            return
        super().keyPressEvent(event)


class CellEditor(QFrame):
    """A line edit or combobox over one Month cell (§5.2 inline edit).

    Enter (or picking from the list) calls ``on_commit(text)``, which returns an
    error to keep the editor open with the message, or None to close it.
    Escape and clicking away cancel without saving.
    """

    def __init__(self, tree: MonthTree, rect: QRect, *, text: str, hint: str, choices: list[str] | None,
                 editable_combo: bool, on_commit: Callable[[str], str | None], on_close: Callable[[], None]) -> None:
        super().__init__(tree.viewport())
        self.tree, self.on_commit, self.on_close = tree, on_commit, on_close
        self.busy = False
        self.closed = False
        self.setFrameShape(QFrame.Shape.NoFrame)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(2)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.field: QLineEdit | QComboBox
        if choices is not None:
            combo = QComboBox()
            combo.addItems(choices)
            combo.setEditable(editable_combo)
            combo.setCurrentText(text)
            combo.activated.connect(lambda _i: self.commit())
            self.field = combo
        else:
            entry = QLineEdit(text)
            entry.selectAll()
            self.field = entry
        self.field.installEventFilter(self)
        if isinstance(self.field, QComboBox) and self.field.lineEdit() is not None:
            line = self.field.lineEdit()
            assert line is not None
            line.installEventFilter(self)
        row.addWidget(self.field)
        self.hint = QLabel(hint)
        self.hint.setObjectName("CellHint")
        self.hint.setVisible(bool(hint))
        row.addWidget(self.hint)
        row.addStretch(1)
        box.addLayout(row)
        self.error = QLabel("")
        self.error.setObjectName("CellError")
        self.error.hide()
        box.addWidget(self.error, 0, Qt.AlignmentFlag.AlignLeft)
        width = max(rect.width(), 150)
        self.field.setFixedWidth(width)
        self.field.setFixedHeight(max(rect.height(), self.field.sizeHint().height()))
        self.move(rect.left(), rect.top() - max(0, (self.field.height() - rect.height()) // 2))
        self.resize(tree.viewport().width() - rect.left(), self.sizeHint().height() + 40)
        self.show()
        self.raise_()
        self.field.setFocus()
        app = QApplication.instance()
        assert isinstance(app, QApplication)
        app.focusChanged.connect(self._focus_changed)

    def text(self) -> str:
        """Return what is typed or picked."""
        return self.field.currentText() if isinstance(self.field, QComboBox) else self.field.text()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            if event.key() == Qt.Key.Key_Escape:
                self.cancel()
                return True
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                # Handled here so the key never reaches the table (where Enter opens Edit).
                self.commit()
                return True
        return False

    def commit(self) -> None:
        """Save what's typed; keep the editor open with the reason when it's refused."""
        if self.closed or self.busy:
            return
        self.busy = True
        try:
            message = self.on_commit(self.text())
        finally:
            self.busy = False
        if self.closed:
            return
        if message:
            self.error.setText(message)
            self.error.show()
            self.adjustSize()
            self.field.setFocus()
        else:
            self.close_editor()

    def cancel(self) -> None:
        """Close without saving."""
        self.close_editor()

    def _focus_changed(self, _old: QWidget | None, new: QWidget | None) -> None:
        if self.busy or self.closed:
            return
        QTimer.singleShot(0, self._check_focus)

    def _check_focus(self) -> None:
        if self.busy or self.closed or not shiboken6.isValid(self):
            return  # already gone (e.g. the table was rebuilt before this deferred check ran)
        focus = QApplication.focusWidget()
        if focus is None or self.isAncestorOf(focus) or focus is self.field:
            return  # still in the editor, or the whole window lost focus (another app)
        if isinstance(self.field, QComboBox) and self.field.view().isVisible():
            return
        if QApplication.activeModalWidget() is not None:
            return
        self.close_editor()

    def close_editor(self) -> None:
        """Remove the editor and tell the page."""
        if self.closed:
            return
        self.closed = True
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.focusChanged.disconnect(self._focus_changed)
        self.hide()
        self.deleteLater()
        self.on_close()


class MonthPage(QWidget):
    """Everything on the Month tab."""

    def __init__(self, host: MainWindow) -> None:
        super().__init__()
        self.setObjectName("Page")
        self.host = host
        self.editor: CellEditor | None = None
        self._items_month: str | None = None
        self._building = False
        self.type_filter = ""  # "" = every type (session only)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 18, 24, 18)
        outer.setSpacing(14)
        outer.addLayout(self._month_bar())
        outer.addLayout(self._stats_row())
        self.split = QSplitter(Qt.Orientation.Vertical)
        self.split.setChildrenCollapsible(False)
        table_holder = QWidget()
        holder_box = QVBoxLayout(table_holder)
        holder_box.setContentsMargins(0, 0, 0, 0)
        self.tree = MonthTree(self)
        holder_box.addWidget(self.tree)
        self.split.addWidget(table_holder)
        self.audit = AuditPanel(host, self.refresh, self.hide_audit)
        self.audit.hide()
        self.split.addWidget(self.audit)
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 1)
        outer.addWidget(self.split, 1)
        outer.addLayout(self._button_row())
        self._empty_hint()
        self.tree.itemSelectionChanged.connect(self._selection_changed)
        self.tree.itemDoubleClicked.connect(self._double_clicked)
        self.tree.itemClicked.connect(self._clicked)
        self.tree.itemExpanded.connect(lambda item: self._remember_section(item, True))
        self.tree.itemCollapsed.connect(lambda item: self._remember_section(item, False))
        self.tree.verticalScrollBar().valueChanged.connect(lambda _v: self.cancel_edit())
        self.tree.header().sectionResized.connect(lambda *_: self.cancel_edit())
        host.theme.changed.connect(self._repaint)
        host.theme.changed.connect(self._fit_title)
        self.fill_months()
        self.refresh()

    # -- layout ---------------------------------------------------------------
    def _month_bar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.btn_prev = button("‹", "Previous month (Alt+Left)", lambda: self.step(-1))
        self.btn_next = button("›", "Next month (Alt+Right)", lambda: self.step(1))
        for b in (self.btn_prev, self.btn_next):
            b.setProperty("step", True)
        self.month_combo = QComboBox()
        self.month_combo.setToolTip("Selected month")
        self.month_combo.setMinimumContentsLength(8)
        self.month_combo.activated.connect(lambda _i: self.set_month(self.month_combo.currentText()))
        self.title = label("", "title")
        bar.addWidget(self.title)
        bar.addSpacing(12)
        bar.addWidget(self.btn_prev)
        bar.addWidget(self.month_combo)
        bar.addWidget(self.btn_next)
        bar.addStretch(1)
        bar.addWidget(muted("Group by", wrap=False))
        self.group_buttons: dict[str, QPushButton] = {}
        self.group_set = QButtonGroup(self)
        self.group_set.setExclusive(True)
        tips = {"account": "One list per account: everything paid from or into it, sortable by date.",
                "section": "The fixed sections: Checking, Spent from Checking, Credit Cards, Loans, "
                           "Charged to Cards, Income."}
        for i, key in enumerate(MONTH_GROUPS):
            b = QPushButton(GROUPING_LABELS[key])
            b.setCheckable(True)
            b.setAutoDefault(False)
            b.setProperty("segment", "left" if i == 0 else "right")
            b.setToolTip(tips[key])
            self.group_set.addButton(b, i)
            self.group_buttons[key] = b
            bar.addWidget(b)
            if i == 0:
                bar.addSpacing(-bar.spacing())
        self.group_buttons[self.grouping].setChecked(True)
        self.group_set.idClicked.connect(lambda i: self.set_grouping(MONTH_GROUPS[i]))
        bar.addSpacing(12)
        self.type_combo = QComboBox()
        self.type_combo.setToolTip("Show only rows of one Type")
        self.type_combo.addItem(ALL_TYPES)
        self.type_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.type_combo.activated.connect(lambda _i: self.set_type_filter(self.type_combo.currentText()))
        bar.addWidget(self.type_combo)
        return bar

    @property
    def grouping(self) -> str:
        """The Month table's grouping, "account" or "section" (remembered in prefs)."""
        return valid_month_group(self.host.prefs.get("month_group"))

    def set_grouping(self, grouping: str) -> None:
        """Group the Month table by account or by section, and remember the choice."""
        grouping = valid_month_group(grouping)
        self.group_buttons[grouping].setChecked(True)
        if grouping == self.grouping:
            return
        self.host.prefs["month_group"] = grouping
        save_prefs(self.host.prefs)
        self.refresh()

    def set_type_filter(self, type_name: str) -> None:
        """Show only rows of type ``type_name`` ("All types" or "" shows every row)."""
        self.type_filter = "" if type_name == ALL_TYPES else type_name
        self.refresh()

    def _fill_types(self, rows: tuple[MonthRow, ...]) -> None:
        """List the month's types in the Type filter; drop the filter when its type is gone."""
        names = type_names(rows)
        if self.type_filter and self.type_filter not in names:
            self.type_filter = ""
        self.type_combo.blockSignals(True)
        self.type_combo.clear()
        self.type_combo.addItem(ALL_TYPES)
        self.type_combo.addItems(list(names))
        self.type_combo.setCurrentText(self.type_filter or ALL_TYPES)
        self.type_combo.blockSignals(False)

    def _fit_title(self) -> None:
        """Give the month title the width of the longest month name, so ‹ › don't move (§5.1)."""
        self.title.ensurePolished()
        fm = self.title.fontMetrics()
        digit = max(fm.horizontalAdvance(d) for d in "0123456789")
        widest = max(fm.horizontalAdvance(f"{name} ") for name in MONTH_NAMES)
        self.title.setFixedWidth(widest + 4 * digit + fm.horizontalAdvance("0"))

    def _stats_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(12)
        self.stat_cards: dict[str, StatCard] = {}
        for key, caption in (("checking", "CHECKING"), ("income", "INCOME"), ("expenses", "EXPENSES"),
                             ("left_over", "LEFT OVER"), ("end_checking", "END CHECKING")):
            card = StatCard(caption)
            self.stat_cards[key] = card
            row.addWidget(card)
        self.paid_card = StatCard("PAID / DUE")
        self.paid_bar = QProgressBar()
        self.paid_bar.setRange(0, 1000)
        self.paid_bar.setTextVisible(False)
        self.paid_card.extra.addWidget(self.paid_bar)
        self.paid_caption = muted("", wrap=False)
        self.paid_card.extra.addWidget(self.paid_caption)
        row.addWidget(self.paid_card)
        return row

    def _button_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_add = button("+ Add", "Add an entity (Ctrl+N)", self.add, primary=True)
        self.btn_edit = button("Edit", "Edit the selected entity (Enter)", self.edit, tone="edit")
        self.btn_del = button("Delete", "Delete the selected entity (Delete)", self.delete, danger=True)
        self.btn_deact = button("Deactivate…", "Stop the selected entity from a month on", self.deactivate,
                                tone="edit")
        self.btn_pay = button("Bi-weekly…", "Monthly income only: build each month's rows from bi-weekly paychecks",
                              self.paychecks, tone="edit")
        self.btn_audit = button("Run Audit", "Compare this month to the GnuCash book", self.run_audit, tone="tool")
        self.btn_collapse = button("Collapse all", "Collapse every group", self.collapse_all)
        self.btn_expand = button("Expand all", "Expand every group", self.expand_all)
        for b in (self.btn_add, self.btn_edit, self.btn_del, self.btn_deact, self.btn_pay):
            row.addWidget(b)
        row.addSpacing(8)
        row.addWidget(self.btn_audit)
        row.addStretch(1)
        row.addWidget(self.btn_collapse)
        row.addWidget(self.btn_expand)
        return row

    def _empty_hint(self) -> None:
        self.empty = QFrame(self.tree.viewport())
        self.empty.setObjectName("EmptyHint")
        box = QVBoxLayout(self.empty)
        box.setContentsMargins(28, 22, 28, 22)
        self.empty_msg = label("", "heading", wrap=True)
        self.empty_msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_go = button("Go", "Show the month where your items are", self.go_to_items, primary=True)
        box.addWidget(self.empty_msg)
        box.addWidget(self.empty_go, 0, Qt.AlignmentFlag.AlignCenter)
        self.empty.hide()
        self.tree.viewport().installEventFilter(self)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self.tree.viewport() and event.type() == QEvent.Type.Resize:
            self._place_empty()
        if obj is self.tree.viewport() and event.type() == QEvent.Type.ToolTip:
            return self._cell_tooltip(event)
        return False

    def _place_empty(self) -> None:
        vp = self.tree.viewport()
        width = min(520, max(260, vp.width() - 40))
        self.empty.setFixedWidth(width)
        self.empty.adjustSize()
        self.empty.move((vp.width() - width) // 2, max(20, int(vp.height() * 0.3) - self.empty.height() // 2))

    # -- month ----------------------------------------------------------------
    def fill_months(self) -> None:
        """List 12 months either side of the selected one and enable ‹ / ›."""
        month = self.host.selected_month
        if not month:
            return
        self.month_combo.blockSignals(True)
        self.month_combo.clear()
        self.month_combo.addItems(surrounding_months(month, 12))
        self.month_combo.setCurrentText(month)
        self.month_combo.blockSignals(False)
        prev_ok, next_ok = step_buttons_enabled(month)
        self.btn_prev.setEnabled(prev_ok)
        self.btn_next.setEnabled(next_ok)
        self.title.setText(month_title(month))
        self._fit_title()

    def step(self, delta: int) -> None:
        """Move one month back or forward (does nothing at the year bounds)."""
        if not self.host.selected_month:
            return
        try:
            nxt = add_months(self.host.selected_month, delta)
        except ValidationError:
            return
        self.set_month(nxt)

    def set_month(self, month: str) -> None:
        """Show ``month`` and remember it as the last viewed month."""
        try:
            month = parse_month(month)
        except ValidationError:
            return
        self.host.selected_month = month
        self.host.prefs["last_viewed_month"] = month
        save_prefs(self.host.prefs)
        self.fill_months()
        self.refresh()

    def go_to_items(self) -> None:
        """Jump to the nearest month that has items."""
        if self._items_month:
            self.set_month(self._items_month)

    # -- table ----------------------------------------------------------------
    def refresh(self) -> None:
        """Rebuild the table and totals from the database."""
        self.cancel_edit()
        keep = self.selected_entity_id()
        self.audit.data_changed(self.host.selected_month)
        month = self.host.selected_month
        self._building = True
        self.tree.setSortingEnabled(False)  # filled unsorted, then sorted once
        self.tree.clear()
        try:
            if not month:
                self._show_empty(None)
                return
            snap = load(self.host.store)
            view = build_month(snap, month)
            self._show_totals(view.totals)
            everything = all_rows(view)
            self._fill_types(everything)
            if self.grouping == "account":
                self._fill_by_account(snap, month, with_type(everything, self.type_filter))
            else:
                self._fill_by_section(snap, month, view.rows, view.totals.sections)
            self._fit_columns()
            self._show_empty(None if self.tree.topLevelItemCount() else snap)
        finally:
            self.tree.setSortingEnabled(True)  # sorts by the header's current column and order
            self._building = False
        if keep is not None:
            self.select_entity(keep)
        self.sync_buttons()
        self.host.refresh_projections()

    def _group_item(self, cells: tuple[str, ...], place: int) -> MonthItem:
        """Return a bold, tinted group (or section) row holding ``cells``, sorted at ``place``."""
        pal = self.host.theme.palette
        bold = QFont(self.tree.font())
        bold.setBold(True)
        parent = MonthItem(list(cells), place)
        for c in range(len(MONTH_COLUMNS)):
            parent.setFont(c, bold)
            parent.setBackground(c, QBrush(QColor(pal.surface_alt)))
        parent.setTextAlignment(COL["amount"], Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.tree.addTopLevelItem(parent)
        return parent

    def _entity_item(self, snap: BudgetData, month: str, row: MonthRow) -> MonthItem:
        """Return the table row of one entity, styled and with its sort keys."""
        pal = self.host.theme.palette
        stored = None
        if row.entity.kind == "card" and row.amount_cents is not None:
            stored = self.host.store.amount_in_effect(row.entity.id, month)
        texts = row_texts(row, stored is not None, notes_tooltip(snap, row.entity, month), self.grouping)
        child = MonthItem(list(texts.cells), row_sort_keys(row, month, self.grouping))
        child.setData(0, ENTITY_ROLE, row.entity.id)
        child.setData(0, TIP_ROLE, (texts.tooltip_name, texts.tooltip_notes))
        child.setData(0, KIND_ROLE, row.entity.kind)
        for key_c in RIGHT_ALIGNED:
            child.setTextAlignment(COL[key_c], Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if texts.due:
            for c in range(len(MONTH_COLUMNS)):
                child.setBackground(c, QBrush(QColor(pal.due_row)))
        if row.overlap:
            child.setForeground(0, QBrush(QColor(pal.warn)))
        if self.grouping == "account" and row.entity.kind == "income" and row.amount_cents:
            child.setForeground(COL["amount"], QBrush(QColor(pal.good)))
        return child

    def _fill_by_section(self, snap: BudgetData, month: str, rows: Mapping[str, tuple[MonthRow, ...]],
                         totals: Mapping[str, int]) -> None:
        """Fill the table with the fixed sections (Group by Section, §5.1)."""
        open_state = sections_with(self.host.prefs.get("sections_open"), {})
        for place, key in enumerate(SECTIONS):
            shown = with_type(rows[key], self.type_filter)
            if not shown:
                continue
            total = totals[key] if not self.type_filter else sum(r.amount_cents or 0 for r in shown)
            parent = self._group_item((SECTION_TITLES[key], "", format_money(total), "", "", "", "", ""), place)
            parent.setData(0, SECTION_ROLE, key)
            for row in shown:
                parent.addChild(self._entity_item(snap, month, row))
            parent.setExpanded(open_state.get(key, True))

    def _fill_by_account(self, snap: BudgetData, month: str, rows: tuple[MonthRow, ...]) -> None:
        """Fill the table with one group per account (Group by Account, §5.1)."""
        pal = self.host.theme.palette
        open_state = clean_groups_open(self.host.prefs.get("groups_open"))
        for place, group in enumerate(account_groups(snap, rows)):
            parent = self._group_item(group_cells(group), place)
            parent.setData(0, GROUP_ROLE, group.key)
            if group.net < 0:
                parent.setForeground(COL["amount"], QBrush(QColor(pal.warn)))
            elif group.net > 0:
                parent.setForeground(COL["amount"], QBrush(QColor(pal.good)))
            for row in group.rows:
                parent.addChild(self._entity_item(snap, month, row))
            parent.setExpanded(open_state.get(group.key, True))

    def _repaint(self) -> None:
        """Theme or text size changed: redraw rows (tints come from the palette)."""
        busy, self.audit.busy = self.audit.busy, True
        try:
            self.refresh()
        finally:
            self.audit.busy = busy

    def _show_totals(self, totals: object) -> None:
        from budgetbuddy.monthview import MonthTotals

        assert isinstance(totals, MonthTotals)
        for stat in month_stats(totals):
            self.stat_cards[stat.key].show_value(stat.value, stat.tone, stat.tip, stat.note)
        share, caption = paid_share(totals)
        self.paid_bar.setValue(share)
        self.paid_card.value.setText(f"{share // 10}%" if totals.expenses > 0 else "—")
        self.paid_caption.setText(caption)
        self.paid_card.setToolTip("Bills marked Paid, out of this month's Expenses.")
        self.setAccessibleDescription(totals_line(totals))
        self.totals_text = totals_line(totals)

    def _show_empty(self, snap: object | None) -> None:
        from budgetbuddy.snapshot import BudgetData

        month = self.host.selected_month
        target = nearest_month_with_items(snap, month) if isinstance(snap, BudgetData) and month else None
        hint = empty_month_hint(month, target) if month else None
        self._items_month = target
        if hint is None:
            self.empty.hide()
            return
        self.empty_msg.setText(hint[0])
        self.empty_go.setText(hint[1])
        self._place_empty()
        self.empty.show()

    def _fit_columns(self) -> None:
        fm = self.tree.fontMetrics()
        caps = {"name": 300, "type": 200, "amount": 190, "pay": 190, "day": 70, "status": 130, "notes": 70}
        mins = {"name": 140, "type": 110, "amount": 120, "pay": 110, "day": 48, "status": 110, "notes": 64}
        for key, cap in caps.items():
            c = COL[key]
            widest = fm.horizontalAdvance(MONTH_HEADINGS[c]) + 34
            for i in range(self.tree.topLevelItemCount()):
                top = self.tree.topLevelItem(i)
                assert top is not None
                widest = max(widest, fm.horizontalAdvance(top.text(c)) + 40 + (24 if c == 0 else 0))
                for j in range(top.childCount()):
                    child = top.child(j)
                    assert child is not None
                    widest = max(widest, fm.horizontalAdvance(child.text(c)) + 40 + (40 if c == 0 else 0))
            self.tree.setColumnWidth(c, max(mins[key], min(cap * self.host.theme.size // 11, widest)))

    def selected_entity_id(self) -> int | None:
        """Return the entity of the selected row, or None (section row or nothing)."""
        items = self.tree.selectedItems()
        if not items:
            return None
        data = items[0].data(0, ENTITY_ROLE)
        return None if data is None else int(data)

    def _item_of(self, entity_id: int) -> QTreeWidgetItem | None:
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            assert top is not None
            for j in range(top.childCount()):
                child = top.child(j)
                if child is not None and child.data(0, ENTITY_ROLE) == entity_id:
                    return child
        return None

    def select_entity(self, entity_id: int) -> bool:
        """Select ``entity_id``'s row if it is shown; True when it was."""
        item = self._item_of(entity_id)
        if item is None:
            return False
        self.tree.setCurrentItem(item)
        item.setSelected(True)
        self.tree.scrollToItem(item)
        return True

    def sync_buttons(self) -> None:
        """Enable Edit / Delete / Deactivate on an entity row; Bi-weekly on a monthly income."""
        eid = self.selected_entity_id()
        on = eid is not None
        for b in (self.btn_edit, self.btn_del, self.btn_deact):
            b.setEnabled(on)
        pay_ok = eid is not None and can_calculate(attach_kinds(load(self.host.store), self.host.store.entity(eid)))
        self.btn_pay.setEnabled(pay_ok)
        self.btn_audit.setEnabled(self.host.selected_month is not None)

    def _selection_changed(self) -> None:
        self.sync_buttons()
        items = self.tree.selectedItems()
        if not items or self.editor is not None:
            return
        tips = items[0].data(0, TIP_ROLE)
        if tips:
            text = "\n".join(t for t in (tips[1], tips[0]) if t)
            if text:
                rect = self.tree.visualItemRect(items[0])
                x = self.tree.columnViewportPosition(COL["notes"])
                QToolTip.showText(self.tree.viewport().mapToGlobal(QPoint(x, rect.bottom())), text, self.tree)

    def selection_tip(self) -> str:
        """Return the tooltip shown for the selected row (notes, then the ⚠ overlap)."""
        items = self.tree.selectedItems()
        tips = items[0].data(0, TIP_ROLE) if items else None
        return "\n".join(t for t in (tips[1], tips[0]) if t) if tips else ""

    def _cell_tooltip(self, event: QEvent) -> bool:
        from PySide6.QtGui import QHelpEvent

        if not isinstance(event, QHelpEvent):
            return False
        item = self.tree.itemAt(event.pos())
        column = self.tree.columnAt(event.pos().x())
        text = self.cell_tip(item, column)
        if text:
            QToolTip.showText(event.globalPos(), text, self.tree)
        else:
            QToolTip.hideText()
        return True

    @staticmethod
    def cell_tip(item: QTreeWidgetItem | None, column: int) -> str:
        """Return the hover tooltip of a cell: notes on Notes, the overlap on Name."""
        if item is None:
            return ""
        tips = item.data(0, TIP_ROLE)
        if not tips:
            return ""
        if column == COL["notes"]:
            return str(tips[1])
        if column == COL["name"]:
            return str(tips[0])
        return ""

    def _clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if item.data(0, ENTITY_ROLE) is None:
            return
        if column == COL["status"]:
            QTimer.singleShot(0, self.toggle_status)
        elif column == COL["notes"]:
            QTimer.singleShot(0, self.notes)

    def _double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if item.data(0, ENTITY_ROLE) is None:
            item.setExpanded(not item.isExpanded())
            return
        if column in (COL["status"], COL["notes"]):
            return  # single-click cells; a double-click does nothing extra (§5.2)
        QTimer.singleShot(0, self.edit)

    def _remember_section(self, item: QTreeWidgetItem, is_open: bool) -> None:
        if self._building:
            return
        group = item.data(0, GROUP_ROLE)
        if group is not None:
            self._save_groups({str(group): is_open})
            return
        key = item.data(0, SECTION_ROLE)
        if key is not None:
            self._save_sections({str(key): is_open})

    def _save_groups(self, changes: dict[str, bool]) -> None:
        prefs = self.host.prefs
        prefs["groups_open"] = {**clean_groups_open(prefs.get("groups_open")), **changes}
        save_prefs(prefs)

    def _save_sections(self, changes: dict[str, bool]) -> None:
        prefs = self.host.prefs
        prefs["sections_open"] = sections_with(prefs.get("sections_open"), changes)
        save_prefs(prefs)

    def expand_all(self) -> None:
        """Open every section."""
        self._set_sections_open(True)

    def collapse_all(self) -> None:
        """Close every section."""
        self._set_sections_open(False)

    def _set_sections_open(self, is_open: bool) -> None:
        sections: dict[str, bool] = {}
        groups: dict[str, bool] = {}
        self._building = True
        try:
            for i in range(self.tree.topLevelItemCount()):
                top = self.tree.topLevelItem(i)
                assert top is not None
                top.setExpanded(is_open)
                if top.data(0, GROUP_ROLE) is not None:
                    groups[str(top.data(0, GROUP_ROLE))] = is_open
                elif top.data(0, SECTION_ROLE) is not None:
                    sections[str(top.data(0, SECTION_ROLE))] = is_open
        finally:
            self._building = False
        if sections:
            self._save_sections(sections)
        if groups:
            self._save_groups(groups)

    # -- actions --------------------------------------------------------------
    def _undoable(self) -> object:
        return self.host.undo.action(self.host.store.conn)

    def add(self) -> None:
        """Add an entity: pick a type, then the Edit dialog."""
        month = self.host.selected_month
        if not month:
            return
        tid = pick_type(self.host, self.host.store)
        if tid is None:
            return
        with self.host.undo.action(self.host.store.conn):
            saved = entity_dialog(self.host, self.host.store, self.host.prompts, month=month, type_id=tid)
        if saved:
            self.refresh()

    def edit(self) -> None:
        """Open the Edit dialog of the selected entity."""
        eid, month = self.selected_entity_id(), self.host.selected_month
        if eid is None or not month:
            return
        with self.host.undo.action(self.host.store.conn):
            saved = entity_dialog(self.host, self.host.store, self.host.prompts, month=month,
                                  entity=self.host.store.entity(eid))
        if saved:
            self.refresh()

    def edit_entity(self, entity_id: int) -> None:
        """Select ``entity_id`` (if shown) and open its Edit dialog."""
        if self.select_entity(entity_id):
            self.edit()

    def delete(self) -> None:
        """Delete the selected entity after a confirmation (one undo step)."""
        eid = self.selected_entity_id()
        if eid is None:
            return
        store, prompts = self.host.store, self.host.prompts
        ent = store.entity(eid)
        deps = store.dependents(eid)
        if deps and ent.kind in ("checking", "card"):
            # §4.0: it can't be deleted while used; offer to deactivate instead.
            if prompts.ask(f"{ent.name} can't be deleted while it's used by: "
                           + ", ".join(d.name for d in deps)
                           + ".\n\nDeactivate it instead (stop it from a month on)?", "Delete", ok="Deactivate…"):
                self.deactivate()
            return
        msg = f"Delete {ent.name}? It's removed from every month. To stop it from now on, use Deactivate."
        if deps:
            msg += "\n\nStill used by: " + ", ".join(d.name for d in deps)
        if not prompts.ask(msg, "Delete", ok="Delete", danger=True):
            return
        try:
            with self.host.undo.action(store.conn):
                store.delete_entity(eid)
        except ValidationError as exc:
            prompts.error(str(exc))
            return
        self.refresh()

    def deactivate(self) -> None:
        """Open the Deactivate dialog for the selected entity."""
        eid, month = self.selected_entity_id(), self.host.selected_month
        if eid is None or not month:
            return
        with self.host.undo.action(self.host.store.conn):
            saved = deactivate_dialog(self.host, self.host.store, self.host.store.entity(eid), month)
        if saved:
            self.refresh()

    def paychecks(self) -> None:
        """Open Bi-weekly for the selected monthly income, then keep a row of the series selected."""
        eid, month = self.selected_entity_id(), self.host.selected_month
        if eid is None or not month:
            return
        store = self.host.store
        ent = attach_kinds(load(store), store.entity(eid))
        if not can_calculate(ent):
            return
        with self.host.undo.action(store.conn):
            saved = paycheck_dialog(self.host, store, ent, month)
        if not saved:
            return
        self.refresh()
        base = paychecks.base_name(store, ent)
        seg = next((e for e in paychecks.segments(store, base) if e.is_in_range(month)), None)
        if seg is not None:
            self.select_entity(seg.id)

    def notes(self) -> None:
        """Open the Notes dialog of the selected entity."""
        eid, month = self.selected_entity_id(), self.host.selected_month
        if eid is None or not month:
            return
        with self.host.undo.action(self.host.store.conn):
            saved = notes_dialog(self.host, self.host.store, self.host.store.entity(eid), month)
        if saved:
            self.refresh()

    def toggle_status(self) -> None:
        """Switch the selected bill between Paid and Due (one undo step)."""
        eid, month = self.selected_entity_id(), self.host.selected_month
        if eid is None or not month:
            return
        with self.host.undo.action(self.host.store.conn):
            changed = self.host.store.toggle_paid(eid, month)
        if changed:
            self.refresh()

    # -- inline edit (§5.2) ---------------------------------------------------
    def inline_amount(self) -> None:
        """F2: edit the selected row's Amount / Balance cell in place."""
        eid = self.selected_entity_id()
        if eid is not None:
            self.begin_edit(eid, "amount")

    def begin_edit(self, entity_id: int, key: str) -> bool:
        """Open the cell editor on one cell; False when that cell isn't inline-editable."""
        month = self.host.selected_month
        item = self._item_of(entity_id)
        if item is None or not month:
            return False
        store = self.host.store
        ent = store.entity(entity_id)
        if not inline.editable(ent, key):
            return False
        self.cancel_edit()
        QToolTip.hideText()
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)
        rect = self.tree.visualItemRect(item)
        column = COL[key]
        cell = QRect(self.tree.columnViewportPosition(column), rect.top(), self.tree.columnWidth(column),
                     rect.height())
        start = inline.start_editor(load(store), ent, key, month)
        choices = None if start.choices is None else [lbl for _i, lbl in start.choices]
        self.editor = CellEditor(
            self.tree, cell, text=start.text, hint=start.hint, choices=choices,
            editable_combo=start.editable_combo,
            on_commit=lambda text: self._commit_edit(entity_id, key, text), on_close=self._editor_closed,
        )
        return True

    def _commit_edit(self, entity_id: int, key: str, text: str) -> str | None:
        store, month = self.host.store, self.host.selected_month
        assert month is not None
        try:
            with self.host.undo.action(store.conn):
                result = inline.save(store, entity_id, key, text, month, lambda: ask_fork(self.host, month))
        except ValidationError as exc:
            return str(exc)
        editor = self.editor
        if editor is not None:
            editor.close_editor()
        if result.changed:
            self.refresh()
            self.select_entity(entity_id)
        if result.message:
            self.host.prompts.warn(result.message, "Same name")
        return None

    def _editor_closed(self) -> None:
        self.editor = None
        self.tree.setFocus()

    def cancel_edit(self) -> None:
        """Close an open cell editor without saving (scrolling, resizing, refresh)."""
        if self.editor is not None and not self.editor.busy:
            self.editor.cancel()

    # -- audit ----------------------------------------------------------------
    def run_audit(self) -> None:
        """Audit the selected month; findings show in the panel below the table (§6.4)."""
        self.show_audit()
        self.audit.run()

    def show_audit(self) -> None:
        """Show the audit panel."""
        self.audit.show()

    def hide_audit(self) -> None:
        """Hide the audit panel."""
        self.audit.hide()

    def toggle_audit(self) -> None:
        """Ctrl+Shift+A: hide the audit panel if it is shown, else show it."""
        if self.audit.isVisible():
            self.hide_audit()
        else:
            self.show_audit()
