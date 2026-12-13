"""Modal dialogs: first-run month, types, restore, JSON, errors, tooltips."""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from budgetbuddy.errors import BudgetError, ValidationError
from budgetbuddy.months import parse_month
from budgetbuddy.model import KINDS, Store


class Tooltip:
    def __init__(self, widget: tk.Misc, text: str, appearance) -> None:
        self.widget = widget
        self.text = text
        self.appearance = appearance
        self._tip: tk.Toplevel | None = None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<FocusIn>", self._show, add="+")
        widget.bind("<FocusOut>", self._hide, add="+")

    def _show(self, _event=None) -> None:
        if self._tip is not None:
            return
        colors = self.appearance.tooltip_colors()
        self._tip = tk.Toplevel(self.widget)
        self._tip.wm_overrideredirect(True)
        x = self.widget.winfo_rootx() + 12
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self._tip.wm_geometry(f"+{x}+{y}")
        lbl = tk.Label(self._tip, text=self.text, justify="left", **colors, relief="solid", borderwidth=1, padx=6, pady=3)
        lbl.pack()

    def _hide(self, _event=None) -> None:
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None


def bind_dialog_keys(win: tk.Toplevel, on_save: Callable[[], None], on_cancel: Callable[[], None]) -> None:
    win.bind("<Escape>", lambda e: (on_cancel(), "break")[1])
    win.bind("<Control-Return>", lambda e: (on_save(), "break")[1])


def first_run_month(parent: tk.Tk, appearance) -> str | None:
    result: dict[str, str | None] = {"month": None}
    win = tk.Toplevel(parent)
    win.title("Start month")
    appearance.style_widget(win)
    win.transient(parent)
    win.grab_set()
    frm = ttk.Frame(win, padding=16)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text="Which month should BudgetBuddy start on?").pack(anchor="w")
    ttk.Label(frm, text="YYYY-MM", style="Muted.TLabel").pack(anchor="w", pady=(0, 6))
    var = tk.StringVar()
    entry = ttk.Entry(frm, textvariable=var)
    entry.pack(fill="x")
    entry.focus_set()
    err = ttk.Label(frm, text="", style="Muted.TLabel")
    err.pack(anchor="w", pady=6)

    def save() -> None:
        try:
            result["month"] = parse_month(var.get().strip())
            win.destroy()
        except ValidationError as exc:
            err.configure(text=str(exc))

    def cancel() -> None:
        result["month"] = None
        win.destroy()

    btns = ttk.Frame(frm)
    btns.pack(fill="x", pady=(8, 0))
    ttk.Button(btns, text="Cancel", command=cancel).pack(side="right")
    ttk.Button(btns, text="Save", command=save).pack(side="right", padx=8)
    bind_dialog_keys(win, save, cancel)
    parent.wait_window(win)
    return result["month"]


def types_dialog(parent: tk.Misc, store: Store, appearance, on_saved: Callable[[], None] | None = None) -> None:
    win = tk.Toplevel(parent)
    win.title("Types")
    appearance.style_widget(win)
    win.transient(parent)
    win.grab_set()
    body = ttk.Frame(win, padding=12)
    body.pack(fill="both", expand=True)
    tree = ttk.Treeview(body, columns=("name", "kind", "frequency"), show="headings", selectmode="browse", height=10)
    tree.heading("name", text="Name")
    tree.heading("kind", text="Kind")
    tree.heading("frequency", text="Frequency")
    tree.pack(fill="both", expand=True)

    def refresh() -> None:
        tree.delete(*tree.get_children())
        for t in store.types():
            tree.insert("", "end", iid=str(t.id), values=(t.name, t.kind, t.frequency or "—"))

    form = ttk.Frame(body)
    form.pack(fill="x", pady=8)
    name_var = tk.StringVar()
    kind_var = tk.StringVar(value="expense")
    freq_var = tk.StringVar(value="monthly")
    ttk.Label(form, text="Name").grid(row=0, column=0, sticky="w")
    ttk.Entry(form, textvariable=name_var).grid(row=0, column=1, sticky="ew", padx=6)
    ttk.Label(form, text="Kind").grid(row=1, column=0, sticky="w")
    ttk.Combobox(form, textvariable=kind_var, values=list(KINDS), state="readonly").grid(row=1, column=1, sticky="ew", padx=6)
    ttk.Label(form, text="Frequency").grid(row=2, column=0, sticky="w")
    ttk.Combobox(form, textvariable=freq_var, values=("monthly", "yearly", ""), state="readonly").grid(row=2, column=1, sticky="ew", padx=6)
    form.columnconfigure(1, weight=1)
    err = ttk.Label(body, text="")
    err.pack(anchor="w")

    def selected_id() -> int | None:
        sel = tree.selection()
        return int(sel[0]) if sel else None

    def add() -> None:
        try:
            freq = freq_var.get().strip() or None
            if kind_var.get() not in ("expense", "income"):
                freq = None
            store.add_type(name_var.get(), kind_var.get(), freq)
            refresh()
            err.configure(text="")
            if on_saved:
                on_saved()
        except (ValidationError, BudgetError) as exc:
            err.configure(text=str(exc))

    def rename() -> None:
        tid = selected_id()
        if tid is None:
            return
        try:
            store.update_type(tid, name=name_var.get())
            refresh()
            err.configure(text="")
            if on_saved:
                on_saved()
        except (ValidationError, BudgetError) as exc:
            err.configure(text=str(exc))

    def remove() -> None:
        tid = selected_id()
        if tid is None:
            return
        try:
            store.delete_type(tid)
            refresh()
            err.configure(text="")
            if on_saved:
                on_saved()
        except (ValidationError, BudgetError) as exc:
            err.configure(text=str(exc))

    btns = ttk.Frame(body)
    btns.pack(fill="x")
    ttk.Button(btns, text="Add", command=add).pack(side="left")
    ttk.Button(btns, text="Rename", command=rename).pack(side="left", padx=6)
    ttk.Button(btns, text="Remove", command=remove).pack(side="left")
    ttk.Button(btns, text="Close", command=win.destroy).pack(side="right")
    bind_dialog_keys(win, lambda: None, win.destroy)
    refresh()
    parent.wait_window(win)


def restore_backup_dialog(parent: tk.Misc, backups: list[dict[str, Any]], appearance) -> int | None:
    result: dict[str, int | None] = {"n": None}
    win = tk.Toplevel(parent)
    win.title("Restore backup")
    appearance.style_widget(win)
    win.transient(parent)
    win.grab_set()
    frm = ttk.Frame(win, padding=12)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text="Restoring replaces the database. This cannot be undone.").pack(anchor="w")
    choice = tk.IntVar(value=0)
    for item in backups:
        n = item["n"]
        when = datetime.fromtimestamp(item["mtime"], tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        label = f"Backup {n} — {when} — {item['entity_count']} entities"
        if not item["usable"]:
            label += f" ({item['reason']})"
        rb = ttk.Radiobutton(frm, text=label, variable=choice, value=n)
        rb.pack(anchor="w", pady=2)
        if not item["usable"]:
            rb.state(["disabled"])
    if backups and any(b["usable"] for b in backups):
        choice.set(next(b["n"] for b in backups if b["usable"]))

    def save() -> None:
        n = choice.get()
        if n <= 0:
            return
        if not messagebox.askokcancel(
            "Restore backup",
            "Restoring replaces the database. This cannot be undone. A backup of the current database is made first when it passes a integrity check.",
            parent=win,
        ):
            return
        result["n"] = n
        win.destroy()

    def cancel() -> None:
        win.destroy()

    btns = ttk.Frame(frm)
    btns.pack(fill="x", pady=8)
    ttk.Button(btns, text="Cancel", command=cancel).pack(side="right")
    ttk.Button(btns, text="Restore", command=save).pack(side="right", padx=8)
    bind_dialog_keys(win, save, cancel)
    parent.wait_window(win)
    return result["n"]


def pick_export_path(parent: tk.Misc) -> Path | None:
    messagebox.showinfo(
        "Export",
        "The export file includes notes.",
        parent=parent,
    )
    path = filedialog.asksaveasfilename(
        parent=parent,
        title="Export JSON",
        defaultextension=".json",
        filetypes=[("JSON", "*.json"), ("All files", "*.*")],
    )
    return Path(path) if path else None


def pick_import_path(parent: tk.Misc) -> Path | None:
    path = filedialog.askopenfilename(
        parent=parent,
        title="Import JSON",
        filetypes=[("JSON", "*.json"), ("All files", "*.*")],
    )
    return Path(path) if path else None


def confirm_import(parent: tk.Misc, *, rotated: bool) -> bool:
    extra = (
        "A backup of the current database is made first."
        if rotated
        else "The current database failed a integrity check, so it will not be backed up."
    )
    return messagebox.askokcancel(
        "Import JSON",
        f"Import replaces everything. This cannot be undone. {extra}",
        parent=parent,
    )


SHORTCUTS = [
    ("Ctrl+1 / 2 / 3", "Month / Projections / Settings tabs"),
    ("Ctrl+Z", "Undo"),
    ("Ctrl+Minus / Plus / 0", "Smaller / larger / reset text"),
    ("Ctrl+T", "Toggle Light / Dark"),
    ("Ctrl+N", "Add entity (Month tab)"),
    ("Alt+Left / Alt+Right", "Previous / next month"),
    ("Enter", "Edit selected entity"),
    ("F2", "Inline-edit Amount / Balance"),
    ("Space", "Toggle Paid / Due"),
    ("n", "Notes"),
    ("Delete", "Delete selected entity"),
    ("Ctrl+Shift+A", "Collapse / expand audit panel"),
    ("Ctrl+Enter", "Save / Apply in a dialog"),
    ("Escape", "Cancel a dialog"),
]


def shortcuts_text() -> str:
    return "\n".join(f"{k} — {v}" for k, v in SHORTCUTS)
