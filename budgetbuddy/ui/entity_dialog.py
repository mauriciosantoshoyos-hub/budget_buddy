"""Add/Edit entity, Notes, Deactivate, type picker and the past-months question."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox, ttk
from typing import Any

from budgetbuddy.errors import BookError, ValidationError
from budgetbuddy.model import Entity, Store, overlap_warning
from budgetbuddy.money import format_money, parse_money
from budgetbuddy.months import parse_month
from budgetbuddy.ui.dialogs import (
    attach_dialog_tips,
    bind_dialog_keys,
    dialog_shell,
    fit_dialog,
    text_with_scroll,
    wait_modal,
)

KIND_LABELS = {
    "checking": "Checking account",
    "loan": "Loan",
    "card": "Credit card",
    "expense": "Expense",
    "income": "Income",
}


def _plain_money(cents: int | None) -> str:
    """Money for an editable field: no ``$``, keeps separators parse_money accepts."""
    if cents is None:
        return ""
    return format_money(cents).replace("$", "")


def _bordered_text(parent: tk.Misc, appearance, height: int, width: int = 48) -> tuple[ttk.Frame, tk.Text]:
    holder, widget = text_with_scroll(parent, height=height, width=width, wrap="none")
    appearance.style_widget(widget)

    def paint(_colors=None) -> None:
        pal = appearance.palette()
        widget.configure(
            relief="solid",
            borderwidth=1,
            highlightthickness=1,
            highlightbackground=pal["border"],
            highlightcolor=pal["accent"],
            padx=6,
            pady=4,
        )

    widget._tkui_repaint = paint  # type: ignore[attr-defined]
    paint()
    return holder, widget


def _buttons(row: ttk.Frame, primary: tuple[str, Callable[[], None]], cancel: Callable[[], None], extra=()):
    """Right-aligned Cancel + primary button; ``extra`` buttons go on the left."""
    out = []
    for text, cmd in extra:
        b = ttk.Button(row, text=text, command=cmd)
        b.pack(side="left", padx=(0, 6))
        out.append(b)
    btn_cancel = ttk.Button(row, text="Cancel", command=cancel)
    btn_cancel.pack(side="right")
    btn_main = ttk.Button(row, text=primary[0], command=primary[1], style="Accent.TButton")
    btn_main.pack(side="right", padx=(0, 8))
    return btn_main, btn_cancel, out


def _error_label(parent: tk.Misc, appearance=None) -> ttk.Label:
    return ttk.Label(parent, text="", wraplength=420, justify="left", style="Danger.TLabel")


def ask_fork(parent: tk.Misc, month: str, appearance=None) -> str | None:
    """Past-months question (§4.0c). Returns 'everywhere', 'from', or None if cancelled."""
    result: dict[str, str | None] = {"choice": None}
    win = tk.Toplevel(parent)
    win.title("Past months")
    win.transient(parent)  # type: ignore[arg-type]
    if appearance is not None:
        appearance.style_widget(win)
    body, row = dialog_shell(win, appearance)
    ttk.Label(
        body,
        text=(
            "This change affects how earlier months look.\n\n"
            f"Apply it everywhere (every month, past ones included), or only from {month} on "
            "(earlier months keep the old setup)?"
        ),
        wraplength=420,
        justify="left",
    ).pack(anchor="w")

    def choose(value: str | None) -> None:
        result["choice"] = value
        win.destroy()

    btn_from, btn_cancel, extra = _buttons(
        row, (f"From {month} on", lambda: choose("from")), lambda: choose(None),
        extra=(("Everywhere", lambda: choose("everywhere")),),
    )
    attach_dialog_tips(
        win,
        [
            (extra[0], "Apply this change to every month, past ones included."),
            (btn_from, f"Keep earlier months as they were; apply from {month} on (Ctrl+Enter)."),
            (btn_cancel, "Don't save the change (Escape)."),
        ],
    )
    bind_dialog_keys(win, lambda: choose("from"), lambda: choose(None))
    fit_dialog(win, body, min_width=460)
    btn_from.focus_set()
    wait_modal(parent, win)
    return result["choice"]


def notes_dialog(parent: tk.Misc, store: Store, entity: Entity, month: str, appearance, on_save: Callable[[], None]) -> None:
    win = tk.Toplevel(parent)
    win.title(f"Notes — {entity.name}")
    appearance.style_widget(win)
    win.transient(parent)  # type: ignore[arg-type]
    win.columnconfigure(0, weight=1)
    win.rowconfigure(0, weight=1)
    frm = ttk.Frame(win, padding=14)
    frm.grid(row=0, column=0, sticky="nsew")
    frm.columnconfigure(0, weight=1)
    frm.rowconfigure(1, weight=1)
    frm.rowconfigure(3, weight=1)
    ttk.Label(frm, text=f"This month ({month}) — e.g. confirmation number, date paid").grid(row=0, column=0, sticky="w")
    this_hold, this = _bordered_text(frm, appearance, 6)
    this_hold.grid(row=1, column=0, sticky="nsew", pady=(2, 10))
    ttk.Label(frm, text="Always — shown in every month").grid(row=2, column=0, sticky="w")
    always_hold, always = _bordered_text(frm, appearance, 6)
    always_hold.grid(row=3, column=0, sticky="nsew", pady=(2, 0))
    row = store.conn.execute(
        "SELECT note FROM month_entries WHERE entity_id = ? AND month = ?",
        (entity.id, month),
    ).fetchone()
    if row and row["note"]:
        this.insert("1.0", row["note"])
    if entity.notes:
        always.insert("1.0", entity.notes)

    def save() -> None:
        store.save_notes(
            entity.id,
            month,
            this.get("1.0", "end").rstrip("\n"),
            always.get("1.0", "end").rstrip("\n"),
        )
        on_save()
        win.destroy()

    ttk.Separator(win).grid(row=1, column=0, sticky="ew")
    btns = ttk.Frame(win, padding=(14, 10))
    btns.grid(row=2, column=0, sticky="ew")
    btn_save, btn_cancel, _ = _buttons(btns, ("Save", save), win.destroy)
    attach_dialog_tips(
        win,
        [
            (btn_save, "Save both notes (Ctrl+Enter)."),
            (btn_cancel, "Discard changes (Escape)."),
        ],
    )
    bind_dialog_keys(win, save, win.destroy)
    win.update_idletasks()
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    win.geometry(f"{min(560, sw - 40)}x{min(460, sh - 80)}")
    win.minsize(min(360, sw - 40), min(300, sh - 80))
    this.focus_set()
    wait_modal(parent, win)


def deactivate_dialog(parent: tk.Misc, store: Store, entity: Entity, month: str, appearance, on_save: Callable[[], None]) -> None:
    win = tk.Toplevel(parent)
    win.title(f"Deactivate — {entity.name}")
    appearance.style_widget(win)
    win.transient(parent)  # type: ignore[arg-type]
    body, row = dialog_shell(win, appearance)
    ttk.Label(
        body,
        text=f"{entity.name} stops after the end month. Earlier months keep it.",
        wraplength=420,
        justify="left",
    ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
    ttk.Label(body, text="End month (YYYY-MM)").grid(row=1, column=0, sticky="w", padx=(0, 10))
    var = tk.StringVar(value=month)
    entry = ttk.Entry(body, textvariable=var, width=12)
    entry.grid(row=1, column=1, sticky="w")
    warn = _error_label(body, appearance)
    warn.grid(row=2, column=0, columnspan=2, sticky="w", pady=(10, 0))

    def show_dependents(*_a) -> None:
        if entity.kind not in ("checking", "card"):
            return
        try:
            end = parse_month(var.get().strip())
        except ValidationError:
            return
        deps = [d for d in store.dependents(entity.id) if d.end_month is None or d.end_month > end]
        warn.configure(text=("Still used after that month by: " + ", ".join(d.name for d in deps)) if deps else "")

    var.trace_add("write", show_dependents)
    show_dependents()

    def save() -> None:
        try:
            # A blank end month would clear end_month, i.e. reactivate: refuse it here.
            end = parse_month(var.get().strip())
            store.update_entity(entity.id, {"end_month": end}, selected_month=month)
        except ValidationError as exc:
            warn.configure(text=str(exc))
            return
        on_save()
        win.destroy()

    btn_save, btn_cancel, _ = _buttons(row, ("Deactivate", save), win.destroy)
    attach_dialog_tips(
        win,
        [
            (entry, "Last month this entity is shown and simulated."),
            (btn_save, "Set the end month (Ctrl+Enter)."),
            (btn_cancel, "Cancel (Escape)."),
        ],
    )
    bind_dialog_keys(win, save, win.destroy)
    fit_dialog(win, body, min_width=440)
    entry.focus_set()
    entry.select_range(0, "end")
    wait_modal(parent, win)


def paycheck_dialog(
    parent: tk.Misc, store: Store, entity: Entity, month: str, appearance, on_save: Callable[[], None]
) -> None:
    """Bi-weekly paychecks: build income rows from the first paycheck's month to a final month."""
    from dataclasses import replace
    from datetime import date

    from budgetbuddy import paychecks

    start = paychecks.defaults(store, entity, month)
    win = tk.Toplevel(parent)
    win.title(f"Bi-weekly paychecks — {start.base}")
    appearance.style_widget(win)
    win.transient(parent)  # type: ignore[arg-type]
    body, row = dialog_shell(win, appearance)
    ttk.Label(
        body,
        text=(
            "Starting in the first paycheck's month, each paycheck of a month gets its own income row. "
            "Going month by month to the final month, rows move to the new day, and a third row appears "
            "only when three paychecks land in a month. After the final month the rows carry on. "
            "Run it again any time to recalculate."
        ),
        wraplength=460,
        justify="left",
    ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
    win.vars = {}  # type: ignore[attr-defined]
    entries = {}
    fields = (
        ("first", "First paycheck (YYYY-MM-DD)", start.first.isoformat()),
        ("amount", "Amount per paycheck", _plain_money(start.amount)),
        ("every", "Days between paychecks", str(start.every)),
        ("final", "Final month (YYYY-MM)", start.final),
    )
    for i, (key, label, value) in enumerate(fields, start=1):
        ttk.Label(body, text=label).grid(row=i, column=0, sticky="w", padx=(0, 10), pady=2)
        var = win.vars[key] = tk.StringVar(value=value)  # type: ignore[attr-defined]
        entries[key] = ttk.Entry(body, textvariable=var, width=14)
        entries[key].grid(row=i, column=1, sticky="w", pady=2)
    preview = ttk.Label(body, text="", wraplength=460, justify="left")
    preview.grid(row=5, column=0, columnspan=2, sticky="w", pady=(10, 0))
    warn = _error_label(body, appearance)
    warn.grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 0))

    def read() -> paychecks.Plan:
        v = {k: var.get().strip() for k, var in win.vars.items()}  # type: ignore[attr-defined]
        try:
            first = date.fromisoformat(v["first"])
        except ValueError:
            raise ValidationError("First paycheck must be a date like 2027-01-02.") from None
        try:
            every = int(v["every"])
        except ValueError:
            raise ValidationError("Days between paychecks must be a whole number.") from None
        return replace(
            start,
            first=first,
            amount=parse_money(v["amount"], allow_negative=False),
            every=every,
            final=parse_month(v["final"]),
        )

    def update_preview(*_a) -> None:
        try:
            text = paychecks.describe(store, read())
        except ValidationError as exc:
            preview.configure(text="")
            warn.configure(text=str(exc))
            return
        warn.configure(text="")
        preview.configure(text=text)

    for var in win.vars.values():  # type: ignore[attr-defined]
        var.trace_add("write", update_preview)
    update_preview()

    def save() -> None:
        try:
            paychecks.apply_plan(store, read())
        except ValidationError as exc:
            warn.configure(text=str(exc))
            return
        on_save()
        win.destroy()

    btn_save, btn_cancel, _ = _buttons(row, ("Calculate", save), win.destroy)
    attach_dialog_tips(
        win,
        [
            (entries["first"], "Date of the first paycheck; rows start in its month."),
            (entries["every"], "15 by default; 14 is a strict every-other-week schedule."),
            (entries["final"], "Last month adjusted; later months keep its days."),
            (btn_save, "Build the rows (Ctrl+Enter)."),
            (btn_cancel, "Cancel (Escape)."),
        ],
    )
    bind_dialog_keys(win, save, win.destroy)
    fit_dialog(win, body, min_width=500)
    entries["amount"].focus_set()
    wait_modal(parent, win)


def _accounts(store: Store, kinds: tuple[str, ...], at: str, keep: int | None = None) -> list[tuple[int, str]]:
    """Entities of ``kinds`` in range at ``at`` (plus ``keep``, the current pick)."""
    out = []
    for ent in store.entities():
        if ent.kind in kinds and (ent.is_in_range(at) or ent.id == keep):
            label = ent.name if ent.kind == "checking" or len(kinds) == 1 else f"{ent.name} ({KIND_LABELS[ent.kind].lower()})"
            out.append((ent.id, label))
    out.sort(key=lambda r: (r[1].casefold(), r[0]))
    return out


def _open_book(store: Store):
    """(book or None, message or None) for the Book account picker."""
    path = (store.settings().get("gnucash_book") or "").strip()
    if not path:
        return None, "No book set — the picker offers only the current link and None."
    try:
        from budgetbuddy.gnucash import Book

        return Book(path), None
    except BookError as exc:
        return None, f"{exc} — the picker offers only the current link and None."
    except Exception as exc:  # noqa: BLE001 - any read failure is reported, not raised
        return None, f"Can't read book: {exc}"


def entity_dialog(
    parent: tk.Misc,
    store: Store,
    appearance,
    *,
    month: str,
    entity: Entity | None = None,
    type_id: int | None = None,
    prefill: dict[str, Any] | None = None,
    on_save: Callable[[], None],
    tooltips=None,
) -> bool:
    """Full Add/Edit dialog (§5.2). Returns True when something was saved."""
    saved = {"ok": False}
    pre = dict(prefill or {})
    type_row = store.type_by_id(int(type_id or pre.get("type_id") or (entity.type_id if entity else 0)))
    kind = type_row.kind
    win = tk.Toplevel(parent)
    win.title(f"Edit {KIND_LABELS[kind].lower()} — {entity.name}" if entity else f"Add {KIND_LABELS[kind].lower()}")
    appearance.style_widget(win)
    win.transient(parent)  # type: ignore[arg-type]
    body, btn_row = dialog_shell(win, appearance)
    body.columnconfigure(1, weight=1)

    def val(key: str, default: Any = None) -> Any:
        if key in pre:
            return pre[key]
        if entity is not None:
            return getattr(entity, key)
        return default

    vars: dict[str, tk.StringVar] = {}
    tips: list[tuple[tk.Misc, str]] = []
    first: list[tk.Widget] = []
    grid_row = [0]

    def section(title: str) -> None:
        r = grid_row[0]
        lbl = ttk.Label(body, text=title, style="Heading.TLabel")
        lbl.grid(row=r, column=0, columnspan=3, sticky="w", pady=(12 if r else 0, 4))
        grid_row[0] += 1

    def add_row(label: str, widget: tk.Widget, tip: str | None = None, hint: str | None = None) -> None:
        r = grid_row[0]
        ttk.Label(body, text=label).grid(row=r, column=0, sticky="w", padx=(0, 12), pady=3)
        widget.grid(row=r, column=1, sticky="ew", pady=3)
        if hint:
            ttk.Label(body, text=hint, style="Muted.TLabel").grid(row=r, column=2, sticky="w", padx=(8, 0))
        if tip:
            tips.append((widget, tip))
        if not first:
            first.append(widget)
        grid_row[0] += 1

    def entry(label: str, key: str, value: Any = "", *, tip: str | None = None, hint: str | None = None, width: int = 28) -> tk.StringVar:
        var = tk.StringVar(value="" if value is None else str(value))
        add_row(label, ttk.Entry(body, textvariable=var, width=width), tip, hint)
        vars[key] = var
        return var

    def combo(label: str, key: str, choices: list[tuple[Any, str]], current: Any, *, tip: str | None = None, editable: bool = False):
        labels = [c[1] for c in choices]
        var = tk.StringVar(value=next((lbl for v, lbl in choices if v == current), "" if not editable else (current or "")))
        cb = ttk.Combobox(body, textvariable=var, values=labels, state="normal" if editable else "readonly", width=34)
        add_row(label, cb, tip)
        vars[key] = var
        return var, cb, choices

    # ---- Basics -----------------------------------------------------------
    section("Basics")
    same_kind = [(t.id, t.name) for t in store.types() if t.kind == kind]
    type_var, _type_cb, _ = combo("Type", "type", same_kind, type_row.id, tip="Type (only types of the same kind).")
    entry("Name", "name", val("name", ""), tip="Shown in the Month tab.")
    entry("Start month", "start_month", val("start_month", month), hint="YYYY-MM", tip="First month it's shown.")
    entry("End month", "end_month", val("end_month", ""), hint="blank = no end", tip="Last month it's shown; blank keeps it running.")

    def money_entry(label: str, key: str, cents: int | None, **kw) -> tk.StringVar:
        return entry(label, key, _plain_money(cents), **kw)

    amount_now = store.amount_in_effect(entity.id, month) if entity else None
    if "amount" in pre and isinstance(pre["amount"], int):
        amount_now = pre["amount"]

    # ---- Money ------------------------------------------------------------
    section("Money")
    helper_var = tk.StringVar(value="")
    if kind in ("checking", "loan", "card"):
        bal_var = money_entry("Balance", "balance", val("balance"), tip="What you have (checking) or owe (loan/card).")
        asof_var = entry("Balance as of", "balance_as_of", val("balance_as_of", month), hint="YYYY-MM")
        original_balance = bal_var.get()

        def balance_changed(*_a) -> None:
            if bal_var.get() != original_balance:
                asof_var.set(month)

        bal_var.trace_add("write", balance_changed)
    if kind in ("loan", "card"):
        entry("APR", "apr", val("apr", ""), hint="% per year", tip="Annual interest rate, e.g. 7.5.")
    if kind == "card":
        money_entry("Limit", "card_limit", val("card_limit"), hint="optional", tip="Credit limit; warns in Projections when over.")
        from budgetbuddy.monthview import card_charges_total
        from budgetbuddy.snapshot import load

        auto = card_charges_total(load(store), entity.id, month) if entity else 0
        pay_var = money_entry(
            "Payment",
            "amount",
            amount_now,
            hint=f"blank = Auto ({format_money(auto)} this month)",
            tip="Override from this month on. Clear it to go back to Auto (pay the month's card charges).",
        )
        # §4.1: Reset to auto clears the field; the NULL row is written on Save.
        reset_btn = ttk.Button(body, text="Reset to auto", command=lambda: pay_var.set(""))
        reset_btn.grid(row=grid_row[0], column=1, sticky="w", pady=(0, 4))
        if amount_now is None:
            reset_btn.state(["disabled"])  # already on Auto at the selected month
        tips.append((reset_btn, "Go back to Auto (pay the month's card charges) from this month on."))
        grid_row[0] += 1
    if kind == "loan":
        money_entry("Payment", "amount", amount_now, hint="per month", tip="Monthly payment from this month on.")
        entry("Pay off by", "target_month", val("target_month", ""), hint="YYYY-MM, optional",
              tip="Shows the payment needed to finish by then.")
        r = grid_row[0]
        helper = ttk.Label(body, textvariable=helper_var, style="Muted.TLabel", justify="left", wraplength=420)
        helper.grid(row=r, column=1, columnspan=2, sticky="w", pady=(2, 2))
        use_btn = ttk.Button(body, text="Use this payment", state="disabled")
        use_btn.grid(row=r + 1, column=1, sticky="w", pady=(0, 4))
        tips.append((use_btn, "Put the pay-off-by payment in the Payment field."))
        grid_row[0] += 2
        suggestion: dict[str, int | None] = {"cents": None}

        def update_helper(*_a) -> None:
            from budgetbuddy.loanhelp import helper_view

            floor_text, finish_text, warn, cents = helper_view(
                vars["balance"].get(), vars["apr"].get(), vars["balance_as_of"].get(),
                vars["target_month"].get(), vars["amount"].get(),
            )
            pal = appearance.palette()
            helper.configure(foreground=pal["warn"] if warn else pal["text"])
            helper_var.set("\n".join(t for t in (floor_text, finish_text) if t))
            suggestion["cents"] = cents
            use_btn.state(["!disabled"] if cents is not None else ["disabled"])

        def use_suggestion() -> None:
            if suggestion["cents"] is not None:
                vars["amount"].set(_plain_money(suggestion["cents"]))

        use_btn.configure(command=use_suggestion)
        for key in ("balance", "apr", "target_month", "balance_as_of", "amount"):
            vars[key].trace_add("write", update_helper)
        update_helper()
    if kind in ("expense", "income"):
        money_entry("Amount", "amount", amount_now, hint="per occurrence", tip="Amount from this month on; earlier months keep theirs.")

    # ---- Schedule -----------------------------------------------------------
    if kind != "checking":
        section("Schedule")
    yearly_types = {t.id for t in store.types() if t.frequency == "yearly"}
    month_row: dict[str, Any] = {}
    if kind in ("loan", "card", "expense"):
        entry("Due day", "due_day", val("due_day", ""), hint="1–31", tip="Day of the month; short months use their last day.")
    if kind == "expense":
        entry("Due month", "due_month", val("due_month", ""), hint="1–12, yearly only")
        month_row["key"] = "due_month"
    if kind == "income":
        entry("Deposit day", "deposit_day", val("deposit_day", ""), hint="1–31")
        entry("Deposit month", "deposit_month", val("deposit_month", ""), hint="1–12, yearly only")
        month_row["key"] = "deposit_month"
    pay_choices: list[tuple[Any, str]] = []
    if kind in ("loan", "card"):
        pay_choices = _accounts(store, ("checking",), month, keep=val("pay_from"))
        combo("Pay from", "pay_from", pay_choices, val("pay_from"), tip="Checking account the payment comes from.")
    if kind == "expense":
        pay_choices = _accounts(store, ("checking", "card"), month, keep=val("pay_from"))
        combo("Pay from", "pay_from", pay_choices, val("pay_from"), tip="Checking account, or a card (then it's a card charge).")
        cats = [(c, c) for c in store.categories()]
        combo("Category", "category", cats, val("category", ""), editable=True, tip="Free text; pick or type a new one.")
    if kind == "income":
        pay_choices = _accounts(store, ("checking",), month, keep=val("deposit_to"))
        combo("Deposit to", "deposit_to", pay_choices, val("deposit_to"), tip="Checking account it arrives in.")

    def sync_month_field(*_a) -> None:
        key = month_row.get("key")
        if not key:
            return
        tid = next((i for i, n in same_kind if n == type_var.get()), type_row.id)
        widget = [w for w in body.grid_slaves() if isinstance(w, ttk.Entry) and str(w.cget("textvariable")) == str(vars[key])]
        for w in widget:
            w.state(["!disabled"] if tid in yearly_types else ["disabled"])
        if tid not in yearly_types:
            vars[key].set("")

    type_var.trace_add("write", sync_month_field)
    sync_month_field()

    # ---- GnuCash -----------------------------------------------------------
    section("GnuCash link")
    from budgetbuddy.bookpick import picker_choices

    book, book_msg = _open_book(store)
    try:
        acct_choices = picker_choices(store, book, kind, val("gnucash_account"), entity.id if entity else None)
    finally:
        if book is not None:
            book.close()
    combo("Book account", "gnucash_account", acct_choices, val("gnucash_account"),
          tip="GnuCash account this entity is linked to (used by the audit).")
    if book_msg:
        r = grid_row[0]
        ttk.Label(body, text=book_msg, style="Muted.TLabel", wraplength=420, justify="left").grid(
            row=r, column=1, columnspan=2, sticky="w"
        )
        grid_row[0] += 1
    rule = None
    if entity is not None:
        rule = store.conn.execute(
            "SELECT description_contains, tolerance_pct, tolerance_abs FROM rules WHERE entity_id = ?",
            (entity.id,),
        ).fetchone()
    if kind != "checking":
        entry("Match text", "rule_text", pre.get("rule_text", rule[0] if rule else ""),
              hint="optional", tip="Transaction description must contain this (case-insensitive).")
        entry("Tolerance %", "tolerance_pct_override", (rule[1] if rule and rule[1] is not None else ""),
              hint="blank = Settings default", width=10)
        abs_val = _plain_money(rule[2]) if rule and rule[2] is not None else ""
        entry("Tolerance $", "tolerance_abs_override", abs_val, hint="blank = Settings default", width=10)

    # ---- Notes -------------------------------------------------------------
    section("Notes (always)")
    r = grid_row[0]
    notes_hold, notes_text = _bordered_text(body, appearance, 4, width=40)
    notes_hold.grid(row=r, column=0, columnspan=3, sticky="ew")
    if val("notes"):
        notes_text.insert("1.0", val("notes"))
    grid_row[0] += 1

    err = _error_label(body, appearance)
    err.grid(row=grid_row[0], column=0, columnspan=3, sticky="w", pady=(10, 0))

    def pick(key: str, choices: list[tuple[Any, str]]) -> Any:
        label = vars[key].get()
        return next((v for v, lbl in choices if lbl == label), None)

    def collected() -> dict[str, Any]:
        data: dict[str, Any] = {
            "type_id": next((i for i, n in same_kind if n == type_var.get()), type_row.id),
            "name": vars["name"].get(),
            "start_month": vars["start_month"].get().strip(),
            "end_month": vars["end_month"].get().strip() or None,
            "notes": notes_text.get("1.0", "end").rstrip("\n") or None,
            "gnucash_account": pick("gnucash_account", acct_choices),
        }
        for key in (
            "balance", "balance_as_of", "apr", "due_day", "amount", "target_month", "card_limit",
            "due_month", "deposit_day", "deposit_month", "category", "rule_text",
            "tolerance_pct_override", "tolerance_abs_override",
        ):
            if key in vars:
                data[key] = vars[key].get().strip()
        if "pay_from" in vars:
            data["pay_from"] = pick("pay_from", pay_choices)
        if "deposit_to" in vars:
            data["deposit_to"] = pick("deposit_to", pay_choices)
        if kind == "card" and not data.get("amount"):
            data["amount"] = None
            data["reset_to_auto"] = True
        for key in ("end_month", "target_month", "category"):
            if key in data and data[key] == "":
                data[key] = None
        for key in ("due_month", "deposit_month", "card_limit"):
            if key in data and data[key] == "":
                data[key] = None
        return data

    def save() -> None:
        try:
            data = collected()
            if entity is None:
                saved_id = store.add_entity(data).id
            elif store.fork_needed(entity.id, data, month):
                choice = ask_fork(win, month, appearance)
                if choice is None:
                    return
                if choice == "from":
                    saved_id = store.fork_entity(entity.id, month, data).id
                else:
                    saved_id = store.update_entity(entity.id, data, selected_month=month).id
            else:
                saved_id = store.update_entity(entity.id, data, selected_month=month).id
        except ValidationError as exc:
            store.conn.rollback()
            err.configure(text=str(exc))
            return
        saved["ok"] = True
        warning = overlap_warning(store, saved_id)
        if warning:
            messagebox.showwarning("Same name", warning, parent=win)
        on_save()
        win.destroy()

    btn_save, btn_cancel, _ = _buttons(btn_row, ("Save", save), win.destroy)
    tips += [(btn_save, "Save (Ctrl+Enter)."), (btn_cancel, "Discard changes (Escape).")]
    attach_dialog_tips(win, tips)
    bind_dialog_keys(win, save, win.destroy)
    fit_dialog(win, body, min_width=560)
    target = first[1] if len(first) > 1 else (first[0] if first else btn_save)
    for w in body.grid_slaves(column=1):
        if isinstance(w, ttk.Entry) and str(w.cget("textvariable")) == str(vars["name"]):
            target = w
    target.focus_set()
    wait_modal(parent, win)
    return saved["ok"]


def pick_type(parent: tk.Misc, store: Store, appearance=None) -> int | None:
    """Step 1 of Add: choose a type, grouped by kind."""
    result: dict[str, int | None] = {"id": None}
    win = tk.Toplevel(parent)
    win.title("Add")
    win.transient(parent)  # type: ignore[arg-type]
    if appearance is not None:
        appearance.style_widget(win)
    body, row = dialog_shell(win, appearance)
    ttk.Label(body, text="What do you want to add?").grid(row=0, column=0, sticky="w", pady=(0, 8))
    order = ("expense", "income", "checking", "card", "loan")
    types = sorted(store.types(), key=lambda t: (order.index(t.kind) if t.kind in order else 9, t.name.casefold()))
    labels = [(t.id, f"{t.name}  ·  {KIND_LABELS[t.kind]}") for t in types]
    var = tk.StringVar(value=labels[0][1] if labels else "")
    cb = ttk.Combobox(body, textvariable=var, values=[lbl for _, lbl in labels], state="readonly", width=40)
    cb.grid(row=1, column=0, sticky="ew")
    body.columnconfigure(0, weight=1)

    def save() -> None:
        result["id"] = next((i for i, n in labels if n == var.get()), None)
        win.destroy()

    btn_next, btn_cancel, _ = _buttons(row, ("Next", save), win.destroy)
    attach_dialog_tips(
        win,
        [
            (cb, "Type of the new entity."),
            (btn_next, "Continue with this type (Ctrl+Enter)."),
            (btn_cancel, "Cancel (Escape)."),
        ],
    )
    bind_dialog_keys(win, save, win.destroy)
    fit_dialog(win, body, min_width=420)
    cb.focus_set()
    wait_modal(parent, win)
    return result["id"]
