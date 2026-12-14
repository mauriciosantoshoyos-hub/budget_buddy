"""Month-tab cell editor and cell tooltips (§5.2, §5.2a, §4.0c)."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from tkui.theme import paint_new


class CellEditor:
    """An Entry/Combobox placed over one Treeview cell.

    ``Enter`` (or picking from a list) calls ``on_commit(text)``, which returns
    an error message to keep the editor open, or None to close it. ``Escape``
    and focus leaving the editor cancel without saving.
    """

    def __init__(
        self,
        tree: ttk.Treeview,
        iid: str,
        column: str,
        *,
        text: str,
        hint: str = "",
        choices: list[str] | None = None,
        editable_combo: bool = False,
        palette: dict[str, str],
        on_commit: Callable[[str], str | None],
        on_close: Callable[[], None],
    ) -> None:
        self.tree, self.on_commit, self.on_close = tree, on_commit, on_close
        self.hint = hint
        self.palette = palette
        self.busy = False  # a commit (and maybe the past-months question) is running
        self.closed = False
        x, y, w, h = tree.bbox(iid, column)
        if choices is not None:
            self.widget = ttk.Combobox(tree, values=choices, state="normal" if editable_combo else "readonly")
            self.widget.set(text)
            self.widget.bind("<<ComboboxSelected>>", lambda e: self.commit())
        else:
            self.widget = ttk.Entry(tree)
            self.widget.insert(0, text)
            self.widget.select_range(0, "end")
        self.widget.place(x=x, y=y, width=max(w, 120), height=h)
        self.error = ttk.Label(tree, foreground=palette["warn"], background=palette["surface"])
        self.hint_label = None
        if hint:
            self.hint_label = ttk.Label(tree, text=hint, foreground=palette["muted"], background=palette["surface"])
            self.hint_label.place(x=x + max(w, 120) + 4, y=y, height=h)
        self.widget.bind("<Return>", self.commit)
        self.widget.bind("<KP_Enter>", self.commit)
        self.widget.bind("<Escape>", self.cancel)
        self.widget.bind("<FocusOut>", self._focus_out)
        self.widget.focus_set()

    def text(self) -> str:
        return self.widget.get()

    def commit(self, _event=None):
        if self.closed or self.busy:
            return "break"
        self.busy = True
        try:
            message = self.on_commit(self.text())
        finally:
            self.busy = False
        if self.closed:
            return "break"
        if message:
            info = self.widget.place_info()
            y, h = int(info.get("y", 0)), int(info.get("height", 0))
            x = int(info.get("x", 0))
            self.error.configure(text=message)
            self.error.place(x=x, y=y + h, height=h)
            self.error.lift()
            self.widget.focus_set()
        else:
            self.close()
        return "break"

    def cancel(self, _event=None):
        self.close()
        return "break"

    def _focus_out(self, _event=None) -> None:
        if self.busy or self.closed:
            return
        self.tree.after_idle(self._check_focus)

    def _check_focus(self) -> None:
        if self.busy or self.closed:
            return
        focus = self.tree.focus_get()
        # A Combobox's dropdown list lives under the combobox's own path.
        if focus is not None and str(focus).startswith(str(self.widget)):
            return
        self.close()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        for w in (self.widget, self.error, self.hint_label):
            if w is not None:
                try:
                    w.destroy()
                except tk.TclError:
                    pass
        self.on_close()


class CellTip:
    """One small tooltip for a Treeview, shown for a cell on hover or on demand."""

    def __init__(self, tree: ttk.Treeview, manager) -> None:
        self.tree, self.manager = tree, manager
        self.window: tk.Toplevel | None = None
        self._job = None
        self._key = None
        tree.bind("<Destroy>", self._destroyed, add="+")

    def _destroyed(self, event) -> None:
        if event.widget is self.tree:
            self.hide()

    def schedule(self, key, text: str, x: int, y: int) -> None:
        """Show ``text`` near tree coordinates (x, y) after the usual delay."""
        if key == self._key and (self.window is not None or self._job is not None):
            return
        self.hide()
        if not text or not getattr(self.manager, "enabled", True) or getattr(self.manager, "closed", False):
            return
        self._key = key
        delay = getattr(self.manager, "delay", 500)
        self._job = self.tree.after(delay, lambda: self.show(text, x, y))

    def show(self, text: str, x: int, y: int) -> None:
        self._job = None
        if not self.tree.winfo_exists() or not self.tree.winfo_ismapped():
            return
        self.hide_window()
        win = self.window = tk.Toplevel(self.tree)
        win.withdraw()
        win.overrideredirect(True)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass
        panel = ttk.Frame(win, style="Card.TFrame", padding=1)
        panel.pack(fill="both", expand=True)
        self.label = ttk.Label(panel, text=text, style="Card.TLabel", padding=(12, 8), wraplength=360, justify="left")
        self.label.pack()
        paint_new(win)
        win.update_idletasks()
        width, height = win.winfo_reqwidth(), win.winfo_reqheight()
        sx = max(0, min(self.tree.winfo_rootx() + x + 12, win.winfo_screenwidth() - width - 8))
        sy = self.tree.winfo_rooty() + y + 6
        if sy + height > win.winfo_screenheight() - 8:
            sy = max(0, self.tree.winfo_rooty() + y - height - 24)
        win.geometry(f"+{sx}+{sy}")
        win.deiconify()

    def text(self) -> str | None:
        """Text currently shown (for tests)."""
        if self.window is None:
            return None
        return str(self.label.cget("text"))

    def hide_window(self) -> None:
        if self.window is not None:
            try:
                self.window.destroy()
            except tk.TclError:
                pass
            self.window = None

    def hide(self, _event=None) -> None:
        if self._job is not None:
            try:
                self.tree.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        self._key = None
        self.hide_window()
