"""Appearance adapter over vendored tkui.ThemeManager."""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont

from budgetbuddy.prefs import MAX_TEXT_SIZE, MIN_TEXT_SIZE


class Appearance:
    """Keeps existing call sites working against a tkui ThemeManager."""

    def __init__(self, manager) -> None:
        self.manager = manager
        default = tkfont.nametofont("TkDefaultFont")
        names = set(tkfont.names())
        self.fonts = {
            "default": default,
            "heading": tkfont.nametofont("TkHeadingFont") if "TkHeadingFont" in names else default,
            "table": default,
            "monospace": tkfont.nametofont("TkFixedFont"),
            "text": tkfont.nametofont("TkTextFont") if "TkTextFont" in names else default,
            "menu": tkfont.nametofont("TkMenuFont") if "TkMenuFont" in names else default,
        }

    @property
    def theme(self) -> str:
        return self.manager.theme_id

    @property
    def text_size(self) -> int:
        return self.manager.size

    def palette(self) -> dict[str, str]:
        c = self.manager.colors
        return {
            "bg": c["bg"],
            "surface": c["surface"],
            "text": c["fg"],
            "muted": c["muted"],
            "border": c["border"],
            "accent": c["accent"],
            "selection": c["select"],
            "focus": c["accent"],
            "due": c["chip"],
            "warn": c["danger"],
            "series1": c["accent"],
            "series2": c["success"],
            "series3": c["warning"],
            "series4": c["danger"],
            "series5": c["link"],
            "series6": c["chip"],
        }

    def style_widget(self, widget: tk.Misc, pal=None) -> None:
        self.manager.repaint(widget)

    def tooltip_colors(self) -> dict:
        pal = self.palette()
        return {"bg": pal["surface"], "fg": pal["text"], "font": self.fonts["default"]}

    def can_decrease(self) -> bool:
        return self.manager.size > MIN_TEXT_SIZE

    def can_increase(self) -> bool:
        return self.manager.size < MAX_TEXT_SIZE

    def set_theme(self, theme: str) -> None:
        try:
            self.manager.apply(theme)
        except KeyError:
            self.manager.apply("house-light")

    def bump(self, delta: int) -> None:
        self.manager.set_size(delta)

    def reset_text_size(self) -> None:
        self.manager.reset_size()

    def toggle_theme(self) -> None:
        if self.manager.theme.dark:
            self.manager.apply("house-light")
        else:
            self.manager.apply("house-dark")
