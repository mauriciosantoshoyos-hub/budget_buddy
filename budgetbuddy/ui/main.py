"""Main window: Month · Projections · Settings."""

from __future__ import annotations

import os
import sqlite3
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from budgetbuddy import APP_NAME, SCHEMA_VERSION
from budgetbuddy.applog import log_exception
from budgetbuddy.db import (
    backup_path,
    connect,
    dump_app_data,
    export_json,
    list_backups,
    load_app_data_into,
    migrate,
    parse_export,
    quick_check,
    rotate_backups,
)
from budgetbuddy.errors import BudgetError, ValidationError
from budgetbuddy.importdata import validated_dump
from budgetbuddy.model import Store
from budgetbuddy.prefs import save_prefs
from budgetbuddy.ui.appearance import Appearance
from budgetbuddy.ui.dialogs import (
    Tooltip,
    confirm_import,
    first_run_month,
    pick_export_path,
    pick_import_path,
    restore_backup_dialog,
    shortcuts_text,
    types_dialog,
)
from budgetbuddy.ui.month_tab import MonthPane
from budgetbuddy.ui.proj_tab import ProjPane
from budgetbuddy.undo import UndoStack


def _focus_is_entry(widget: tk.Misc | None) -> bool:
    if widget is None:
        return False
    cls = widget.winfo_class()
    return cls in ("TEntry", "Entry", "TCombobox", "TSpinbox", "Text", "Spinbox")


class MainWindow:
    def __init__(self, root: tk.Tk, conn: sqlite3.Connection, prefs: dict, lock) -> None:
        self.root = root
        self.conn = conn
        self.prefs = prefs
        self.lock = lock
        self.store = Store(conn)
        self.undo = UndoStack()
        self.appearance = Appearance(root, text_size=prefs["text_size"], theme=prefs["theme"])
        self.selected_month = prefs.get("last_viewed_month")
        self._building = True
        self._build()
        self._building = False
        self._maybe_first_run_month()

    def _build(self) -> None:
        self.root.title(APP_NAME)
        self.root.minsize(800, 560)
        chrome = ttk.Frame(self.root, padding=(8, 6))
        chrome.pack(fill="x")
        self.theme_var = tk.StringVar(value=self.appearance.theme)
        ttk.Radiobutton(chrome, text="Light", value="light", variable=self.theme_var, command=self._on_theme).pack(side="left")
        ttk.Radiobutton(chrome, text="Dark", value="dark", variable=self.theme_var, command=self._on_theme).pack(side="left", padx=(0, 12))
        self.btn_minus = ttk.Button(chrome, text="A−", command=lambda: self._bump_text(-1), width=3)
        self.btn_minus.pack(side="left")
        self.btn_plus = ttk.Button(chrome, text="A+", command=lambda: self._bump_text(1), width=3)
        self.btn_plus.pack(side="left", padx=4)
        self.btn_reset = ttk.Button(chrome, text="Reset", command=self._reset_text)
        self.btn_reset.pack(side="left")
        Tooltip(self.btn_minus, "Smaller text (Ctrl+−)", self.appearance)
        Tooltip(self.btn_plus, "Larger text (Ctrl++)", self.appearance)
        Tooltip(self.btn_reset, "Reset text size (Ctrl+0)", self.appearance)

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.month_tab = ttk.Frame(self.notebook, padding=12)
        self.proj_tab = ttk.Frame(self.notebook, padding=12)
        self.settings_tab = ttk.Frame(self.notebook, padding=0)
        self.notebook.add(self.month_tab, text="Month")
        self.notebook.add(self.proj_tab, text="Projections")
        self.notebook.add(self.settings_tab, text="Settings")

        self._build_settings()
        self.month_pane = MonthPane(self)
        self.proj_pane = ProjPane(self)
        self._bind_keys()
        self._sync_text_buttons()
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _build_settings(self) -> None:
        canvas = tk.Canvas(self.settings_tab, highlightthickness=0)
        scroll = ttk.Scrollbar(self.settings_tab, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas, padding=12)
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.appearance.style_widget(canvas)

        ttk.Label(inner, text="Appearance is in the tab bar (Light / Dark, A− / A+).").pack(anchor="w", pady=(0, 8))
        ttk.Label(inner, text="GnuCash book path").pack(anchor="w", pady=(8, 0))
        self.book_var = tk.StringVar(value=self.store.settings().get("gnucash_book") or "")
        book_row = ttk.Frame(inner)
        book_row.pack(fill="x")
        ttk.Entry(book_row, textvariable=self.book_var).pack(side="left", fill="x", expand=True)
        ttk.Button(book_row, text="Save path", command=self._save_book_path).pack(side="left", padx=6)
        ttk.Button(inner, text="Types…", command=self._open_types).pack(anchor="w", pady=4)
        ttk.Button(inner, text="Export JSON…", command=self._export_json).pack(anchor="w", pady=4)
        ttk.Button(inner, text="Import JSON…", command=self._import_json).pack(anchor="w", pady=4)
        ttk.Button(inner, text="Restore backup…", command=self._restore_backup).pack(anchor="w", pady=4)

        ttk.Label(inner, text="Keyboard shortcuts", font=self.appearance.fonts["heading"]).pack(anchor="w", pady=(16, 4))
        box = tk.Text(inner, height=16, wrap="word", width=64)
        box.insert("1.0", shortcuts_text())
        box.configure(state="disabled")
        box.pack(fill="x")
        self.appearance.style_widget(box)
        self._settings_inner = inner
        self._settings_canvas = canvas

        def _wheel(event) -> str:
            delta = -1 if getattr(event, "num", None) == 5 or getattr(event, "delta", 0) < 0 else 1
            canvas.yview_scroll(-delta, "units")
            return "break"

        canvas.bind("<MouseWheel>", _wheel)
        canvas.bind("<Button-4>", _wheel)
        canvas.bind("<Button-5>", _wheel)

    def _save_book_path(self) -> None:
        try:
            self.store.update_settings(gnucash_book=self.book_var.get().strip())
        except Exception as exc:
            self._fail(exc)

    def _open_types(self) -> None:
        def saved() -> None:
            self.undo.clear()
            self.undo.push(lambda: None)

        types_dialog(self.root, self.store, self.appearance, on_saved=self._after_types)

    def _after_types(self) -> None:
        self.month_pane.refresh()

    def _export_json(self) -> None:
        path = pick_export_path(self.root)
        if not path:
            return
        try:
            export_json(self.conn, path)
        except OSError as exc:
            self._fail(exc)

    def _import_json(self) -> None:
        path = pick_import_path(self.root)
        if not path:
            return
        try:
            data = parse_export(path.read_text(encoding="utf-8"))
            migrated = validated_dump(data)
        except (OSError, BudgetError, ValueError) as exc:
            messagebox.showerror(APP_NAME, str(exc), parent=self.root)
            return
        healthy = quick_check(self.conn)
        if not confirm_import(self.root, rotated=healthy):
            return
        try:
            if healthy:
                rotate_backups(self.conn)
            load_app_data_into(self.conn, migrated)
            self.conn.commit()
            self.undo.clear()
            self.store = Store(self.conn)
        except Exception as exc:
            self.conn.rollback()
            self._fail(exc)

    def _restore_backup(self) -> None:
        backups = list_backups()
        if not backups:
            messagebox.showinfo(APP_NAME, "No backups yet.", parent=self.root)
            return
        n = restore_backup_dialog(self.root, backups, self.appearance)
        if n is None:
            return
        src_path = backup_path(n)
        try:
            src = connect(src_path, readonly=True)
            data = dump_app_data(src)
            src.close()
            if int(data["schema_version"]) > SCHEMA_VERSION:
                raise BudgetError("That backup is from a newer version.")
            healthy = quick_check(self.conn)
            if healthy:
                rotate_backups(self.conn)
            load_app_data_into(self.conn, data)
            if int(data["schema_version"]) < SCHEMA_VERSION:
                migrate(self.conn)
            self.conn.commit()
            self.undo.clear()
            self.store = Store(self.conn)
        except Exception as exc:
            self.conn.rollback()
            self._fail(exc)

    def _maybe_first_run_month(self) -> None:
        if self.prefs.get("last_viewed_month"):
            return
        month = first_run_month(self.root, self.appearance)
        if month is None:
            self.close()
            return
        self.selected_month = month
        self.prefs["last_viewed_month"] = month
        save_prefs(self.prefs)
        self.month_pane._fill_months()
        self.month_pane.refresh()

    def _on_theme(self) -> None:
        self.appearance.set_theme(self.theme_var.get())
        self.prefs["theme"] = self.appearance.theme
        save_prefs(self.prefs)
        self.proj_pane.refresh()
        self.appearance.style_widget(self._settings_canvas)

    def _bump_text(self, delta: int) -> None:
        self.appearance.bump(delta)
        self.prefs["text_size"] = self.appearance.text_size
        save_prefs(self.prefs)
        self._sync_text_buttons()
        self.proj_pane.refresh()

    def _reset_text(self) -> None:
        self.appearance.reset_text_size()
        self.prefs["text_size"] = self.appearance.text_size
        save_prefs(self.prefs)
        self._sync_text_buttons()

    def _sync_text_buttons(self) -> None:
        self.btn_minus.state(["!disabled"] if self.appearance.can_decrease() else ["disabled"])
        self.btn_plus.state(["!disabled"] if self.appearance.can_increase() else ["disabled"])

    def _bind_keys(self) -> None:
        root = self.root
        root.bind_all("<Control-z>", self._on_undo)
        root.bind_all("<Control-Z>", self._on_undo)
        root.bind_all("<Control-Key-1>", lambda e: self._tab(0))
        root.bind_all("<Control-Key-2>", lambda e: self._tab(1))
        root.bind_all("<Control-Key-3>", lambda e: self._tab(2))
        root.bind_all("<Control-minus>", lambda e: self._key_text(-1))
        root.bind_all("<Control-plus>", lambda e: self._key_text(1))
        root.bind_all("<Control-equal>", lambda e: self._key_text(1))
        root.bind_all("<Control-0>", lambda e: self._key_reset())
        root.bind_all("<Control-t>", lambda e: self._key_theme())
        root.bind_all("<Control-T>", lambda e: self._key_theme())
        root.bind_all("<Control-n>", lambda e: self._month_add())
        root.bind_all("<Control-N>", lambda e: self._month_add())
        root.bind_all("<Alt-Left>", lambda e: self._month_step(-1))
        root.bind_all("<Alt-Right>", lambda e: self._month_step(1))

    def _month_add(self):
        if self._typing() or self._modal_open():
            return "break"
        if str(self.notebook.index("current")) != "0" and self.notebook.index(self.notebook.select()) != 0:
            return "break"
        self.month_pane.add()
        return "break"

    def _month_step(self, delta: int):
        if self._typing() or self._modal_open():
            return "break"
        self.month_pane._step(delta)
        return "break"

    def _typing(self) -> bool:
        return _focus_is_entry(self.root.focus_get())

    def _modal_open(self) -> bool:
        for child in self.root.winfo_children():
            if isinstance(child, tk.Toplevel) and child.winfo_exists():
                try:
                    if child.grab_current() == str(child) or child.grab_status() == "local":
                        return True
                except tk.TclError:
                    continue
        return False

    def _on_undo(self, _event=None):
        if self._typing() or self._modal_open():
            return "break"
        self.undo.undo()
        return "break"

    def _tab(self, index: int):
        if self._typing() or self._modal_open():
            return "break"
        self.notebook.select(index)
        return "break"

    def _key_text(self, delta: int):
        if self._typing():
            return None
        self._bump_text(delta)
        return "break"

    def _key_reset(self):
        if self._typing():
            return None
        self._reset_text()
        return "break"

    def _key_theme(self):
        if self._typing():
            return None
        self.appearance.toggle_theme()
        self.theme_var.set(self.appearance.theme)
        self.prefs["theme"] = self.appearance.theme
        save_prefs(self.prefs)
        self.proj_pane.refresh()
        return "break"

    def _fail(self, exc: BaseException) -> None:
        log_exception(exc)
        messagebox.showerror(
            APP_NAME,
            "Something went wrong — details in the log",
            parent=self.root,
        )

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass
        try:
            self.lock.release()
        except Exception:
            pass
        self.root.destroy()


def run_app(*, conn, prefs, lock, root: tk.Tk | None = None) -> tk.Tk:
    own = root is None
    if root is None:
        root = tk.Tk()
    MainWindow(root, conn, prefs, lock)
    if own:
        root.mainloop()
    return root
