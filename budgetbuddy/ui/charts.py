"""tk Canvas line charts (§7)."""

from __future__ import annotations

import tkinter as tk

from budgetbuddy.money import format_money


class ChartCanvas(tk.Canvas):
    """One chart with its own y-axis and a $0 line in the palette's ``border`` color.

    ``series`` maps a name to one value per day (``None`` = not charted that day,
    e.g. an account that joins late or has ended). Names in ``dashed`` draw
    dashed (What-if baselines); the rest solid.
    """

    def __init__(self, master: tk.Misc, appearance, *, title: str = "", **kwargs) -> None:
        pal = appearance.palette()
        super().__init__(master, background=pal["surface"], highlightthickness=0, **kwargs)
        self.appearance = appearance
        self.title = title
        self._series: dict[str, list[int | None]] = {}
        self._labels: list[str] = []
        self._dashed: set[str] = set()
        self._colors: dict[str, str] = {}
        self._legend: list[tuple[str, str, bool]] | None = None
        self.bind("<Configure>", lambda _e: self.redraw())

    def redraw(self, series: dict | None = None, *, labels: list[str] | None = None,
               dashed: set[str] | None = None, colors: dict[str, str] | None = None,
               legend: list[tuple[str, str, bool]] | None = None) -> None:
        """Redraw; ``legend`` (text, color, dashed) replaces the one-entry-per-series legend."""
        if series is not None:
            self._series = series
            self._labels = labels or []
            self._dashed = dashed or set()
            self._colors = colors or {}
            self._legend = legend
        pal = self.appearance.palette()
        self.configure(background=pal["surface"])
        self.delete("all")
        w = max(int(self.winfo_width() or 0), 300)
        h = max(int(self.winfo_height() or 0), 100)
        font = self.appearance.fonts["default"]
        line_h = int(self.tk.call("font", "metrics", font, "-linespace"))
        self.create_rectangle(0, 0, w - 1, h - 1, fill=pal["surface"], outline=pal["border"])
        values = [v for pts in self._series.values() for v in pts if v is not None]
        if not values:
            self.create_text(w // 2, h // 2, text=f"{self.title}: nothing to chart.", fill=pal["text"], font=font)
            return
        lo, hi = min(min(values), 0), max(max(values), 0)
        if lo == hi:
            hi = lo + 100

        def measure(text: str) -> int:
            return int(self.tk.call("font", "measure", font, text))

        left = 12 + max(measure(format_money(v)) for v in (lo, hi))
        top, bottom, right = 2 * line_h + 8, line_h + 8, 12
        n = max(len(pts) for pts in self._series.values())

        def x_at(i: int) -> float:
            return left + (w - left - right) * (i / max(n - 1, 1))

        def y_at(v: int) -> float:
            return h - bottom - (h - top - bottom) * ((v - lo) / (hi - lo))

        shown: list[float] = []
        for v in (0, lo, hi):  # $0 first; skip a label that would overlap one already drawn
            y = y_at(v)
            if any(abs(y - other) < line_h for other in shown):
                continue
            shown.append(y)
            self.create_text(left - 6, y, anchor="e", text=format_money(v).replace("-", "−"), fill=pal["text"], font=font)
        self.create_line(left, y_at(0), w - right, y_at(0), fill=pal["border"], width=1)
        if self._labels:
            self.create_text(left, h - 4, anchor="sw", text=self._labels[0], fill=pal["text"], font=font)
            self.create_text(w - right, h - 4, anchor="se", text=self._labels[-1], fill=pal["text"], font=font)
        legend_x = 8
        if self.title:
            tid = self.create_text(legend_x, 5, anchor="nw", text=self.title, fill=pal["text"], font=font)
            legend_x = self.bbox(tid)[2] + 16
        palette = [pal[f"series{i}"] for i in range(1, 7)]
        entries: list[tuple[str, str, bool]] = []
        for idx, (name, pts) in enumerate(self._series.items()):
            color = self._colors.get(name, palette[idx % 6])
            dash = (6, 4) if name in self._dashed else None
            run: list[float] = []
            for i, val in enumerate(pts):
                if val is None:
                    self._line(run, color, dash)
                    run = []
                else:
                    run.extend([x_at(i), y_at(val)])
            self._line(run, color, dash)
            entries.append((name, color, dash is not None))
        legend_y = 5
        for name, color, is_dashed in self._legend if self._legend is not None else entries:
            text = ("┄ " if is_dashed else "— ") + name
            if legend_x + measure(text) > w - right and legend_x > 8:
                legend_x, legend_y = 8, legend_y + line_h  # wrap the legend onto a second line
            tid = self.create_text(legend_x, legend_y, anchor="nw", text=text, fill=color, font=font)
            legend_x = self.bbox(tid)[2] + 14

    def _line(self, coords: list[float], color: str, dash) -> None:
        if len(coords) >= 4:
            self.create_line(*coords, fill=color, width=2, dash=dash)
        elif len(coords) == 2:
            x, y = coords
            self.create_oval(x - 2, y - 2, x + 2, y + 2, fill=color, outline=color)


def daily_series(points, names: dict[int, str]) -> tuple[dict[str, list[int | None]], list[int], list[str]]:
    """Per-checking-account daily series, the total-debt series and date labels (§7)."""
    checking: dict[str, list[int | None]] = {nm: [] for nm in names.values()}
    debt: list[int] = []
    labels: list[str] = []
    for p in points:
        labels.append(p.date.isoformat())
        for cid, nm in names.items():
            checking[nm].append(p.checking.get(cid))
        debt.append(p.debt_total)
    return checking, debt, labels
