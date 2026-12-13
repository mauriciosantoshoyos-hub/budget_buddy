"""Named fonts, Light/Dark palette, ttk clam styles."""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from typing import Any

from budgetbuddy.applog import append_log
from budgetbuddy.prefs import DEFAULT_TEXT_SIZE, MAX_TEXT_SIZE, MIN_TEXT_SIZE

PALETTES = {
    "light": {
        "bg": "#F6F3EC",
        "surface": "#FFFFFF",
        "text": "#1A1A1A",
        "muted": "#5C5C5C",
        "border": "#C4C0B6",
        "accent": "#1D4E89",
        "selection": "#C5D8F0",
        "focus": "#1D4E89",
        "due": "#F3D4D4",
        "warn": "#9B1C1C",
        "series1": "#1D4E89",
        "series2": "#B85C00",
        "series3": "#1A7A4C",
        "series4": "#7A2E8A",
        "series5": "#8B1E3F",
        "series6": "#2C6E7A",
    },
    "dark": {
        "bg": "#1B1B1B",
        "surface": "#2A2A2A",
        "text": "#F2F2F2",
        "muted": "#B8B8B8",
        "border": "#5A5A5A",
        "accent": "#7EB6FF",
        "selection": "#3A4A62",
        "focus": "#7EB6FF",
        "due": "#5A3030",
        "warn": "#FF8A8A",
        "series1": "#7EB6FF",
        "series2": "#FFB066",
        "series3": "#6FDBA0",
        "series4": "#D9A0E8",
        "series5": "#FF8AA8",
        "series6": "#7ED4E0",
    },
}

BASELINE = {
    "default": 11,
    "heading": 13,
    "table": 11,
    "monospace": 11,
}


def _hex_to_rgb(color: str) -> tuple[int, int, int]:
    c = color.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def relative_luminance(color: str) -> float:
    def chan(v: int) -> float:
        s = v / 255.0
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = _hex_to_rgb(color)
    return 0.2126 * chan(r) + 0.7152 * chan(g) + 0.0722 * chan(b)


def contrast_ratio(fg: str, bg: str) -> float:
    l1 = relative_luminance(fg)
    l2 = relative_luminance(bg)
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


class Appearance:
    def __init__(self, root: tk.Tk, text_size: int = DEFAULT_TEXT_SIZE, theme: str = "light") -> None:
        self.root = root
        self.theme = theme if theme in PALETTES else "light"
        self.text_size = max(MIN_TEXT_SIZE, min(MAX_TEXT_SIZE, text_size))
        self._baselines = dict(BASELINE)
        self.fonts: dict[str, tkfont.Font] = {}
        self._init_fonts()
        self.style = ttk.Style(root)
        self._theme_engine = "clam" if "clam" in self.style.theme_names() else "default"
        if self._theme_engine == "default":
            append_log("ttk clam theme missing; using default")
        self.style.theme_use(self._theme_engine)
        self.apply()

    def palette(self) -> dict[str, str]:
        return PALETTES[self.theme]

    def offset(self) -> int:
        return self.text_size - DEFAULT_TEXT_SIZE

    def _init_fonts(self) -> None:
        self.fonts["default"] = tkfont.nametofont("TkDefaultFont")
        self.fonts["heading"] = tkfont.Font(root=self.root, name="BudgetHeading", family=self.fonts["default"].cget("family"))
        self.fonts["table"] = tkfont.Font(root=self.root, name="BudgetTable", family=self.fonts["default"].cget("family"))
        self.fonts["monospace"] = tkfont.nametofont("TkFixedFont")
        try:
            self.fonts["menu"] = tkfont.nametofont("TkMenuFont")
        except tk.TclError:
            self.fonts["menu"] = self.fonts["default"]
        try:
            self.fonts["text"] = tkfont.nametofont("TkTextFont")
        except tk.TclError:
            self.fonts["text"] = self.fonts["default"]

    def _apply_font_sizes(self) -> None:
        off = self.offset()
        for name, base in self._baselines.items():
            size = max(MIN_TEXT_SIZE, min(MAX_TEXT_SIZE, base + off))
            self.fonts[name].configure(size=size)
        extra = max(MIN_TEXT_SIZE, min(MAX_TEXT_SIZE, DEFAULT_TEXT_SIZE + off))
        self.fonts["menu"].configure(size=extra)
        self.fonts["text"].configure(size=extra)
        self.fonts["default"].configure(size=extra)

    def can_decrease(self) -> bool:
        return self.text_size > MIN_TEXT_SIZE

    def can_increase(self) -> bool:
        return self.text_size < MAX_TEXT_SIZE

    def set_text_size(self, size: int) -> None:
        self.text_size = max(MIN_TEXT_SIZE, min(MAX_TEXT_SIZE, size))
        self.apply()

    def bump(self, delta: int) -> None:
        self.set_text_size(self.text_size + delta)

    def reset_text_size(self) -> None:
        self.set_text_size(DEFAULT_TEXT_SIZE)

    def set_theme(self, theme: str) -> None:
        if theme not in PALETTES:
            theme = "light"
        self.theme = theme
        self.apply()

    def toggle_theme(self) -> None:
        self.set_theme("dark" if self.theme == "light" else "light")

    def apply(self) -> None:
        self._apply_font_sizes()
        pal = self.palette()
        self.root.configure(bg=pal["bg"])
        s = self.style
        s.configure(".", background=pal["bg"], foreground=pal["text"], font=self.fonts["default"], bordercolor=pal["border"], darkcolor=pal["bg"], lightcolor=pal["bg"], troughcolor=pal["surface"], focuscolor=pal["focus"])
        s.configure("TFrame", background=pal["bg"])
        s.configure("Surface.TFrame", background=pal["surface"])
        s.configure("TLabel", background=pal["bg"], foreground=pal["text"])
        s.configure("Muted.TLabel", background=pal["bg"], foreground=pal["muted"])
        s.configure("TButton", background=pal["surface"], foreground=pal["text"], font=self.fonts["default"])
        s.map("TButton", background=[("disabled", pal["bg"]), ("active", pal["selection"])], foreground=[("disabled", pal["muted"])])
        s.configure("TRadiobutton", background=pal["bg"], foreground=pal["text"])
        s.configure("TCheckbutton", background=pal["bg"], foreground=pal["text"])
        s.configure("TNotebook", background=pal["bg"], bordercolor=pal["border"])
        s.configure("TNotebook.Tab", background=pal["surface"], foreground=pal["text"], font=self.fonts["default"], padding=(10, 4))
        s.map("TNotebook.Tab", background=[("selected", pal["bg"]), ("active", pal["selection"])], foreground=[("selected", pal["text"])])
        s.configure("TEntry", fieldbackground=pal["surface"], foreground=pal["text"], insertcolor=pal["text"])
        s.configure("TCombobox", fieldbackground=pal["surface"], foreground=pal["text"], background=pal["surface"])
        s.configure("TSpinbox", fieldbackground=pal["surface"], foreground=pal["text"])
        row_h = self.fonts["table"].metrics("linespace") + 8
        s.configure("Treeview", background=pal["surface"], foreground=pal["text"], fieldbackground=pal["surface"], font=self.fonts["table"], rowheight=row_h, bordercolor=pal["border"])
        s.configure("Treeview.Heading", background=pal["bg"], foreground=pal["text"], font=self.fonts["heading"])
        s.map("Treeview", background=[("selected", pal["selection"])], foreground=[("selected", pal["text"])])
        s.configure("TLabelframe", background=pal["bg"], foreground=pal["text"])
        s.configure("TLabelframe.Label", background=pal["bg"], foreground=pal["text"])
        s.configure("TScrollbar", background=pal["surface"], troughcolor=pal["bg"])
        s.configure("TPanedwindow", background=pal["bg"])
        s.configure("Horizontal.TSeparator", background=pal["border"])
        self._style_open_children(self.root, pal)

    def _style_open_children(self, widget: tk.Misc, pal: dict[str, str]) -> None:
        for child in widget.winfo_children():
            self.style_widget(child, pal)
            self._style_open_children(child, pal)

    def style_widget(self, widget: tk.Misc, pal: dict[str, str] | None = None) -> None:
        pal = pal or self.palette()
        cls = widget.winfo_class()
        try:
            if cls in ("Text", "Listbox"):
                widget.configure(bg=pal["surface"], fg=pal["text"], insertbackground=pal["text"], selectbackground=pal["selection"], selectforeground=pal["text"], font=self.fonts["text"])
            elif cls == "Canvas":
                widget.configure(bg=pal["surface"], highlightbackground=pal["border"])
            elif cls == "Menu":
                widget.configure(bg=pal["surface"], fg=pal["text"], activebackground=pal["selection"], activeforeground=pal["text"], font=self.fonts["menu"])
            elif cls in ("Toplevel",):
                widget.configure(bg=pal["bg"])
        except tk.TclError:
            pass

    def tooltip_colors(self) -> dict[str, Any]:
        pal = self.palette()
        return {"bg": pal["surface"], "fg": pal["text"], "font": self.fonts["default"]}
