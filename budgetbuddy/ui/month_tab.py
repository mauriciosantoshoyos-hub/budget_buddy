"""Month tab Treeview, totals, and row actions."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from budgetbuddy.errors import ValidationError
from budgetbuddy.model import Store
from budgetbuddy.money import format_money
from budgetbuddy.months import LAST_MONTH, FIRST_MONTH, add_months, parse_month, surrounding_months
from budgetbuddy.monthview import SECTION_TITLES, SECTIONS, build_month
from budgetbuddy.ui.entity_dialog import (
    deactivate_dialog,
    entity_dialog,
    notes_dialog,
    pick_type,
)


class MonthPane:
    def __init__(self, host) -> None:
        self.host = host
        self.tab = host.month_tab
        self._entity_ids: dict[str, int] = {}
        self._build()
        self.refresh()

    def _build(self) -> None:
        top = ttk.Frame(self.tab)
        top.pack(fill="x")
        ttk.Button(top, text="‹", width=3, command=lambda: self._step(-1)).pack(side="left")
        self.month_var = tk.StringVar(value=self.host.selected_month or "")
        self.month_combo = ttk.Combobox(top, textvariable=self.month_var, width=10, state="readonly")
        self.month_combo.pack(side="left", padx=4)
        self.month_combo.bind("<<ComboboxSelected>>", lambda e: self._set_month(self.month_var.get()))
        ttk.Button(top, text="›", width=3, command=lambda: self._step(1)).pack(side="left")
        self.totals_var = tk.StringVar(value="")
        ttk.Label(top, textvariable=self.totals_var).pack(side="left", padx=16)

        cols = ("name", "amount", "pay", "day", "status", "detail", "notes")
        self.tree = ttk.Treeview(self.tab, columns=cols, show="tree headings", selectmode="browse")
        self.tree.heading("name", text="Name")
        self.tree.heading("amount", text="Amount / Balance")
        self.tree.heading("pay", text="Pay from / to")
        self.tree.heading("day", text="Day")
        self.tree.heading("status", text="Status")
        self.tree.heading("detail", text="Detail")
        self.tree.heading("notes", text="Notes")
        self.tree.column("#0", width=24, stretch=False)
        scroll = ttk.Scrollbar(self.tab, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True, pady=8)
        scroll.pack(side="left", fill="y", pady=8)

        btns = ttk.Frame(self.tab)
        btns.pack(fill="x")
        self.btn_add = ttk.Button(btns, text="+ Add", command=self.add)
        self.btn_add.pack(side="left")
        self.btn_edit = ttk.Button(btns, text="Edit", command=self.edit)
        self.btn_edit.pack(side="left", padx=4)
        self.btn_del = ttk.Button(btns, text="Delete", command=self.delete)
        self.btn_del.pack(side="left")
        self.btn_deact = ttk.Button(btns, text="Deactivate…", command=self.deactivate)
        self.btn_deact.pack(side="left", padx=4)
        ttk.Button(btns, text="Run Audit", command=self.run_audit).pack(side="left", padx=8)
        ttk.Button(btns, text="Expand all", command=self.expand_all).pack(side="right")
        ttk.Button(btns, text="Collapse all", command=self.collapse_all).pack(side="right", padx=4)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._sync_buttons())
        self.tree.bind("<Double-1>", self._on_double)
        self.tree.bind("<Button-1>", self._on_click, add="+")
        self.tree.bind("<Return>", lambda e: self.edit())
        self.tree.bind("<F2>", lambda e: self._inline_amount())
        self.tree.bind("<space>", lambda e: self.toggle_status())
        self.tree.bind("n", lambda e: self.notes())
        self.tree.bind("<Delete>", lambda e: self.delete())
        self._sync_buttons()
        self._fill_months()

    def _fill_months(self) -> None:
        month = self.host.selected_month
        if not month:
            return
        values = surrounding_months(month, 12)
        self.month_combo["values"] = values
        self.month_var.set(month)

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
        open_state = {
            s: tree.item(s, "open") if tree.exists(s) else True for s in SECTIONS
        }
        tree.delete(*tree.get_children())
        self._entity_ids.clear()
        if not self.host.selected_month:
            return
        data = build_month(self.host.store, self.host.selected_month)
        totals = data["totals"]
        self.totals_var.set(
            f"Income {format_money(totals['income'])}   "
            f"Expenses {format_money(totals['expenses'])}   "
            f"Paid {format_money(totals['paid'])}   "
            f"Due {format_money(totals['due'])}   "
            f"Left over {format_money(totals['left_over'])}"
        )
        pal = self.host.appearance.palette()
        tree.tag_configure("due", background=pal["due"])
        for key in SECTIONS:
            rows = data["rows"][key]
            if not rows:
                continue
            total = totals.get(key, 0)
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
                    if stored is not None:
                        amt = f"{format_money(stored)} (edited)"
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
        self._sync_buttons()
        if getattr(self.host, "proj_pane", None):
            self.host.proj_pane.refresh()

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

    def add(self) -> None:
        tid = pick_type(self.host.root, self.host.store)
        if tid is None:
            return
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
        if not messagebox.askokcancel(
            "Delete",
            "Removes it from every month. To stop it from now on, use Deactivate.",
            parent=self.host.root,
        ):
            return "break"
        snap = self.host.store.snapshot_entity(eid)
        try:
            self.host.store.delete_entity(eid)
        except ValidationError as exc:
            messagebox.showerror("BudgetBuddy", str(exc), parent=self.host.root)
            return "break"
        self.host.undo.push(lambda: self.host.store.restore_snapshot(snap))
        self.refresh()
        return "break"

    def deactivate(self) -> None:
        eid = self._selected_entity_id()
        if eid is None:
            return
        ent = self.host.store.entity(eid)
        deactivate_dialog(
            self.host.root,
            self.host.store,
            ent,
            self.host.selected_month,
            self.host.appearance,
            self.refresh,
        )

    def notes(self, _event=None):
        eid = self._selected_entity_id()
        if eid is None:
            return "break"
        ent = self.host.store.entity(eid)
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
        ent = self.host.store.entity(eid)
        month = self.host.selected_month
        from budgetbuddy.monthview import attach_kinds, is_bill, is_card_charge, amount_for

        attach_kinds(self.host.store, ent)

        if is_card_charge(ent) or not is_bill(ent):
            return "break"
        amt = amount_for(self.host.store, ent, month)
        if amt == 0:
            return "break"
        row = self.host.store.conn.execute(
            "SELECT paid, note FROM month_entries WHERE entity_id = ? AND month = ?",
            (eid, month),
        ).fetchone()
        paid = 0 if row is None or row["paid"] in (None, 0) else 1
        new = 0 if paid == 1 else 1
        note = row["note"] if row else None
        self.host.store.conn.execute(
            """INSERT INTO month_entries (entity_id, month, paid, note)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(entity_id, month) DO UPDATE SET paid = excluded.paid""",
            (eid, month, new, note),
        )
        self.host.store.conn.commit()
        self.refresh()
        return "break"

    def expand_all(self) -> None:
        for iid in self.tree.get_children():
            self.tree.item(iid, open=True)

    def collapse_all(self) -> None:
        for iid in self.tree.get_children():
            self.tree.item(iid, open=False)

    def _on_double(self, event) -> str | None:
        col = self.tree.identify_column(event.x)
        if col in ("#5", "#7"):
            return "break"
        return None

    def _on_click(self, event) -> None:
        col = self.tree.identify_column(event.x)
        row = self.tree.identify_row(event.y)
        if not row:
            return
        self.tree.selection_set(row)
        if col == "#5":
            self.toggle_status()
        elif col == "#7":
            self.notes()

    def _inline_amount(self, _event=None):
        return "break"

    def run_audit(self) -> None:
        from tkinter import messagebox

        from budgetbuddy.audit import run_audit
        from budgetbuddy.errors import BookError
        from budgetbuddy.gnucash import Book

        path = self.host.store.settings().get("gnucash_book") or ""
        book = None
        if path:
            try:
                book = Book(path)
            except BookError as exc:
                messagebox.showerror("BudgetBuddy", str(exc), parent=self.host.root)
                return
        try:
            findings = run_audit(self.host.store, self.host.selected_month, book)
        finally:
            if book is not None:
                book.close()
        if not findings:
            messagebox.showinfo("BudgetBuddy", "No findings.", parent=self.host.root)
            return
        messagebox.showinfo(
            "BudgetBuddy",
            "\n".join(f"{f.finding_type}: {f.message}" for f in findings),
            parent=self.host.root,
        )
