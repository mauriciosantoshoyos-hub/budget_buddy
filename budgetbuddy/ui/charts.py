"""tk Canvas line charts."""

from __future__ import annotations

import tkinter as tk


class ChartCanvas(tk.Canvas):
    def __init__(self, master: tk.Misc, appearance, **kwargs) -> None:
        pal = appearance.palette()
        super().__init__(master, background=pal["surface"], highlightthickness=0, **kwargs)
        self.appearance = appearance
        self._series = {}

    def redraw(self, series: dict | None = None) -> None:
        if series is not None:
            self._series = series
        pal = self.appearance.palette()
        self.configure(background=pal["surface"])
        self.delete("all")
        w = int(self.winfo_width() or self.cget("width") or 400)
        h = int(self.winfo_height() or self.cget("height") or 160)
        if w < 20:
            w = 400
        if h < 20:
            h = 160
        self.create_rectangle(0, 0, w, h, fill=pal["surface"], outline=pal["border"])
        if not self._series:
            return
        values = [v for pts in self._series.values() for v in pts]
        if not values:
            return
        lo, hi = min(values), max(values)
        if lo == hi:
            hi = lo + 1
        pad = 24
        n = max(len(next(iter(self._series.values()))), 1)
        colors = [pal[f"series{i}"] for i in range(1, 7)]
        for idx, (name, pts) in enumerate(self._series.items()):
            if not pts:
                continue
            color = colors[idx % 6]
            coords = []
            for i, val in enumerate(pts):
                x = pad + (w - 2 * pad) * (i / max(n - 1, 1))
                y = h - pad - (h - 2 * pad) * ((val - lo) / (hi - lo))
                coords.extend([x, y])
            if len(coords) >= 4:
                self.create_line(*coords, fill=color, width=2)
            elif len(coords) == 2:
                self.create_oval(coords[0] - 2, coords[1] - 2, coords[0] + 2, coords[1] + 2, fill=color, outline=color)
            self.create_text(pad, 10 + idx * 14, anchor="w", text=name, fill=color, font=self.appearance.fonts["default"])
