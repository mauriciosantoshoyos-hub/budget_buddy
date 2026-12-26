"""The Projections tab: start, horizon, stat cards, charts, by-month, warnings, payoff (§7)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QModelIndex, QObject, QPersistentModelIndex, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QSplitter,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from budgetbuddy.months import surrounding_months
from budgetbuddy.prefs import HORIZONS, save_prefs
from budgetbuddy.projection import Simulation, simulate
from budgetbuddy.snapshot import load
from budgetbuddy.ui.charts import LineChart
from budgetbuddy.ui.logic import (
    MONTH_TABLE,
    PAYOFF_TABLE,
    month_table_rows,
    payoff_cells,
    payoff_progress,
    projection_series,
    summary_stats,
    summary_text,
)
from budgetbuddy.ui.widgets import StatCard, Theme, button, label, muted

if TYPE_CHECKING:
    from budgetbuddy.ui.main import MainWindow

PROGRESS_ROLE = Qt.ItemDataRole.UserRole + 3


def table(columns: tuple[tuple[str, str], ...], stretch: str) -> QTreeWidget:
    """Return a flat read-only table with ``columns`` (key, heading); ``stretch`` fills the width."""
    tree = QTreeWidget()
    tree.setRootIsDecorated(False)
    tree.setHeaderLabels([h for _k, h in columns])
    tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    tree.setUniformRowHeights(True)
    header = tree.header()
    header.setStretchLastSection(False)
    header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    keys = [k for k, _h in columns]
    if stretch in keys:
        header.setSectionResizeMode(keys.index(stretch), QHeaderView.ResizeMode.Stretch)
    for i in range(1, len(columns)):
        tree.headerItem().setTextAlignment(i, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return tree


class ProgressDelegate(QStyledItemDelegate):
    """Draws the Payoff list's Progress cell as a bar with its percentage."""

    def __init__(self, theme: Theme, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.theme = theme

    def paint(self, painter: QPainter, option: QStyleOptionViewItem,
              index: QModelIndex | QPersistentModelIndex) -> None:
        share = index.data(PROGRESS_ROLE)
        if share is None:
            super().paint(painter, option, index)
            return
        pal = self.theme.palette
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = option.rect.adjusted(8, 0, -8, 0)
        text = f"{round(float(share) * 100)}%"
        tw = option.fontMetrics.horizontalAdvance("100%") + 8
        bar = QRectF(r.left(), r.center().y() - 3.5, max(10, r.width() - tw), 7)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(pal.surface_alt))
        painter.drawRoundedRect(bar, 3.5, 3.5)
        fill = QRectF(bar.left(), bar.top(), bar.width() * float(share), bar.height())
        painter.setBrush(QColor(pal.good))
        painter.drawRoundedRect(fill, 3.5, 3.5)
        painter.setPen(QColor(pal.muted))
        painter.drawText(QRectF(bar.right() + 6, r.top(), tw, r.height()),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, text)
        painter.restore()


class ProjPage(QWidget):
    """Everything on the Projections tab."""

    def __init__(self, host: MainWindow) -> None:
        super().__init__()
        self.setObjectName("Page")
        self.host = host
        self.seen_selected = host.selected_month
        self.start: str | None = host.selected_month
        self.sim: Simulation | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        outer.addWidget(scroll)
        inner = QWidget()
        inner.setObjectName("Page")
        scroll.setWidget(inner)
        box = QVBoxLayout(inner)
        box.setContentsMargins(24, 18, 24, 18)
        box.setSpacing(14)
        box.addLayout(self._controls())
        box.addLayout(self._stats())
        self.summary = muted("")
        self.summary.setToolTip("Totals over the whole horizon, from the same day-by-day run as the charts.")
        box.addWidget(self.summary)
        charts = QHBoxLayout()
        charts.setSpacing(12)
        self.chart_checking = LineChart(host.theme, "Checking")
        self.chart_debt = LineChart(host.theme, "Total debt")
        charts.addWidget(self.chart_checking)
        charts.addWidget(self.chart_debt)
        box.addLayout(charts)
        split = QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(self._payoff())
        split.addWidget(self._lower())
        split.setMinimumHeight(520)
        box.addWidget(split, 1)
        host.theme.changed.connect(self.refresh)
        self.refresh()

    def _controls(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(label("Projections", "title"))
        row.addSpacing(16)
        row.addWidget(muted("Start", wrap=False))
        self.start_box = QComboBox()
        self.start_box.setToolTip("First month of the projection. Resets to the selected month when that changes.")
        self.start_box.activated.connect(lambda _i: self._on_start())
        row.addWidget(self.start_box)
        row.addSpacing(10)
        row.addWidget(muted("Horizon", wrap=False))
        self.horizon_box = QComboBox()
        self.horizon_box.addItems([f"{h} months" for h in HORIZONS])
        self.horizon_box.setCurrentIndex(HORIZONS.index(self.horizon))
        self.horizon_box.setToolTip("How many months to project (3 / 6 / 12 / 24).")
        self.horizon_box.activated.connect(lambda i: self._on_horizon(HORIZONS[i]))
        row.addWidget(self.horizon_box)
        row.addStretch(1)
        self.btn_whatif = button("What-if…", "Try different amounts and balances against the baseline. "
                                 "Nothing is saved until Apply.", self.open_whatif, primary=True)
        row.addWidget(self.btn_whatif)
        return row

    def _stats(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(12)
        self.stat_cards: dict[str, StatCard] = {}
        for key, caption in (("income", "INCOME"), ("out", "PAID OUT"), ("interest", "INTEREST"),
                             ("checking", "CHECKING AT END"), ("debt", "DEBT AT END")):
            card = StatCard(caption)
            self.stat_cards[key] = card
            row.addWidget(card)
        return row

    def _payoff(self) -> QWidget:
        holder = QWidget()
        box = QVBoxLayout(holder)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(label("Payoff", "heading"))
        self.payoff_tree = table(PAYOFF_TABLE, "name")
        self.payoff_tree.headerItem().setTextAlignment(8, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.payoff_tree.setItemDelegateForColumn(4, ProgressDelegate(self.host.theme, self.payoff_tree))
        self.payoff_tree.header().setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.payoff_tree.setColumnWidth(4, 150)
        self.payoff_tree.setToolTip(
            "Start: balance as entered (as of its month). Current: balance at the projection start. "
            "End: balance at the end of the horizon. Progress: share of Current paid off by End. "
            "Payment: the set payment in the first month (* = it changes later). Avg. paid: average really "
            "paid per month until payoff. Months: payments left. Int./mo: interest in the first projected "
            "month. Total int.: interest until the balance reaches $0 (— when it never does).")
        box.addWidget(self.payoff_tree)
        return holder

    def _lower(self) -> QWidget:
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        left = QVBoxLayout()
        left.addWidget(label("By month", "heading"))
        self.month_tree = table(MONTH_TABLE, "")
        self.month_tree.setToolTip(
            "Bills = paid from checking. On cards = charged to cards. Net = income − bills − debt paid. "
            "Low / Checking = lowest and month-end total checking. Debt = month-end card + loan balances. "
            "Red rows: checking goes below $0 that month.")
        left.addWidget(self.month_tree)
        right = QVBoxLayout()
        right.addWidget(label("Warnings", "heading"))
        self.warn = QListWidget()
        self.warn.setWordWrap(True)
        self.warn.setToolTip("Below $0, over limit, ended accounts and overrides below auto, by date.")
        right.addWidget(self.warn)
        row.addLayout(left, 3)
        row.addLayout(right, 2)
        return holder

    @property
    def horizon(self) -> int:
        """The projection length in months (remembered in prefs)."""
        h = self.host.prefs.get("horizon")
        return h if isinstance(h, int) and h in HORIZONS else 12

    def _sync_start(self) -> None:
        sel = self.host.selected_month
        if sel != self.seen_selected or self.start is None:
            self.seen_selected = sel
            self.start = sel  # §7: resets whenever the selected month changes
        self.start_box.blockSignals(True)
        self.start_box.clear()
        if sel:
            self.start_box.addItems(surrounding_months(sel, 12))
        if self.start:
            self.start_box.setCurrentText(self.start)
        self.start_box.blockSignals(False)

    def _on_start(self) -> None:
        value = self.start_box.currentText()
        if value:
            self.start = value
            self.refresh()

    def set_start(self, month: str) -> None:
        """Project from ``month`` (as picking it in the Start list does)."""
        self.start = month
        self.refresh()

    def _on_horizon(self, horizon: int) -> None:
        self.host.prefs["horizon"] = horizon
        save_prefs(self.host.prefs)
        self.refresh()

    def open_whatif(self) -> None:
        """Open the What-if dialog for the current start and horizon."""
        if not self.start:
            return
        from budgetbuddy.ui.whatif_dialog import whatif_dialog

        whatif_dialog(self.host, self.start, self.horizon)

    def refresh(self) -> None:
        """Run the projection and show it."""
        self._sync_start()
        if not self.start:
            return
        self.horizon_box.setCurrentIndex(HORIZONS.index(self.horizon))
        sim = simulate(load(self.host.store), self.start, self.horizon)
        self.sim = sim
        checking, debt, labels = projection_series(sim)
        self.chart_checking.set_data(checking, labels)
        self.chart_debt.set_data(debt, labels)
        for stat in summary_stats(sim):
            self.stat_cards[stat.key].show_value(stat.value, stat.tone, stat.tip, stat.note)
        self.summary.setText(summary_text(sim))
        self._fill_warnings(sim)
        self._fill_months(sim)
        self._fill_payoff(sim)

    def _fill_warnings(self, sim: Simulation) -> None:
        pal = self.host.theme.palette
        self.warn.clear()
        if not sim.warnings:
            item = QListWidgetItem("✓  No warnings.")
            item.setForeground(QBrush(QColor(pal.good)))
            self.warn.addItem(item)
            return
        for w in sim.warnings:
            item = QListWidgetItem(f"⚠  {w.message}")
            item.setForeground(QBrush(QColor(pal.warn)))
            self.warn.addItem(item)

    def _fill_months(self, sim: Simulation) -> None:
        pal = self.host.theme.palette
        self.month_tree.clear()
        for cells, negative in month_table_rows(sim):
            item = QTreeWidgetItem(list(cells))
            for c in range(1, len(cells)):
                item.setTextAlignment(c, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if negative:
                for c in range(len(cells)):
                    item.setForeground(c, QBrush(QColor(pal.warn)))
            self.month_tree.addTopLevelItem(item)

    def _fill_payoff(self, sim: Simulation) -> None:
        self.payoff_tree.clear()
        for p in sim.payoff:
            cells = payoff_cells(p)
            item = QTreeWidgetItem(list(cells))
            for c in range(1, len(cells)):
                if PAYOFF_TABLE[c][0] != "payoff":
                    item.setTextAlignment(c, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            item.setData(4, PROGRESS_ROLE, payoff_progress(p))
            self.payoff_tree.addTopLevelItem(item)
        rows = max(3, len(sim.payoff))
        self.payoff_tree.setMinimumHeight(self.payoff_tree.fontMetrics().height() * 2 * (min(rows, 6) + 1))
