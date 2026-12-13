"""Canvas charts. Drawn in the Projections milestone."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk


class ChartCanvas(tk.Canvas):
    def __init__(self, master: tk.Misc, appearance, **kwargs) -> None:
        pal = appearance.palette()
        super().__init__(master, background=pal["surface"], highlightthickness=0, **kwargs)
        self.appearance = appearance

    def redraw(self, _series=None) -> None:
        self.delete("all")
        pal = self.appearance.palette()
        self.configure(background=pal["surface"])
