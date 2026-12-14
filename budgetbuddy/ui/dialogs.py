"""Modal dialogs: first-run month, types, restore, JSON, errors, tooltips."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Literal

from budgetbuddy.errors import BudgetError, ValidationError
from budgetbuddy.model import KINDS, Store
from budgetbuddy.months import parse_month
from tkui import TooltipManager, scrollable


def bind_dialog_keys(win: tk.Toplevel, on_save: Callable[[], None], on_cancel: Callable[[], None]) -> None:
    """§5.1b dialog keys: Escape cancels, Ctrl+Enter saves, Enter moves on.

    ``Enter`` activates a focused button and, in an Entry / Combobox /
    Spinbox, moves to the next field. In a Text widget it inserts a newline.
    """
    win.bind("<Escape>", lambda e: (on_cancel(), "break")[1])
    win.bind("<Control-Return>", lambda e: (on_save(), "break")[1])
    win.bind("<Control-KP_Enter>", lambda e: (on_save(), "break")[1])

    def on_enter(event):
        w = event.widget
        cls = w.winfo_class() if hasattr(w, "winfo_class") else ""
        if cls == "Text":
            return None
        if cls in ("TButton", "Button", "TCheckbutton", "TRadiobutton"):
            try:
                w.invoke()
            except tk.TclError:
                pass
            return "break"
        if cls in ("TEntry", "Entry", "TCombobox", "TSpinbox", "Spinbox"):
            nxt = w.tk_focusNext()
            if nxt is not None:
                nxt.focus_set()
            return "break"
        return None

    win.bind("<Return>", on_enter)
    win.bind("<KP_Enter>", on_enter)


def wheel_scroll(widget: tk.Misc, target) -> None:
    """Scroll ``target`` (has yview_scroll) with the wheel while over ``widget``."""

    def on_wheel(event):
        if event.num == 4 or getattr(event, "delta", 0) > 0:
            target.yview_scroll(-3, "units")
        elif event.num == 5 or getattr(event, "delta", 0) < 0:
            target.yview_scroll(3, "units")
        return "break"

    def grab(_e=None):
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            widget.bind_all(seq, on_wheel)

    def release(_e=None):
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            try:
                widget.unbind_all(seq)
            except tk.TclError:
                pass

    widget.bind("<Enter>", grab, add="+")
    widget.bind("<Leave>", release, add="+")
    widget.bind("<Destroy>", release, add="+")


def dialog_shell(win: tk.Toplevel, appearance=None, *, padding: int = 14) -> tuple[ttk.Frame, ttk.Frame]:
    """Scrolling content area + fixed button row (§5.1a "Dialogs fit on screen").

    Returns ``(body, buttons)``. The body sits in a canvas with persistent
    vertical and horizontal scrollbars; the button row stays visible below.
    """
    win.columnconfigure(0, weight=1)
    win.rowconfigure(0, weight=1)
    area = ttk.Frame(win)
    area.grid(row=0, column=0, sticky="nsew")
    area.columnconfigure(0, weight=1)
    area.rowconfigure(0, weight=1)
    canvas = tk.Canvas(area, highlightthickness=0, borderwidth=0)
    ysb = tk.Scrollbar(area, orient=tk.VERTICAL, command=canvas.yview, width=16)
    xsb = tk.Scrollbar(area, orient=tk.HORIZONTAL, command=canvas.xview, width=16)
    canvas.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
    canvas.grid(row=0, column=0, sticky="nsew")
    ysb.grid(row=0, column=1, sticky="ns")
    xsb.grid(row=1, column=0, sticky="ew")
    ttk.Frame(area, width=16, height=16).grid(row=1, column=1)
    body = ttk.Frame(canvas, padding=padding)
    item = canvas.create_window((0, 0), window=body, anchor="nw")

    def sync(_e=None) -> None:
        if not canvas.winfo_exists():
            return
        width = max(canvas.winfo_width(), body.winfo_reqwidth())
        canvas.itemconfigure(item, width=width)
        canvas.configure(scrollregion=(0, 0, width, body.winfo_reqheight()))

    body.bind("<Configure>", sync, add="+")
    canvas.bind("<Configure>", sync, add="+")
    wheel_scroll(canvas, canvas)

    if appearance is not None:
        def paint(_colors=None) -> None:
            canvas.configure(bg=appearance.palette()["bg"])

        canvas._tkui_repaint = paint  # type: ignore[attr-defined]
        paint()

    def keep_visible(event) -> None:
        # Keyboard focus moving to a field off-screen scrolls it into view.
        w = event.widget
        try:
            if not str(w).startswith(str(body)):
                return
            top = w.winfo_rooty() - body.winfo_rooty()
            bottom = top + w.winfo_height()
            total = max(body.winfo_reqheight(), 1)
            view0, view1 = canvas.yview()
            if top < view0 * total:
                canvas.yview_moveto(top / total)
            elif bottom > view1 * total:
                canvas.yview_moveto(max(0.0, (bottom - (view1 - view0) * total) / total))
        except (tk.TclError, AttributeError):
            pass

    win.bind("<FocusIn>", keep_visible, add="+")
    ttk.Separator(win).grid(row=1, column=0, sticky="ew")
    buttons = ttk.Frame(win, padding=(padding, 10))
    buttons.grid(row=2, column=0, sticky="ew")
    return body, buttons


def fit_dialog(win: tk.Toplevel, body: ttk.Frame, *, min_width: int = 360) -> None:
    """Size a :func:`dialog_shell` dialog to its content, capped to the screen."""
    win.update_idletasks()
    sw = max(int(win.winfo_screenwidth() or 800), 320)
    sh = max(int(win.winfo_screenheight() or 600), 240)
    extra_h = win.winfo_reqheight() - body.master.winfo_reqheight()  # buttons etc.
    w = max(min_width, body.winfo_reqwidth() + 24)
    h = body.winfo_reqheight() + max(extra_h, 60) + 24
    w = min(w, sw - 40)
    h = min(h, sh - 80)
    win.maxsize(sw - 20, sh - 40)
    win.minsize(min(320, w), min(200, h))
    win.geometry(f"{w}x{h}")


def bound_toplevel(win: tk.Toplevel, width: int | None = None, height: int | None = None) -> None:
    win.update_idletasks()
    sw = max(int(win.winfo_screenwidth() or 800), 320)
    sh = max(int(win.winfo_screenheight() or 600), 240)
    req_w = max(int(win.winfo_reqwidth() or 1), 1)
    req_h = max(int(win.winfo_reqheight() or 1), 1)
    w = width if width is not None else req_w
    h = height if height is not None else req_h
    w = max(280, min(w, sw - 40))
    h = max(160, min(h, sh - 80))
    win.maxsize(sw - 40, sh - 80)
    win.geometry(f"{w}x{h}")


def table_with_scroll(parent: tk.Misc, **kwargs) -> tuple[ttk.Frame, ttk.Treeview]:
    holder = ttk.Frame(parent)
    tree = ttk.Treeview(holder, **kwargs)
    ysb = tk.Scrollbar(holder, orient=tk.VERTICAL, command=tree.yview, width=16)
    xsb = tk.Scrollbar(holder, orient=tk.HORIZONTAL, command=tree.xview, width=16)
    tree.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
    holder.columnconfigure(0, weight=1)
    holder.rowconfigure(0, weight=1)
    tree.grid(row=0, column=0, sticky="nsew")
    ysb.grid(row=0, column=1, sticky="ns")
    xsb.grid(row=1, column=0, sticky="ew")
    ttk.Frame(holder, width=16, height=16).grid(row=1, column=1)
    return holder, tree


def text_with_scroll(
    parent: tk.Misc,
    *,
    height: int = 6,
    width: int = 48,
    wrap: Literal["none", "char", "word"] = "none",
    **kwargs,
) -> tuple[ttk.Frame, tk.Text]:
    holder = ttk.Frame(parent)
    widget = tk.Text(holder, height=height, width=width, wrap=wrap, undo=True, **kwargs)
    ysb = tk.Scrollbar(holder, orient=tk.VERTICAL, command=widget.yview, width=16)
    xsb = tk.Scrollbar(holder, orient=tk.HORIZONTAL, command=widget.xview, width=16)
    widget.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
    holder.columnconfigure(0, weight=1)
    holder.rowconfigure(0, weight=1)
    widget.grid(row=0, column=0, sticky="nsew")
    ysb.grid(row=0, column=1, sticky="ns")
    xsb.grid(row=1, column=0, sticky="ew")
    ttk.Frame(holder, width=16, height=16).grid(row=1, column=1)
    return holder, widget


def attach_dialog_tips(win: tk.Misc, pairs: list[tuple[tk.Misc, str]]) -> TooltipManager:
    tips = TooltipManager(win)
    for widget, text in pairs:
        tips.attach(widget, text)
    return tips


def begin_modal(win: tk.Toplevel, parent: tk.Misc | None = None) -> None:
    if parent is not None:
        try:
            win.transient(parent)  # type: ignore[arg-type]
        except tk.TclError:
            pass
    win.update_idletasks()
    try:
        if str(win.state()) == "withdrawn":
            win.deiconify()
    except tk.TclError:
        pass
    try:
        if not win.winfo_viewable():
            win.wait_visibility()
    except tk.TclError:
        try:
            win.update()
        except tk.TclError:
            pass

    def _grab() -> None:
        try:
            if win.winfo_exists() and win.winfo_viewable():
                win.grab_set()
        except tk.TclError:
            pass

    try:
        if win.winfo_viewable():
            win.grab_set()
        else:
            win.after_idle(_grab)
    except tk.TclError:
        win.after_idle(_grab)
    try:
        win.lift()
        win.focus_force()
    except tk.TclError:
        pass


def wait_modal(parent: tk.Misc, win: tk.Toplevel) -> None:
    invoker = parent.focus_get()
    begin_modal(win, parent)
    parent.wait_window(win)
    try:
        if invoker is not None and invoker.winfo_exists():
            invoker.focus_set()
    except tk.TclError:
        pass


def first_run_month(parent: tk.Tk, appearance, initial: str | None = None) -> str | None:
    result: dict[str, str | None] = {"month": None}
    win = tk.Toplevel(parent)
    win.title("Start month")
    appearance.style_widget(win)
    win.transient(parent)
    frm = ttk.Frame(win, padding=16)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text="Which month should BudgetBuddy start on?").pack(anchor="w")
    ttk.Label(frm, text="YYYY-MM", style="Muted.TLabel").pack(anchor="w", pady=(0, 6))
    var = tk.StringVar(value=initial or "")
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
    btn_cancel = ttk.Button(btns, text="Cancel", command=cancel)
    btn_save = ttk.Button(btns, text="Save", command=save)
    btn_cancel.pack(side="right")
    btn_save.pack(side="right", padx=8)
    attach_dialog_tips(
        win,
        [
            (entry, "Start month as YYYY-MM."),
            (btn_save, "Save start month (Ctrl+Enter)."),
            (btn_cancel, "Cancel (Escape)."),
        ],
    )
    bind_dialog_keys(win, save, cancel)
    bound_toplevel(win, 420, 220)
    wait_modal(parent, win)
    return result["month"]


def types_dialog(parent: tk.Misc, store: Store, appearance, on_saved: Callable[[], None] | None = None) -> None:
    win = tk.Toplevel(parent)
    win.title("Types")
    appearance.style_widget(win)
    win.transient(parent)
    body = ttk.Frame(win, padding=12)
    body.pack(fill="both", expand=True)
    holder, tree = table_with_scroll(
        body, columns=("name", "kind", "frequency"), show="headings", selectmode="browse", height=10
    )
    tree.heading("name", text="Name")
    tree.heading("kind", text="Kind")
    tree.heading("frequency", text="Frequency")
    holder.pack(fill="both", expand=True)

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
    btn_add = ttk.Button(btns, text="Add", command=add)
    btn_rename = ttk.Button(btns, text="Rename", command=rename)
    btn_remove = ttk.Button(btns, text="Remove", command=remove)
    btn_close = ttk.Button(btns, text="Close", command=win.destroy)
    btn_add.pack(side="left")
    btn_rename.pack(side="left", padx=6)
    btn_remove.pack(side="left")
    btn_close.pack(side="right")
    attach_dialog_tips(
        win,
        [
            (btn_add, "Add a type from the form."),
            (btn_rename, "Rename the selected type."),
            (btn_remove, "Remove the selected type if unused."),
            (btn_close, "Close (Escape)."),
        ],
    )
    bind_dialog_keys(win, lambda: None, win.destroy)
    refresh()
    bound_toplevel(win, 640, 480)
    wait_modal(parent, win)


def restore_backup_dialog(parent: tk.Misc, backups: list[dict[str, Any]], appearance) -> int | None:
    result: dict[str, int | None] = {"n": None}
    win = tk.Toplevel(parent)
    win.title("Restore backup")
    appearance.style_widget(win)
    win.transient(parent)
    frm = ttk.Frame(win, padding=12)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text="Restoring replaces the database. This cannot be undone.").pack(anchor="w")
    outer, inner = scrollable(frm, bg_key="bg")
    outer.pack(fill="both", expand=True, pady=8)
    choice = tk.IntVar(value=0)
    for item in backups:
        n = item["n"]
        when = datetime.fromtimestamp(item["mtime"], tz=UTC).strftime("%Y-%m-%d %H:%M UTC")
        label = f"Backup {n} — {when} — {item['entity_count']} entities"
        if not item["usable"]:
            label += f" ({item['reason']})"
        rb = ttk.Radiobutton(inner, text=label, variable=choice, value=n)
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
    btn_cancel = ttk.Button(btns, text="Cancel", command=cancel)
    btn_restore = ttk.Button(btns, text="Restore", command=save)
    btn_cancel.pack(side="right")
    btn_restore.pack(side="right", padx=8)
    attach_dialog_tips(
        win,
        [
            (btn_restore, "Replace the database with the selected backup (Ctrl+Enter)."),
            (btn_cancel, "Cancel (Escape)."),
        ],
    )
    bind_dialog_keys(win, save, cancel)
    bound_toplevel(win, 560, 420)
    wait_modal(parent, win)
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
    ("Ctrl+T", "Toggle House Light / House Dark"),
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
