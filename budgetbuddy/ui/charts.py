"""Line charts drawn with QPainter (§7): own y-axis, $0 line, hover read-out.

Colors come from the theme palette (series colors cycled per account, the
$0 line in ``border``), and text follows the app's text size.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from budgetbuddy.ui.logic import SHORT_MONTHS, Series, compact_money, display_money
from budgetbuddy.ui.widgets import Theme


def nice_bounds(lo: int, hi: int, ticks: int = 4) -> tuple[int, int, int]:
    """Return a rounded (low, high, step) in cents that covers lo..hi and $0.

    Args:
        lo: the smallest value charted, in cents.
        hi: the largest value charted, in cents.
        ticks: about how many grid steps to use.
    """
    lo, hi = min(lo, 0), max(hi, 0)
    if lo == hi:
        hi = lo + 10_000
    raw = (hi - lo) / ticks
    magnitude = 10 ** (len(str(int(raw))) - 1)
    step = next(m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude >= raw)
    step_i = max(1, int(step))
    low = (lo // step_i) * step_i
    high = -((-hi) // step_i) * step_i
    return int(low), int(high), step_i


def month_ticks(labels: Sequence[str]) -> list[tuple[int, str]]:
    """Return (index, text) for the first day of each month in ``labels`` (ISO dates).

    The first point is always labeled; when the horizon is long only every
    second (or third) month is labeled so the text doesn't crowd.
    """
    starts = [i for i, d in enumerate(labels) if d.endswith("-01") or i == 0]
    every = 1 if len(starts) <= 8 else (2 if len(starts) <= 16 else 3)
    out = []
    for n, i in enumerate(starts):
        if n % every:
            continue
        year, month = labels[i][:4], int(labels[i][5:7])
        text = SHORT_MONTHS[month - 1] + (f" {year}" if month == 1 or n == 0 else "")
        out.append((i, text))
    return out


class LineChart(QWidget):
    """One chart card: a title, a legend, lines over days and a $0 line.

    Hovering shows a vertical guide with the date and every line's value.
    """

    def __init__(self, theme: Theme, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.theme = theme
        self.title = title
        self.series: tuple[Series, ...] = ()
        self.labels: tuple[str, ...] = ()
        self.legend: tuple[tuple[str, int, bool], ...] | None = None
        self.hover: int | None = None
        self.setMouseTracking(True)
        self.setMinimumHeight(170)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        theme.changed.connect(self.update)

    def sizeHint(self) -> QSize:
        return QSize(520, 230)

    def set_data(self, series: Sequence[Series], labels: Sequence[str],
                 legend: Sequence[tuple[str, int, bool]] | None = None) -> None:
        """Show ``series`` over the days in ``labels``.

        Args:
            series: the lines (values in cents per day; None = not charted).
            labels: one ISO date per day.
            legend: (text, color index, dashed) entries replacing one entry per line.
        """
        self.series = tuple(series)
        self.labels = tuple(labels)
        self.legend = None if legend is None else tuple(legend)
        self.hover = None
        self.update()

    def _values(self) -> list[int]:
        return [v for s in self.series for v in s.values if v is not None]

    def _plot_rect(self, fm: QFontMetrics, lo: int, hi: int) -> QRectF:
        line = fm.height()
        left = 18 + max(fm.horizontalAdvance(compact_money(v)) for v in (lo, hi, 0))
        legend_rows = 1
        return QRectF(left, 16 + line * (1 + legend_rows) + 10, self.width() - left - 20,
                      self.height() - (16 + line * (1 + legend_rows) + 10) - line - 18)

    def paintEvent(self, event: QPaintEvent) -> None:
        pal = self.theme.palette
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        p.setPen(QPen(QColor(pal.border), 1))
        p.setBrush(QColor(pal.surface))
        p.drawRoundedRect(card, 12, 12)
        fm = QFontMetrics(self.font())
        title_font = self.font()
        title_font.setBold(True)
        p.setFont(title_font)
        p.setPen(QColor(pal.text))
        p.drawText(QPointF(16, 14 + fm.ascent()), self.title)
        p.setFont(self.font())
        values = self._values()
        if not values:
            p.setPen(QColor(pal.muted))
            p.drawText(card, Qt.AlignmentFlag.AlignCenter, f"{self.title}: nothing to chart.")
            p.end()
            return
        lo, hi, step = nice_bounds(min(values), max(values))
        rect = self._plot_rect(fm, lo, hi)
        n = max(len(s.values) for s in self.series)

        def x_at(i: int) -> float:
            return rect.left() + rect.width() * (i / max(n - 1, 1))

        def y_at(v: float) -> float:
            return rect.bottom() - rect.height() * ((v - lo) / (hi - lo))

        self._draw_grid(p, fm, rect, lo, hi, step, y_at)
        self._draw_month_ticks(p, fm, rect, x_at)
        for s in self.series:
            self._draw_series(p, s, x_at, y_at, rect)
        self._draw_legend(p, fm)
        if self.hover is not None and 0 <= self.hover < n:
            self._draw_hover(p, fm, rect, self.hover, x_at, y_at)
        p.end()

    def _draw_grid(self, p: QPainter, fm: QFontMetrics, rect: QRectF, lo: int, hi: int, step: int,
                   y_at: Callable[[float], float]) -> None:
        pal = self.theme.palette
        grid = QColor(pal.border)
        grid.setAlpha(110)
        v = lo
        while v <= hi:
            y = y_at(v)
            p.setPen(QPen(QColor(pal.border), 1.4) if v == 0 else QPen(grid, 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            p.setPen(QColor(pal.muted))
            text = compact_money(v)
            p.drawText(QPointF(rect.left() - 8 - fm.horizontalAdvance(text), y + fm.ascent() / 2 - 1), text)
            v += step

    def _draw_month_ticks(self, p: QPainter, fm: QFontMetrics, rect: QRectF, x_at: Callable[[int], float]) -> None:
        p.setPen(QColor(self.theme.palette.muted))
        for i, text in month_ticks(self.labels):
            x = x_at(i)
            w = fm.horizontalAdvance(text)
            p.drawText(QPointF(min(max(x - w / 2, rect.left() - 4), rect.right() - w + 4),
                               rect.bottom() + 6 + fm.ascent()), text)

    def _draw_series(self, p: QPainter, s: Series, x_at: Callable[[int], float], y_at: Callable[[float], float],
                     rect: QRectF) -> None:
        color = QColor(self.theme.palette.series[s.color_index % 6])
        runs: list[list[tuple[float, float]]] = [[]]
        for i, v in enumerate(s.values):
            if v is None:
                if runs[-1]:
                    runs.append([])
            else:
                runs[-1].append((x_at(i), y_at(v)))
        pen = QPen(color, 2.4 if not s.dashed else 2.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        if s.dashed:
            pen.setStyle(Qt.PenStyle.DashLine)
        zero = y_at(0)
        for run in runs:
            if not run:
                continue
            path = QPainterPath(QPointF(*run[0]))
            for x, y in run[1:]:
                path.lineTo(x, y)
            if s.fill and len(run) > 1:
                area = QPainterPath(path)
                area.lineTo(run[-1][0], zero)
                area.lineTo(run[0][0], zero)
                area.closeSubpath()
                grad = QLinearGradient(0, rect.top(), 0, rect.bottom())
                top = QColor(color)
                top.setAlpha(70)
                bottom = QColor(color)
                bottom.setAlpha(8)
                grad.setColorAt(0, top)
                grad.setColorAt(1, bottom)
                p.fillPath(area, grad)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            if len(run) == 1:
                p.setBrush(color)
                p.drawEllipse(QPointF(*run[0]), 2.5, 2.5)
            else:
                p.drawPath(path)

    def _legend_entries(self) -> tuple[tuple[str, int, bool], ...]:
        if self.legend is not None:
            return self.legend
        return tuple((s.name, s.color_index, s.dashed) for s in self.series)

    def _draw_legend(self, p: QPainter, fm: QFontMetrics) -> None:
        pal = self.theme.palette
        x = 16 + QFontMetrics(p.font()).horizontalAdvance(self.title) + 26
        y = 14 + fm.ascent()
        for text, idx, dashed in self._legend_entries():
            color = QColor(pal.text if idx < 0 else pal.series[idx % 6])
            width = 22 + fm.horizontalAdvance(text) + 18
            if x + width > self.width() - 12:
                break
            pen = QPen(color, 2.6)
            if dashed:
                pen.setStyle(Qt.PenStyle.DashLine)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            mid = y - fm.ascent() / 2 + 2
            p.drawLine(QPointF(x, mid), QPointF(x + 16, mid))
            p.setPen(QColor(pal.muted))
            p.drawText(QPointF(x + 22, y), text)
            x += width

    def _draw_hover(self, p: QPainter, fm: QFontMetrics, rect: QRectF, i: int, x_at: Callable[[int], float],
                    y_at: Callable[[float], float]) -> None:
        pal = self.theme.palette
        x = x_at(i)
        guide = QColor(pal.muted)
        guide.setAlpha(140)
        p.setPen(QPen(guide, 1, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        lines: list[tuple[str, QColor]] = [(self.labels[i] if i < len(self.labels) else "", QColor(pal.text))]
        for s in self.series:
            v = s.values[i] if i < len(s.values) else None
            if v is None:
                continue
            color = QColor(pal.series[s.color_index % 6])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(pal.surface))
            p.drawEllipse(QPointF(x, y_at(v)), 5, 5)
            p.setBrush(color)
            p.drawEllipse(QPointF(x, y_at(v)), 3.2, 3.2)
            lines.append((f"{s.name}  {display_money(v)}", color))
        pad = 8
        width = max(fm.horizontalAdvance(t) for t, _ in lines) + 2 * pad + 14
        height = fm.height() * len(lines) + 2 * pad
        bx = x + 12 if x + 12 + width < rect.right() else x - 12 - width
        box = QRectF(bx, rect.top() + 4, width, height)
        p.setPen(QPen(QColor(pal.border), 1))
        p.setBrush(QColor(pal.surface))
        p.drawRoundedRect(box, 8, 8)
        for n, (text, color) in enumerate(lines):
            ty = box.top() + pad + fm.ascent() + n * fm.height()
            if n:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color)
                p.drawEllipse(QPointF(box.left() + pad + 4, ty - fm.ascent() / 2 + 2), 4, 4)
                p.setPen(QColor(pal.text))
                p.drawText(QPointF(box.left() + pad + 14, ty), text)
            else:
                p.setPen(QColor(pal.muted))
                p.drawText(QPointF(box.left() + pad, ty), text)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        values = self._values()
        if not values:
            return
        lo, hi, _step = nice_bounds(min(values), max(values))
        rect = self._plot_rect(QFontMetrics(self.font()), lo, hi)
        n = max(len(s.values) for s in self.series)
        x = event.position().x()
        if not rect.left() - 6 <= x <= rect.right() + 6 or n == 0:
            self.hover = None
        else:
            share = (x - rect.left()) / max(rect.width(), 1)
            self.hover = max(0, min(n - 1, round(share * (n - 1))))
        self.update()

    def leaveEvent(self, event: object) -> None:
        self.hover = None
        self.update()
