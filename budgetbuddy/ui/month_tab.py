"""Month tab Treeview, totals, and row actions."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from budgetbuddy import inline, paychecks
from budgetbuddy.errors import ValidationError
from budgetbuddy.model import Entity
from budgetbuddy.money import format_money
from budgetbuddy.months import (
    FIRST_MONTH,
    LAST_MONTH,
    add_months,
    parse_month,
    surrounding_months,
)
from budgetbuddy.monthview import (
    SECTION_TITLES,
    SECTIONS,
    attach_kinds,
    build_month,
    month_entry,
    nearest_month_with_items,
)
from budgetbuddy.paychecks import can_calculate
from budgetbuddy.snapshot import BudgetData, load
from budgetbuddy.ui.audit_panel import AuditPanel
from budgetbuddy.ui.cell_edit import CellEditor, CellTip
from budgetbuddy.ui.dialogs import table_with_scroll
from budgetbuddy.ui.entity_dialog import (
    ask_fork,
    deactivate_dialog,
    entity_dialog,
    notes_dialog,
    paycheck_dialog,
    pick_type,
)

MONTH_COLUMNS = ("name", "amount", "pay", "day", "status", "detail", "notes")
# Treeview column id -> inline-editable field (§5.2); Status/Notes are click-only.
COLUMN_KEYS = {"#1": "name", "#2": "amount", "#3": "pay", "#4": "day", "#6": "detail"}
CONTROL_MASK = 0x0004  # Tk event.state bit for a held Control key


def step_buttons_enabled(month: str | None) -> tuple[bool, bool]:
    """Whether ‹ and › can step from ``month`` (§4.0d year bounds).

    ``month`` is the selected YYYY-MM, or None before one is chosen.
    Returns (previous enabled, next enabled).
    """
    if not month:
        return False, False
    return month > FIRST_MONTH, month < LAST_MONTH


def sections_with(sections_open: dict[str, bool] | None, changes: dict[str, bool]) -> dict[str, bool]:
    """A new open/closed map for the Month sections (prefs, §8).

    ``sections_open`` is the saved map (missing keys mean open);
    ``changes`` the sections just opened (True) or closed (False).
    Returns a fresh map for every section, leaving the input unchanged.
    """
    base = {key: bool((sections_open or {}).get(key, True)) for key in SECTIONS}
    return {**base, **{k: v for k, v in changes.items() if k in base}}


class MonthPane:
    def __init__(self, host) -> None:
        self.host = host
        self.tab = host.month_tab
        self._entity_ids: dict[str, int] = {}
        self._row_info: dict[str, tuple[str, str]] = {}
        self._editor: CellEditor | None = None
        self._build()
        self.refresh()

    def _build(self) -> None:
        tab = self.tab
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)
        top = ttk.Frame(tab)
        top.grid(row=0, column=0, sticky="ew")
        btn_prev = self.btn_prev = ttk.Button(top, text="‹", width=3, command=lambda: self._step(-1))
        btn_prev.pack(side="left")
        self.month_var = tk.StringVar(value=self.host.selected_month or "")
        self.month_combo = ttk.Combobox(top, textvariable=self.month_var, width=10, state="readonly")
        self.month_combo.pack(side="left", padx=4)
        self.month_combo.bind("<<ComboboxSelected>>", lambda e: self._set_month(self.month_var.get()))
        btn_next = self.btn_next = ttk.Button(top, text="›", width=3, command=lambda: self._step(1))
        btn_next.pack(side="left")
        self.totals_var = tk.StringVar(value="")
        ttk.Label(top, textvariable=self.totals_var).pack(side="left", padx=16)

        cols = MONTH_COLUMNS
        # Table on top, audit findings below (shown after Run Audit).
        self.split = ttk.PanedWindow(tab, orient=tk.VERTICAL)
        holder, self.tree = table_with_scroll(self.split, columns=cols, show="tree headings", selectmode="browse")
        self.tree.heading("name", text="Name")
        self.tree.heading("amount", text="Amount / Balance")
        self.tree.heading("pay", text="Pay from / to")
        self.tree.heading("day", text="Day")
        self.tree.heading("status", text="Status")
        self.tree.heading("detail", text="Detail")
        self.tree.heading("notes", text="Notes")
        self.tree.column("#0", width=24, stretch=False)
        self.split.grid(row=1, column=0, sticky="nsew", pady=8)
        self.split.add(holder, weight=3)
        # Shown over the empty table when no item is in range this month.
        self.empty_hint = ttk.Frame(holder, padding=16)
        self.empty_msg = ttk.Label(self.empty_hint, text="", justify="center", wraplength=520)
        self.empty_msg.pack()
        self.empty_go = ttk.Button(self.empty_hint, text="Go", command=self._go_to_items)
        self.empty_go.pack(pady=(8, 0))
        self._items_month: str | None = None
        self.audit = AuditPanel(self.host, self.split, self.refresh)
        self.audit.frame.bind("<<AuditHide>>", self._hide_audit)

        btns = ttk.Frame(tab)
        btns.grid(row=2, column=0, sticky="ew")
        self.btn_add = ttk.Button(btns, text="+ Add", command=self.add)
        self.btn_add.pack(side="left")
        self.btn_edit = ttk.Button(btns, text="Edit", command=self.edit)
        self.btn_edit.pack(side="left", padx=4)
        self.btn_del = ttk.Button(btns, text="Delete", command=self.delete)
        self.btn_del.pack(side="left")
        self.btn_deact = ttk.Button(btns, text="Deactivate…", command=self.deactivate)
        self.btn_deact.pack(side="left", padx=4)
        self.btn_pay = ttk.Button(btns, text="Bi-weekly…", command=self.paychecks)
        self.btn_pay.pack(side="left")
        self.btn_audit = ttk.Button(btns, text="Run Audit", command=self.run_audit)
        self.btn_audit.pack(side="left", padx=8)
        self.btn_expand = ttk.Button(btns, text="Expand all", command=self.expand_all)
        self.btn_expand.pack(side="right")
        self.btn_collapse = ttk.Button(btns, text="Collapse all", command=self.collapse_all)
        self.btn_collapse.pack(side="right", padx=4)
        tips = self.host.tooltips
        tips.attach(btn_prev, "Previous month (Alt+Left)")
        tips.attach(btn_next, "Next month (Alt+Right)")
        tips.attach(self.month_combo, "Selected month")
        tips.attach(self.btn_add, "Add entity (Ctrl+N)")
        tips.attach(self.btn_edit, "Edit selected entity (Enter)")
        tips.attach(self.btn_del, "Delete selected entity (Delete)")
        tips.attach(self.btn_deact, "Deactivate from a month onward")
        tips.attach(self.btn_pay, "Monthly income only: work out each month's amount from bi-weekly paychecks")
        tips.attach(self.btn_audit, "Compare this month to the GnuCash book")
        tips.attach(self.btn_expand, "Expand all sections")
        tips.attach(self.btn_collapse, "Collapse all sections")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._sync_buttons())
        self.tree.bind("<Double-1>", self._on_double)
        self.tree.bind("<Button-1>", self._on_click, add="+")
        self.tree.bind("<Return>", lambda e: self.edit())
        self.tree.bind("<F2>", self._inline_amount)
        self.tree.bind("<Motion>", self._hover, add="+")
        self.tree.bind("<Leave>", lambda e: self.cell_tip.hide(), add="+")
        self.tree.bind("<<TreeviewSelect>>", self._selection_tip, add="+")
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>", "<Configure>"):
            self.tree.bind(seq, lambda e: self._cancel_edit(), add="+")
        self.cell_tip = CellTip(self.tree, tips)
        self.tree.bind("<space>", lambda e: self.toggle_status())
        # A plain "n" binding also matches Ctrl+N; let that reach the app's Add shortcut.
        self.tree.bind("n", lambda e: None if e.state & CONTROL_MASK else self.notes())
        self.tree.bind("<Delete>", lambda e: self.delete())
        # The Treeview's own Left/Right would also collapse/expand the selected section.
        self.tree.bind("<Alt-Left>", lambda e: self.host._month_step(-1))
        self.tree.bind("<Alt-Right>", lambda e: self.host._month_step(1))
        self.tree.bind("<<TreeviewOpen>>", lambda e: self._remember_section(True), add="+")
        self.tree.bind("<<TreeviewClose>>", lambda e: self._remember_section(False), add="+")
        self._sync_buttons()
        self._fill_months()

    def _fill_months(self) -> None:
        month = self.host.selected_month
        if not month:
            return
        values = surrounding_months(month, 12)
        self.month_combo["values"] = values
        self.month_var.set(month)
        prev_ok, next_ok = step_buttons_enabled(month)
        self.btn_prev.state(["!disabled"] if prev_ok else ["disabled"])
        self.btn_next.state(["!disabled"] if next_ok else ["disabled"])

    def _step(self, delta: int) -> None:
        if not self.host.selected_month:
            return
        try:
            nxt = add_months(self.host.selected_month, delta)
        except ValidationError:
            return
        self._set_month(nxt)

    def _set_month(self, month: str) -> None:
        try:
            month = parse_month(month)
        except ValidationError:
            return
        self.host.selected_month = month
        self.host.prefs["last_viewed_month"] = month
        from budgetbuddy.prefs import save_prefs

        save_prefs(self.host.prefs)
        self._fill_months()
        self.refresh()

    def refresh(self) -> None:
        tree = self.tree
        open_state = sections_with(self.host.prefs.get("sections_open"), {})
        self._cancel_edit()
        if hasattr(self, "cell_tip"):
            self.cell_tip.hide()
        tree.delete(*tree.get_children())
        self._entity_ids.clear()
        self._row_info.clear()
        if hasattr(self, "audit"):
            self.audit.data_changed(self.host.selected_month)
        if not self.host.selected_month:
            self._show_empty_hint(False)
            return
        snap = load(self.host.store)
        data = build_month(snap, self.host.selected_month)
        totals = data.totals
        self.totals_var.set(
            f"Checking {format_money(totals.checking)}   "
            f"Income {format_money(totals.income)}   "
            f"Expenses {format_money(totals.expenses)}   "
            f"Paid {format_money(totals.paid)}   "
            f"Due {format_money(totals.due)}   "
            f"Left over {format_money(totals.left_over)}   "
            f"End checking {format_money(totals.end_checking)}"
        )
        pal = self.host.appearance.palette()
        tree.tag_configure("due", background=pal["due"])
        for key in SECTIONS:
            rows = data.rows[key]
            if not rows:
                continue
            total = totals.sections[key]
            iid = tree.insert(
                "",
                "end",
                iid=key,
                text="",
                values=(SECTION_TITLES[key], format_money(total), "", "", "", "", ""),
                open=open_state.get(key, True),
            )
            for row in rows:
                name = row.entity.name
                if row.overlap:
                    name = "⚠ " + name
                amt = "" if row.amount_cents is None else format_money(row.amount_cents)
                if row.entity.kind == "card" and row.amount_cents is not None:
                    stored = self.host.store.amount_in_effect(row.entity.id, self.host.selected_month)
                    if stored is not None:  # amount_cents: capped at what the card owes
                        amt = f"{format_money(row.amount_cents)} (edited)"
                child = tree.insert(
                    iid,
                    "end",
                    values=(
                        name,
                        amt,
                        row.pay_label,
                        "" if row.day is None else str(row.day),
                        row.status,
                        row.detail,
                        row.notes_glyph,
                    ),
                    tags=("due",) if row.status == "● Due" else (),
                )
                self._entity_ids[child] = row.entity.id
                self._row_info[child] = (
                    self._notes_text(snap, row.entity),
                    ("Same name, shown this month: " + "; ".join(row.overlap_with)) if row.overlap_with else "",
                )
        self._fit_columns()
        self._show_empty_hint(not tree.get_children())
        self._sync_buttons()
        if getattr(self.host, "proj_pane", None):
            self.host.proj_pane.refresh()

    def _show_empty_hint(self, empty: bool) -> None:
        month = self.host.selected_month
        target = nearest_month_with_items(load(self.host.store), month) if empty and month else None
        self._items_month = target
        if target is None:
            self.empty_hint.place_forget()
            return
        when = "start" if target > month else "end"
        self.empty_msg.configure(text=f"Nothing in {month}. Your items {when} in {target}.")
        self.empty_go.configure(text=f"Go to {target}")
        self.empty_hint.place(relx=0.5, rely=0.35, anchor="center")

    def _go_to_items(self) -> None:
        if self._items_month:
            self._set_month(self._items_month)

    def _fit_columns(self) -> None:
        from tkinter import font as tkfont

        tree = self.tree
        style = ttk.Style(tree)

        def font_of(style_name: str) -> tkfont.Font:
            spec = style.lookup(style_name, "font") or "TkDefaultFont"
            try:
                return tkfont.nametofont(spec)
            except tk.TclError:
                return tkfont.Font(root=tree, font=spec)

        measure = font_of("Treeview").measure
        measure_head = font_of("Treeview.Heading").measure
        caps = {
            "name": 240,
            "amount": 130,
            "pay": 140,
            "day": 48,
            "status": 88,
            "detail": 320,
            "notes": 56,
        }
        mins = {
            "name": 120,
            "amount": 110,
            "pay": 80,
            "day": 40,
            "status": 64,
            "detail": 80,
            "notes": 52,
        }

        def walk(parent: str = ""):
            for iid in tree.get_children(parent):
                yield iid
                yield from walk(iid)

        for key in tree["columns"]:
            values = [str(tree.set(iid, key)) for iid in walk()]
            width = max(mins.get(key, 70), max((measure(v) for v in values), default=0) + 24)
            width = min(caps.get(key, 240), width)
            # Never clip the heading itself.
            width = max(width, measure_head(str(tree.heading(key, "text"))) + 24)
            tree.column(key, width=width, minwidth=mins.get(key, 48), stretch=False)
        tree.column("#0", width=24, stretch=False)

    def _selected_entity_id(self) -> int | None:
        sel = self.tree.selection()
        if not sel:
            return None
        return self._entity_ids.get(sel[0])

    def _sync_buttons(self) -> None:
        on = self._selected_entity_id() is not None
        state = ["!disabled"] if on else ["disabled"]
        for btn in (self.btn_edit, self.btn_del, self.btn_deact):
            btn.state(state)
        eid = self._selected_entity_id()
        pay_ok = eid is not None and can_calculate(attach_kinds(load(self.host.store), self.host.store.entity(eid)))
        self.btn_pay.state(["!disabled"] if pay_ok else ["disabled"])

    def _undoable(self):
        """Context manager: one undo step if the block changes data (§5.2)."""
        return self.host.undo.action(self.host.store.conn)

    def add(self) -> None:
        tid = pick_type(self.host.root, self.host.store, self.host.appearance)
        if tid is None:
            return
        with self._undoable():
            entity_dialog(
                self.host.root,
                self.host.store,
                self.host.appearance,
                month=self.host.selected_month,
                type_id=tid,
                on_save=self.refresh,
            )

    def edit(self, _event=None):
        eid = self._selected_entity_id()
        if eid is None:
            return "break"
        ent = self.host.store.entity(eid)
        with self._undoable():
            entity_dialog(
                self.host.root,
                self.host.store,
                self.host.appearance,
                month=self.host.selected_month,
                entity=ent,
                on_save=self.refresh,
            )
        return "break"

    def delete(self, _event=None):
        eid = self._selected_entity_id()
        if eid is None:
            return "break"
        ent = self.host.store.entity(eid)
        deps = self.host.store.dependents(eid)
        if deps and ent.kind in ("checking", "card"):
            # §4.0: it can't be deleted while used; offer to deactivate instead.
            if messagebox.askyesno(
                "Delete",
                f"{ent.name} can't be deleted while it's used by: "
                + ", ".join(d.name for d in deps)
                + ".\n\nDeactivate it instead (stop it from a month on)?",
                parent=self.host.root,
            ):
                self.deactivate()
            return "break"
        msg = f"Delete {ent.name}? It's removed from every month. To stop it from now on, use Deactivate."
        if deps:
            msg += "\n\nStill used by: " + ", ".join(d.name for d in deps)
        if not messagebox.askokcancel("Delete", msg, parent=self.host.root):
            return "break"
        try:
            with self._undoable():
                self.host.store.delete_entity(eid)
        except ValidationError as exc:
            messagebox.showerror("BudgetBuddy", str(exc), parent=self.host.root)
            return "break"
        self.refresh()
        return "break"

    def deactivate(self) -> None:
        eid = self._selected_entity_id()
        if eid is None:
            return
        ent = self.host.store.entity(eid)
        with self._undoable():
            deactivate_dialog(
                self.host.root,
                self.host.store,
                ent,
                self.host.selected_month,
                self.host.appearance,
                self.refresh,
            )

    def paychecks(self) -> None:
        eid = self._selected_entity_id()
        if eid is None:
            return
        ent = attach_kinds(load(self.host.store), self.host.store.entity(eid))
        if not can_calculate(ent):
            return
        def done() -> None:
            self.refresh()
            # Keep a row of the series selected so it can be run again.
            month = self.host.selected_month
            base = paychecks.base_name(self.host.store, ent)
            seg = next((e for e in paychecks.segments(self.host.store, base) if e.is_in_range(month)), None)
            if seg is not None:
                self._select_entity(seg.id)

        with self._undoable():
            paycheck_dialog(
                self.host.root, self.host.store, ent, self.host.selected_month, self.host.appearance, done
            )

    def notes(self, _event=None):
        eid = self._selected_entity_id()
        if eid is None:
            return "break"
        ent = self.host.store.entity(eid)
        with self._undoable():
            notes_dialog(
                self.host.root,
                self.host.store,
                ent,
                self.host.selected_month,
                self.host.appearance,
                self.refresh,
            )
        return "break"

    def toggle_status(self, _event=None):
        eid = self._selected_entity_id()
        if eid is None:
            return "break"
        with self._undoable():
            changed = self.host.store.toggle_paid(eid, self.host.selected_month)
        if changed:
            self.refresh()
        return "break"

    def expand_all(self) -> None:
        self._set_sections_open(True)

    def collapse_all(self) -> None:
        self._set_sections_open(False)

    def _set_sections_open(self, is_open: bool) -> None:
        shown = self.tree.get_children()
        for iid in shown:
            self.tree.item(iid, open=is_open)
        self._save_sections({iid: is_open for iid in shown})

    def _remember_section(self, is_open: bool) -> None:
        # <<TreeviewOpen>> / <<TreeviewClose>> act on the focus item.
        iid = self.tree.focus()
        if iid in SECTIONS:
            self._save_sections({iid: is_open})

    def _save_sections(self, changes: dict[str, bool]) -> None:
        from budgetbuddy.prefs import save_prefs

        prefs = self.host.prefs
        prefs["sections_open"] = sections_with(prefs.get("sections_open"), changes)
        save_prefs(prefs)

    def toggle_audit(self) -> None:
        """Collapse the audit panel if it is shown, else show it (Ctrl+Shift+A)."""
        if str(self.audit.frame) in self.split.panes():
            self._hide_audit()
        else:
            self._show_audit()

    def _on_double(self, event) -> str | None:
        if self.tree.identify_region(event.x, event.y) != "cell":
            return None
        col = self.tree.identify_column(event.x)
        row = self.tree.identify_row(event.y)
        if col in ("#5", "#7"):
            return "break"  # single-click cells; a double-click does nothing extra
        if row in self._entity_ids:
            self.tree.selection_set(row)
            self.host.root.after_idle(self.edit)  # double-click opens the Edit dialog
        return "break"

    def _on_click(self, event) -> None:
        col = self.tree.identify_column(event.x)
        row = self.tree.identify_row(event.y)
        if not row:
            return
        self.tree.selection_set(row)
        if col == "#5":
            self.host.root.after_idle(self.toggle_status)
        elif col == "#7":
            self.host.root.after_idle(self.notes)

    def _inline_amount(self, _event=None):
        sel = self.tree.selection()
        if sel and sel[0] in self._entity_ids:
            self.begin_edit(sel[0], "amount")
        return "break"

    # -- inline edit (§5.2) -------------------------------------------------

    def begin_edit(self, iid: str, key: str) -> bool:
        """Open the cell editor; False if that cell isn't inline-editable."""
        eid = self._entity_ids.get(iid)
        month = self.host.selected_month
        if eid is None or not month:
            return False
        store = self.host.store
        ent = store.entity(eid)
        if not inline.editable(ent, key):
            return False
        self._cancel_edit()
        self.cell_tip.hide()
        self.tree.selection_set(iid)
        self.tree.see(iid)
        self.tree.update_idletasks()
        col = f"#{MONTH_COLUMNS.index(key) + 1}"
        if not self.tree.bbox(iid, col):
            return False
        start = inline.start_editor(load(store), ent, key, month)
        choices = None if start.choices is None else [label for _i, label in start.choices]

        def commit(text: str) -> str | None:
            return self._commit_edit(eid, key, text)

        self._editor = CellEditor(
            self.tree, iid, col,
            text=start.text, hint=start.hint, choices=choices, editable_combo=start.editable_combo,
            palette=self.host.appearance.palette(),
            on_commit=commit, on_close=self._editor_closed,
        )
        return True

    def _commit_edit(self, eid: int, key: str, text: str) -> str | None:
        store, month = self.host.store, self.host.selected_month
        try:
            with self._undoable():
                result = inline.save(
                    store, eid, key, text, month,
                    lambda: ask_fork(self.host.root, month, self.host.appearance),
                )
        except ValidationError as exc:
            return str(exc)
        editor = self._editor
        if editor is not None:
            editor.close()
        if result.changed:
            self.refresh()
            self._select_entity(eid)
        if result.message:
            messagebox.showwarning("Same name", result.message, parent=self.host.root)
        return None

    def _editor_closed(self) -> None:
        self._editor = None
        if self.tree.winfo_exists():
            self.tree.focus_set()

    def _cancel_edit(self) -> None:
        editor = getattr(self, "_editor", None)
        if editor is not None and not editor.busy:
            editor.cancel()

    def _select_entity(self, eid: int) -> None:
        for iid, other in self._entity_ids.items():
            if other == eid:
                self.tree.selection_set(iid)
                self.tree.focus(iid)
                self.tree.see(iid)
                return

    # -- cell tooltips (§4.0c overlap ⚠, §5.2a notes) ------------------------

    def _notes_text(self, snap: BudgetData, ent: Entity) -> str:
        """Return the Notes tooltip: the first line of the Always and this-month notes."""
        lines = []
        if ent.notes and ent.notes.strip():
            lines.append("Always: " + ent.notes.strip().splitlines()[0])
        entry = month_entry(snap, ent.id, self.host.selected_month)
        if entry and entry.note and entry.note.strip():
            lines.append("This month: " + entry.note.strip().splitlines()[0])
        return "\n".join(lines)

    def _hover(self, event) -> None:
        row = self.tree.identify_row(event.y)
        col = self.tree.identify_column(event.x)
        notes, overlap = self._row_info.get(row, ("", ""))
        text = notes if col == "#7" else overlap if col == "#1" else ""
        if not text:
            self.cell_tip.hide()
            return
        self.cell_tip.schedule((row, col), text, event.x, event.y)

    def _selection_tip(self, _event=None) -> None:
        sel = self.tree.selection()
        if not sel or self._editor is not None:
            self.cell_tip.hide()
            return
        notes, overlap = self._row_info.get(sel[0], ("", ""))
        text = "\n".join(t for t in (notes, overlap) if t)
        box = self.tree.bbox(sel[0], "#7") if text else None
        if not box:
            self.cell_tip.hide()
            return
        x, y, _w, h = box
        self.cell_tip.schedule(("sel", sel[0]), text, x, y + h)

    def run_audit(self) -> None:
        """Audit the selected month; findings show in the panel below the table (§6.4)."""
        self._show_audit()
        self.audit.run()

    def _show_audit(self) -> None:
        if str(self.audit.frame) not in self.split.panes():
            self.split.add(self.audit.frame, weight=1)

    def _hide_audit(self, _event=None) -> None:
        if str(self.audit.frame) in self.split.panes():
            self.split.forget(self.audit.frame)

    def edit_entity(self, entity_id: int) -> None:
        """Select ``entity_id`` in the table (if shown) and open Edit."""
        for iid, eid in self._entity_ids.items():
            if eid == entity_id and self.tree.exists(iid):
                self.tree.selection_set(iid)
                self.tree.see(iid)
                self.edit()
                return
