"""Add/Edit entity, notes, deactivate, fork question."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Callable

from budgetbuddy.errors import ValidationError
from budgetbuddy.model import Entity, Store
from budgetbuddy.money import format_money
from budgetbuddy.ui.dialogs import bind_dialog_keys


def ask_fork(parent: tk.Misc, month: str) -> str | None:
    """Return 'everywhere', 'from', or None if cancelled."""
    result: dict[str, str | None] = {"choice": None}
    win = tk.Toplevel(parent)
    win.title("Past months")
    win.transient(parent)  # type: ignore[arg-type]
    win.grab_set()
    frm = ttk.Frame(win, padding=12)
    frm.pack(fill="both", expand=True)
    ttk.Label(
        frm,
        text=f"Apply this change everywhere, or from {month} on?",
        wraplength=360,
    ).pack(anchor="w", pady=(0, 8))

    def everywhere() -> None:
        result["choice"] = "everywhere"
        win.destroy()

    def from_on() -> None:
        result["choice"] = "from"
        win.destroy()

    def cancel() -> None:
        result["choice"] = None
        win.destroy()

    btns = ttk.Frame(frm)
    btns.pack(fill="x")
    ttk.Button(btns, text="Everywhere", command=everywhere).pack(side="left")
    ttk.Button(btns, text=f"From {month} on", command=from_on).pack(side="left", padx=6)
    ttk.Button(btns, text="Cancel", command=cancel).pack(side="right")
    bind_dialog_keys(win, everywhere, cancel)
    parent.wait_window(win)
    return result["choice"]


def notes_dialog(parent: tk.Misc, store: Store, entity: Entity, month: str, appearance, on_save: Callable[[], None]) -> None:
    win = tk.Toplevel(parent)
    win.title("Notes")
    appearance.style_widget(win)
    win.transient(parent)  # type: ignore[arg-type]
    win.grab_set()
    frm = ttk.Frame(win, padding=12)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text="This month").pack(anchor="w")
    this = tk.Text(frm, height=4, width=48)
    this.pack(fill="x")
    appearance.style_widget(this)
    ttk.Label(frm, text="Always").pack(anchor="w", pady=(8, 0))
    always = tk.Text(frm, height=4, width=48)
    always.pack(fill="x")
    appearance.style_widget(always)
    row = store.conn.execute(
        "SELECT note FROM month_entries WHERE entity_id = ? AND month = ?",
        (entity.id, month),
    ).fetchone()
    if row and row["note"]:
        this.insert("1.0", row["note"])
    if entity.notes:
        always.insert("1.0", entity.notes)

    def save() -> None:
        this_txt = this.get("1.0", "end").rstrip("\n")
        always_txt = always.get("1.0", "end").rstrip("\n")
        paid_row = store.conn.execute(
            "SELECT paid FROM month_entries WHERE entity_id = ? AND month = ?",
            (entity.id, month),
        ).fetchone()
        paid = paid_row["paid"] if paid_row else None
        if this_txt:
            if paid is None and entity.kind in ("loan", "card"):
                paid = 0
            if paid is None and entity.kind == "expense":
                paid = 0 if entity.extra.get("pay_from_kind") == "checking" else None
            store.conn.execute(
                """INSERT INTO month_entries (entity_id, month, paid, note)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(entity_id, month) DO UPDATE SET note = excluded.note""",
                (entity.id, month, paid if paid_row else paid, this_txt or None),
            )
        else:
            store.conn.execute(
                """UPDATE month_entries SET note = NULL WHERE entity_id = ? AND month = ?""",
                (entity.id, month),
            )
        store.conn.execute(
            "UPDATE entities SET notes = ? WHERE id = ?",
            (always_txt or None, entity.id),
        )
        store.conn.commit()
        on_save()
        win.destroy()

    btns = ttk.Frame(frm)
    btns.pack(fill="x", pady=8)
    ttk.Button(btns, text="Cancel", command=win.destroy).pack(side="right")
    ttk.Button(btns, text="Save", command=save).pack(side="right", padx=8)
    bind_dialog_keys(win, save, win.destroy)
    this.focus_set()
    parent.wait_window(win)


def deactivate_dialog(parent: tk.Misc, store: Store, entity: Entity, month: str, appearance, on_save: Callable[[], None]) -> None:
    win = tk.Toplevel(parent)
    win.title("Deactivate")
    appearance.style_widget(win)
    win.transient(parent)  # type: ignore[arg-type]
    win.grab_set()
    frm = ttk.Frame(win, padding=12)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text="End month").pack(anchor="w")
    var = tk.StringVar(value=month)
    ttk.Entry(frm, textvariable=var).pack(fill="x")
    warn = ttk.Label(frm, text="", wraplength=360)
    warn.pack(anchor="w", pady=6)
    if entity.kind in ("checking", "card"):
        deps = [d for d in store.dependents(entity.id) if d.end_month is None or d.end_month > month]
        if deps:
            warn.configure(text="Still used by: " + ", ".join(d.name for d in deps))

    def save() -> None:
        try:
            store.update_entity(
                entity.id,
                {
                    "type_id": entity.type_id,
                    "name": entity.name,
                    "start_month": entity.start_month,
                    "end_month": var.get().strip(),
                    "balance": entity.balance,
                    "balance_as_of": entity.balance_as_of,
                    "apr": entity.apr,
                    "due_day": entity.due_day,
                    "pay_from": entity.pay_from,
                    "deposit_to": entity.deposit_to,
                    "deposit_day": entity.deposit_day,
                    "due_month": entity.due_month,
                    "deposit_month": entity.deposit_month,
                    "category": entity.category,
                    "card_limit": entity.card_limit,
                    "target_month": entity.target_month,
                    "notes": entity.notes,
                    "gnucash_account": entity.gnucash_account,
                },
                selected_month=month,
            )
            on_save()
            win.destroy()
        except ValidationError as exc:
            warn.configure(text=str(exc))

    btns = ttk.Frame(frm)
    btns.pack(fill="x")
    ttk.Button(btns, text="Cancel", command=win.destroy).pack(side="right")
    ttk.Button(btns, text="Save", command=save).pack(side="right", padx=8)
    bind_dialog_keys(win, save, win.destroy)
    parent.wait_window(win)


def _accounts(store: Store, kinds: tuple[str, ...], at: str) -> list[tuple[int, str]]:
    out = []
    for ent in store.entities():
        if ent.kind in kinds and ent.is_in_range(at):
            out.append((ent.id, ent.name))
    return out


def entity_dialog(
    parent: tk.Misc,
    store: Store,
    appearance,
    *,
    month: str,
    entity: Entity | None = None,
    type_id: int | None = None,
    on_save: Callable[[], None],
) -> None:
    type_row = store.type_by_id(type_id or (entity.type_id if entity else 0))
    win = tk.Toplevel(parent)
    win.title("Edit" if entity else "Add")
    appearance.style_widget(win)
    win.transient(parent)  # type: ignore[arg-type]
    win.grab_set()
    canvas = tk.Canvas(win, highlightthickness=0)
    scroll = ttk.Scrollbar(win, orient="vertical", command=canvas.yview)
    frm = ttk.Frame(canvas, padding=12)
    frm.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
    canvas.create_window((0, 0), window=frm, anchor="nw")
    canvas.configure(yscrollcommand=scroll.set)
    canvas.pack(side="left", fill="both", expand=True)
    scroll.pack(side="right", fill="y")
    appearance.style_widget(canvas)

    vars: dict[str, tk.StringVar] = {}

    def field(label: str, key: str, value: str = "") -> tk.StringVar:
        ttk.Label(frm, text=label).pack(anchor="w")
        var = tk.StringVar(value=value)
        ttk.Entry(frm, textvariable=var).pack(fill="x", pady=(0, 6))
        vars[key] = var
        return var

    field("Name", "name", entity.name if entity else "")
    field("Start month", "start_month", entity.start_month if entity else month)
    field("End month", "end_month", entity.end_month if entity and entity.end_month else "")
    kind = type_row.kind
    if kind in ("checking", "loan", "card"):
        bal = "" if not entity or entity.balance is None else format_money(entity.balance).replace("$", "")
        field("Balance", "balance", bal)
        field("Balance as of", "balance_as_of", entity.balance_as_of if entity and entity.balance_as_of else month)
    if kind in ("loan", "card"):
        field("APR", "apr", entity.apr if entity and entity.apr else "")
        field("Due day", "due_day", str(entity.due_day) if entity and entity.due_day else "")
        pay_opts = _accounts(store, ("checking",), entity.start_month if entity else month)
        ttk.Label(frm, text="Pay from").pack(anchor="w")
        pay_var = tk.StringVar()
        names = [n for _, n in pay_opts]
        ids = {n: i for i, n in pay_opts}
        cb = ttk.Combobox(frm, textvariable=pay_var, values=names, state="readonly")
        cb.pack(fill="x", pady=(0, 6))
        if entity and entity.pay_from:
            pay_var.set(next((n for i, n in pay_opts if i == entity.pay_from), ""))
        vars["pay_from_name"] = pay_var
        if kind == "loan":
            amt = store.amount_in_effect(entity.id, month) if entity else None
            field("Payment", "amount", "" if amt is None else format_money(amt).replace("$", ""))
            field("Finish by", "target_month", entity.target_month if entity and entity.target_month else "")
        else:
            amt = store.amount_in_effect(entity.id, month) if entity else None
            field("Payment (blank = auto)", "amount", "" if amt is None else format_money(amt).replace("$", ""))
            lim = "" if not entity or entity.card_limit is None else format_money(entity.card_limit).replace("$", "")
            field("Limit", "card_limit", lim)
    if kind == "expense":
        amt = store.amount_in_effect(entity.id, month) if entity else None
        field("Amount", "amount", "" if amt is None else format_money(amt).replace("$", ""))
        field("Due day", "due_day", str(entity.due_day) if entity and entity.due_day else "")
        if type_row.frequency == "yearly":
            field("Due month", "due_month", str(entity.due_month) if entity and entity.due_month else "")
        pay_opts = _accounts(store, ("checking", "card"), entity.start_month if entity else month)
        ttk.Label(frm, text="Pay from").pack(anchor="w")
        pay_var = tk.StringVar()
        names = [n for _, n in pay_opts]
        ids = {n: i for i, n in pay_opts}
        ttk.Combobox(frm, textvariable=pay_var, values=names, state="readonly").pack(fill="x", pady=(0, 6))
        if entity and entity.pay_from:
            pay_var.set(next((n for i, n in pay_opts if i == entity.pay_from), ""))
        vars["pay_from_name"] = pay_var
        cats = store.categories()
        ttk.Label(frm, text="Category").pack(anchor="w")
        cat = tk.StringVar(value=entity.category if entity and entity.category else "")
        ttk.Combobox(frm, textvariable=cat, values=cats).pack(fill="x", pady=(0, 6))
        vars["category"] = cat
    if kind == "income":
        amt = store.amount_in_effect(entity.id, month) if entity else None
        field("Amount", "amount", "" if amt is None else format_money(amt).replace("$", ""))
        field("Deposit day", "deposit_day", str(entity.deposit_day) if entity and entity.deposit_day else "")
        if type_row.frequency == "yearly":
            field("Deposit month", "deposit_month", str(entity.deposit_month) if entity and entity.deposit_month else "")
        dep_opts = _accounts(store, ("checking",), entity.start_month if entity else month)
        ttk.Label(frm, text="Deposit to").pack(anchor="w")
        dep_var = tk.StringVar()
        names = [n for _, n in dep_opts]
        ids = {n: i for i, n in dep_opts}
        ttk.Combobox(frm, textvariable=dep_var, values=names, state="readonly").pack(fill="x", pady=(0, 6))
        if entity and entity.deposit_to:
            dep_var.set(next((n for i, n in dep_opts if i == entity.deposit_to), ""))
        vars["deposit_to_name"] = dep_var
    err = ttk.Label(frm, text="", wraplength=360)
    err.pack(anchor="w")

    def collected() -> dict[str, Any]:
        data: dict[str, Any] = {
            "type_id": type_row.id,
            "name": vars["name"].get(),
            "start_month": vars["start_month"].get().strip(),
            "end_month": vars["end_month"].get().strip() or None,
        }
        for key in (
            "balance",
            "balance_as_of",
            "apr",
            "due_day",
            "amount",
            "target_month",
            "card_limit",
            "due_month",
            "deposit_day",
            "deposit_month",
            "category",
        ):
            if key in vars:
                data[key] = vars[key].get()
        if "pay_from_name" in vars:
            name = vars["pay_from_name"].get()
            opts = _accounts(
                store,
                ("checking", "card") if kind == "expense" else ("checking",),
                data["start_month"] or month,
            )
            match = next((i for i, n in opts if n == name), None)
            data["pay_from"] = match
        if "deposit_to_name" in vars:
            name = vars["deposit_to_name"].get()
            opts = _accounts(store, ("checking",), data["start_month"] or month)
            match = next((i for i, n in opts if n == name), None)
            data["deposit_to"] = match
        return data

    def save() -> None:
        try:
            data = collected()
            if entity is None:
                store.add_entity(data)
            else:
                store.update_entity(entity.id, data, selected_month=month)
            on_save()
            win.destroy()
        except ValidationError as exc:
            err.configure(text=str(exc))

    btns = ttk.Frame(frm)
    btns.pack(fill="x", pady=8)
    ttk.Button(btns, text="Cancel", command=win.destroy).pack(side="right")
    ttk.Button(btns, text="Save", command=save).pack(side="right", padx=8)
    bind_dialog_keys(win, save, win.destroy)
    parent.wait_window(win)


def pick_type(parent: tk.Misc, store: Store) -> int | None:
    result: dict[str, int | None] = {"id": None}
    win = tk.Toplevel(parent)
    win.title("Add")
    win.transient(parent)  # type: ignore[arg-type]
    win.grab_set()
    frm = ttk.Frame(win, padding=12)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text="Type").pack(anchor="w")
    names = [(t.id, t.name) for t in store.types()]
    var = tk.StringVar(value=names[0][1] if names else "")
    ttk.Combobox(frm, textvariable=var, values=[n for _, n in names], state="readonly").pack(fill="x")

    def save() -> None:
        match = next((i for i, n in names if n == var.get()), None)
        result["id"] = match
        win.destroy()

    btns = ttk.Frame(frm)
    btns.pack(fill="x", pady=8)
    ttk.Button(btns, text="Cancel", command=win.destroy).pack(side="right")
    ttk.Button(btns, text="Next", command=save).pack(side="right", padx=8)
    bind_dialog_keys(win, save, win.destroy)
    parent.wait_window(win)
    return result["id"]
