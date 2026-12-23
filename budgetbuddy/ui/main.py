"""Main window: Month · Projections · Settings."""

from __future__ import annotations

import contextlib
import sqlite3
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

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
from budgetbuddy.errors import BudgetError
from budgetbuddy.importdata import empty_dump, validated_dump
from budgetbuddy.model import Store
from budgetbuddy.money import format_money
from budgetbuddy.prefs import MAX_TEXT_SIZE, MIN_TEXT_SIZE, save_prefs
from budgetbuddy.ui.appearance import Appearance
from budgetbuddy.ui.dialogs import (
    ask_year,
    confirm_import,
    first_run_month,
    pick_export_path,
    pick_import_path,
    restore_backup_dialog,
    shortcuts_text,
    text_with_scroll,
    types_dialog,
)
from budgetbuddy.ui.month_tab import MonthPane
from budgetbuddy.ui.proj_tab import ProjPane
from budgetbuddy.ui.wizard import import_from_gnucash
from budgetbuddy.undo import UndoStack
from tkui import (
    FontSizeButtons,
    ThemeManager,
    ThemeSelector,
    TooltipManager,
    ensure_dpi_awareness,
    header_bar,
    scrollable,
)


def skipped_text(skipped: tuple[str, ...], limit: int = 8) -> str:
    """The import confirmation's list of spreadsheet rows that won't be added.

    ``skipped`` holds one reason per row; ``limit`` caps how many are listed.
    Returns "" when nothing is skipped, else a paragraph to append.
    """
    if not skipped:
        return ""
    lines = "\n".join(f"• {reason}" for reason in skipped[:limit])
    more = f"\n… and {len(skipped) - limit} more" if len(skipped) > limit else ""
    return f"\n\nNot added ({len(skipped)} rows):\n{lines}{more}"


def audit_setting_texts(settings: dict) -> dict[str, str]:
    """The Settings tab's audit fields as they are shown for editing.

    ``settings`` is the stored settings row (``Store.settings()``). Returns
    field key -> text, the same text a save compares against.
    """
    return {
        "match_window_days": str(settings["match_window_days"]),
        "tolerance_pct": str(settings["tolerance_pct"]),
        "tolerance_abs": format_money(int(settings["tolerance_abs"])).replace("$", ""),
        "stale_months": str(settings["stale_months"]),
    }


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
        theme = prefs.get("theme") or "house-light"
        # §5.1a: text size runs 8–32 pt; the vendored tkui defaults to a 22 pt ceiling.
        bounds = {"min_size": MIN_TEXT_SIZE, "max_size": MAX_TEXT_SIZE}
        try:
            self.manager = ThemeManager(root, theme=theme, size=11, **bounds)
        except KeyError:
            self.manager = ThemeManager(root, theme="house-light", size=11, **bounds)
        self.appearance = Appearance(self.manager)
        self.tooltips = TooltipManager(root)
        self.selected_month = prefs.get("last_viewed_month")
        self._building = True
        self._build()
        self._building = False
        self._maybe_first_run_month()

    def _build(self) -> None:
        self.root.title(APP_NAME)
        self.root.minsize(800, 560)
        bar = header_bar(self.root, APP_NAME, "Month · Projections · Settings", logo="B")
        self.size_btns = FontSizeButtons(bar, on_change=self._on_tkui_state)
        self.size_btns.pack(side="right", padx=(10, 0))
        self.theme_sel = ThemeSelector(bar, on_change=self._on_tkui_state)
        self.theme_sel.pack(side="right")
        tips = self.tooltips
        tips.attach(self.size_btns.smaller, "Smaller text (Ctrl+−)")
        tips.attach(self.size_btns.larger, "Larger text (Ctrl++)")
        if self.size_btns.reset_button is not None:
            tips.attach(self.size_btns.reset_button, "Reset text size (Ctrl+0)")
        tips.attach(self.theme_sel, "Colour theme. Ctrl+T toggles House Light / House Dark.")

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.month_tab = ttk.Frame(self.notebook, padding=12)
        self.proj_tab = ttk.Frame(self.notebook, padding=12)
        self.settings_tab = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(self.month_tab, text="Month")
        self.notebook.add(self.proj_tab, text="Projections")
        self.notebook.add(self.settings_tab, text="Settings")

        self._build_settings()
        self.month_pane = MonthPane(self)
        self.proj_pane = ProjPane(self)
        self._bind_keys()
        # Subscribe first so the saved size's apply re-fits the Month columns.
        self.manager.subscribe(self._on_tkui_colors)
        saved = int(self.prefs.get("text_size") or 11)
        self.manager.apply(size=saved)
        self._sync_size_buttons()
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _build_settings(self) -> None:
        # §5.1a: the Settings tab scrolls when large text makes it taller than the window.
        outer, inner = scrollable(self.settings_tab, bg_key="bg")
        outer.pack(fill="both", expand=True)
        ttk.Label(inner, text="Theme and text size are in the header (dropdown, A− / A+ / Reset).").pack(anchor="w", pady=(0, 8))
        ttk.Label(inner, text="GnuCash book path").pack(anchor="w", pady=(8, 0))
        self.book_var = tk.StringVar(value=self.store.settings().get("gnucash_book") or "")
        book_row = ttk.Frame(inner)
        book_row.pack(fill="x")
        book_entry = ttk.Entry(book_row, textvariable=self.book_var)
        book_entry.pack(side="left", fill="x", expand=True)
        btn_browse = ttk.Button(book_row, text="Browse…", command=self._browse_book)
        btn_browse.pack(side="left", padx=(6, 0))
        btn_save_book = ttk.Button(book_row, text="Save path", command=self._save_book_path)
        btn_save_book.pack(side="left", padx=6)
        self._build_audit_settings(inner)
        btn_types = ttk.Button(inner, text="Types…", command=self._open_types)
        btn_types.pack(anchor="w", pady=4)
        btn_export = ttk.Button(inner, text="Export JSON…", command=self._export_json)
        btn_export.pack(anchor="w", pady=4)
        btn_import = ttk.Button(inner, text="Import JSON…", command=self._import_json)
        btn_import.pack(anchor="w", pady=4)
        btn_restore = ttk.Button(inner, text="Restore backup…", command=self._restore_backup)
        btn_restore.pack(anchor="w", pady=4)
        btn_reset = ttk.Button(inner, text="Reset all data…", command=self._reset_all)
        btn_reset.pack(anchor="w", pady=4)
        self.tooltips.attach(
            btn_reset, "Delete every item, amount, status and note and start empty. A backup is made first."
        )
        btn_month = ttk.Button(inner, text="Change start month…", command=self._change_start_month)
        btn_month.pack(anchor="w", pady=4)
        btn_import_gc = ttk.Button(inner, text="Import from GnuCash…", command=self._import_gnucash)
        btn_import_gc.pack(anchor="w", pady=4)
        btn_import_sheet = ttk.Button(inner, text="Import budget spreadsheet…", command=self._import_sheet)
        btn_import_sheet.pack(anchor="w", pady=4)
        self.tooltips.attach(
            btn_import_sheet,
            "Read a .ods budget with one sheet per month (January … December) and add every row: "
            "bills, loans, cards, card charges and income, with each month's amount, Paid/Due and notes.",
        )
        tips = self.tooltips
        tips.attach(book_entry, "SQLite GnuCash book. The app never writes to it.")
        tips.attach(btn_browse, "Choose a .gnucash SQLite book.")
        tips.attach(btn_save_book, "Save the typed book path.")
        tips.attach(btn_types, "Add, rename, or remove types.")
        tips.attach(btn_export, "Export all data to JSON (includes notes).")
        tips.attach(btn_import, "Replace all data from a JSON export.")
        tips.attach(btn_restore, "Restore a rotated database backup.")
        tips.attach(btn_month, "Change the month BudgetBuddy starts on (YYYY-MM).")
        tips.attach(btn_import_gc, "Scan the book and add checking, cards, and loans for the start month.")

        ttk.Label(inner, text="Keyboard shortcuts", font=self.appearance.fonts["heading"]).pack(anchor="w", pady=(16, 4))
        box_hold, box = text_with_scroll(inner, height=16, wrap="none")
        box_hold.pack(fill="both", expand=True)
        box.insert("1.0", shortcuts_text())
        box.configure(state="disabled")
        self.appearance.style_widget(box)
        self._settings_shortcuts = box

    def _build_audit_settings(self, inner: ttk.Frame) -> None:
        """Match window, default tolerance, stale months (§5.1, limits §4.0d).

        Each field saves on Enter or when it loses focus, after validation.
        """
        box = ttk.Frame(inner)
        box.pack(anchor="w", pady=(10, 4), fill="x")
        ttk.Label(box, text="Audit", font=self.appearance.fonts["heading"]).grid(row=0, column=0, columnspan=4, sticky="w")
        cur = audit_setting_texts(self.store.settings())
        fields = (
            ("match_window_days", "Match window (days)", cur["match_window_days"], "Days either side of the due date a GnuCash transaction can match (0–31)."),
            ("tolerance_pct", "Tolerance %", cur["tolerance_pct"], "Amount drift only beyond max(this % of the amount, the $ below). 0–100."),
            ("tolerance_abs", "Tolerance $", cur["tolerance_abs"], "Minimum drift in dollars before it's reported."),
            ("stale_months", "Stale months", cur["stale_months"], "Flag a monthly item with no GnuCash match in this many months (1–24)."),
        )
        self._settings_err = ttk.Label(box, text="", style="Danger.TLabel")
        self._settings_vars = {}
        for i, (key, label, value, tip) in enumerate(fields):
            ttk.Label(box, text=label).grid(row=1 + i // 2, column=(i % 2) * 2, sticky="w", padx=(0, 6), pady=2)
            var = tk.StringVar(value=value)
            ent = ttk.Entry(box, textvariable=var, width=10)
            ent.grid(row=1 + i // 2, column=(i % 2) * 2 + 1, sticky="w", padx=(0, 18), pady=2)
            self._settings_vars[key] = (var, value)
            ent.bind("<Return>", lambda e, k=key: self._save_audit_setting(k))
            ent.bind("<KP_Enter>", lambda e, k=key: self._save_audit_setting(k))
            ent.bind("<FocusOut>", lambda e, k=key: self._save_audit_setting(k))
            self.tooltips.attach(ent, tip)
        self._settings_err.grid(row=3, column=0, columnspan=4, sticky="w")

    def _reload_settings(self) -> None:
        """Show the stored Settings again after the data was replaced (§5.1).

        Each field's "last saved" text is reset too, so a value typed after a
        JSON import, Reset or Restore is compared with what is stored now.
        """
        stored = self.store.settings()
        for key, text in audit_setting_texts(stored).items():
            var, _last = self._settings_vars[key]
            var.set(text)
            self._settings_vars[key] = (var, text)
        self._settings_err.configure(text="")
        self.book_var.set(stored.get("gnucash_book") or "")

    def _save_audit_setting(self, key: str) -> None:
        var, last = self._settings_vars[key]
        raw = var.get().strip()
        if raw == last:
            return
        try:
            self.store.update_settings(**{key: raw})
        except BudgetError as exc:
            self._settings_err.configure(text=str(exc))
            return
        self._settings_err.configure(text="")
        self._settings_vars[key] = (var, raw)
        # A Settings change marks audit findings out of date (§6.4).
        self.month_pane.audit.data_changed(self.selected_month)

    def _browse_book(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.root,
            title="GnuCash book",
            filetypes=[
                ("GnuCash", "*.gnucash"),
                ("SQLite", "*.sqlite *.db"),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return
        self.book_var.set(path)
        self._save_book_path()

    def _save_book_path(self) -> None:
        path = self.book_var.get().strip()
        try:
            self.store.update_settings(gnucash_book=path)
        except BudgetError as exc:
            self._fail(exc)
            return
        if not path:
            return
        from budgetbuddy.errors import BookError
        from budgetbuddy.gnucash import Book

        try:
            book = Book(path)
        except BookError as exc:
            messagebox.showerror(APP_NAME, str(exc), parent=self.root)
            return
        n = len(book.step1_accounts())
        book.close()
        messagebox.showinfo(
            APP_NAME,
            f"Book saved. {n} checking/card/loan account(s) can be imported.\n"
            "Use Import from GnuCash… to scan them into the start month.",
            parent=self.root,
        )

    def _change_start_month(self) -> None:
        month = first_run_month(self.root, self.appearance, initial=self.selected_month)
        if not month:
            return
        self.selected_month = month
        self.prefs["last_viewed_month"] = month
        save_prefs(self.prefs)
        self.month_pane._fill_months()
        self.month_pane.refresh()

    def _import_gnucash(self) -> None:
        # The whole wizard (accounts + recurring items) is one undo step (§5.3).
        with self.undo.action(self.conn):
            import_from_gnucash(self)
        self.month_pane.refresh()
        self.proj_pane.refresh()

    def _open_types(self) -> None:
        with self.undo.action(self.conn):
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
        except Exception as exc:  # noqa: BLE001 - roll back any failure, then report it
            self.conn.rollback()
            self._fail(exc)
            return
        self._data_replaced()

    def _reset_all(self) -> None:
        healthy = quick_check(self.conn)
        backup_note = (
            "A backup is made first (Settings → Restore backup… brings it back)."
            if healthy
            else "The database failed an integrity check, so no backup can be made."
        )
        if not messagebox.askyesno(
            APP_NAME,
            "Delete ALL items, amounts, Paid/Due and notes and start empty?\n\n" + backup_note,
            icon="warning",
            default="no",
            parent=self.root,
        ):
            return
        try:
            if healthy:
                rotate_backups(self.conn)
            load_app_data_into(self.conn, empty_dump())
            self.conn.commit()
            self.undo.clear()
            self.store = Store(self.conn)
        except Exception as exc:  # noqa: BLE001 - roll back any failure, then report it
            self.conn.rollback()
            self._fail(exc)
            return
        self._data_replaced()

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
        except Exception as exc:  # noqa: BLE001 - roll back any failure, then report it
            self.conn.rollback()
            self._fail(exc)
            return
        self._data_replaced()

    def _import_sheet(self) -> None:
        from budgetbuddy.sheet_import import apply_plan, plan_from_file, year_from_name

        path = filedialog.askopenfilename(
            parent=self.root,
            title="Import budget spreadsheet",
            filetypes=[("OpenDocument spreadsheet", "*.ods"), ("All files", "*.*")],
        )
        if not path:
            return
        # §1.1: never fall back to the clock's year; ask when the name has none.
        year = year_from_name(path)
        if year is None:
            year = ask_year(self.root, self.appearance, path)
            if year is None:
                return
        try:
            plan = plan_from_file(path, self.store, year)
        except BudgetError as exc:
            messagebox.showerror(APP_NAME, str(exc), parent=self.root)
            return
        kinds: dict[str, int] = {}
        for item in plan.items:
            kinds[item.kind] = kinds.get(item.kind, 0) + 1
        summary = ", ".join(f"{n} {k}" for k, n in kinds.items())
        if not messagebox.askokcancel(
            APP_NAME,
            f"Add {len(plan.items)} items from {plan.first} to {plan.last} ({summary})?\n\n"
            "Items whose name already exists are kept as they are. A backup is made first. "
            "Balances aren't in the spreadsheet: set them with Edit afterwards."
            + skipped_text(plan.skipped),
            parent=self.root,
        ):
            return
        try:
            if quick_check(self.conn):
                rotate_backups(self.conn)
            # apply_plan puts every table back as it was when it fails part-way.
            counts = apply_plan(self.store, plan)
        except Exception as exc:  # noqa: BLE001 - nothing was kept; report it
            self.conn.rollback()
            self.month_pane.refresh()
            if isinstance(exc, BudgetError):
                messagebox.showerror(APP_NAME, str(exc), parent=self.root)
            else:
                self._fail(exc)
            return
        # Like JSON import, a spreadsheet import isn't an undo step (a backup is made instead).
        self.undo.clear()
        self.month_pane.audit.clear()
        moved = ""
        month = self.selected_month
        if not month or month < plan.first:
            # The imported items start after the month on screen: show their first month.
            self.month_pane._set_month(plan.first)
            moved = f"\n\nShowing {plan.first}, the first imported month."
        else:
            self.month_pane._fill_months()
            self.month_pane.refresh()
        self.proj_pane.refresh()
        messagebox.showinfo(
            APP_NAME,
            f"Added {counts['created']} items ({counts['reused']} already existed).{moved}",
            parent=self.root,
        )

    def _data_replaced(self) -> None:
        """JSON import / Reset / Restore backup: clear findings and redraw everything (§6.4)."""
        self._reload_settings()
        self.month_pane.audit.clear()
        self.month_pane._fill_months()
        self.month_pane.refresh()
        self.proj_pane.refresh()
        messagebox.showinfo(APP_NAME, "Data replaced.", parent=self.root)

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

    def _on_tkui_state(self, state=None) -> None:
        if state is None:
            state = self.manager.state()
        self.prefs["theme"] = state["theme"]
        self.prefs["text_size"] = state["size"]
        save_prefs(self.prefs)
        self._sync_size_buttons()
        self.proj_pane.refresh()
        if getattr(self, "_settings_shortcuts", None) is not None:
            self.appearance.style_widget(self._settings_shortcuts)

    def _on_tkui_colors(self, _colors=None) -> None:
        if getattr(self, "month_pane", None) is not None:
            # A repaint isn't a data change: keep audit findings current.
            audit = self.month_pane.audit
            audit._busy, was = True, audit._busy
            try:
                self.month_pane.refresh()
            finally:
                audit._busy = was
        if getattr(self, "proj_pane", None) is not None:
            self.proj_pane.refresh()

    def _on_theme(self) -> None:
        self._on_tkui_state()

    def _sync_size_buttons(self) -> None:
        self.size_btns.smaller.state(["disabled"] if self.appearance.text_size <= MIN_TEXT_SIZE else ["!disabled"])
        self.size_btns.larger.state(["disabled"] if self.appearance.text_size >= MAX_TEXT_SIZE else ["!disabled"])

    def _bump_text(self, delta: int) -> None:
        self.appearance.bump(delta)
        self._sync_size_buttons()
        self._on_tkui_state()

    def _reset_text(self) -> None:
        self.appearance.reset_text_size()
        self._sync_size_buttons()
        self._on_tkui_state()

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
        root.bind_all("<Control-Shift-KeyPress-A>", lambda e: self._toggle_audit())
        root.bind_all("<Control-Shift-KeyPress-a>", lambda e: self._toggle_audit())

    def _on_month_tab(self) -> bool:
        return self.notebook.index("current") == 0

    def _month_add(self):
        if self._typing() or self._modal_open() or not self._on_month_tab():
            return "break"
        self.month_pane.add()
        return "break"

    def _month_step(self, delta: int):
        # §5.1b: Alt+←/→ are Month-tab keys.
        if self._typing() or self._modal_open() or not self._on_month_tab():
            return "break"
        self.month_pane._step(delta)
        return "break"

    def _toggle_audit(self):
        """Ctrl+Shift+A: collapse / expand the audit panel (§5.1, §5.1b)."""
        if self._typing() or self._modal_open() or not self._on_month_tab():
            return "break"
        self.month_pane.toggle_audit()
        return "break"

    def _typing(self) -> bool:
        return _focus_is_entry(self.root.focus_get())

    def _modal_open(self) -> bool:
        # Every modal dialog holds the grab (dialogs.begin_modal), nested ones included.
        try:
            return self.root.grab_current() is not None
        except (tk.TclError, KeyError):
            # A grab on a window tkinter doesn't know (e.g. a native message box).
            return True

    def _on_undo(self, _event=None):
        if self._typing() or self._modal_open():
            return "break"
        if self.undo.undo():
            self.month_pane.refresh()
            self.proj_pane.refresh()
        else:
            self.root.bell()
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
        self._on_tkui_state()
        return "break"

    def _fail(self, exc: BaseException) -> None:
        log_exception(exc)
        messagebox.showerror(
            APP_NAME,
            "Something went wrong — details in the log",
            parent=self.root,
        )

    def close(self) -> None:
        with contextlib.suppress(sqlite3.Error):
            self.conn.close()
        with contextlib.suppress(OSError):
            self.lock.release()
        self.root.destroy()


def run_app(*, conn, prefs, lock, root: tk.Tk | None = None) -> tk.Tk:
    ensure_dpi_awareness()
    own = root is None
    if root is None:
        root = tk.Tk()
    MainWindow(root, conn, prefs, lock)
    if own:
        root.mainloop()
    return root
