"""Import from GnuCash: accounts, then recurring items from past activity."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from budgetbuddy.detect import detect_recurring_from
from budgetbuddy.errors import BookError, ValidationError
from budgetbuddy.gnucash import Book
from budgetbuddy.money import format_money, parse_money
from budgetbuddy.snapshot import load
from budgetbuddy.ui.dialogs import (
    bind_dialog_keys,
    bound_toplevel,
    dialog_shell,
    table_with_scroll,
    wait_modal,
)
from budgetbuddy.wizard import (
    GNUCASH_KIND,
    account_choices,
    account_summary,
    debt_defaults,
    import_book_accounts,
    import_recurring,
    linked_account_guids,
    linked_choice,
    load_wizard_book,
)


def _set_tick(tree: ttk.Treeview, iid: str, on: bool) -> None:
    vals = list(tree.item(iid, "values"))
    if not vals or vals[0] == "—":
        return
    vals[0] = "☑" if on else "☐"
    tree.item(iid, values=vals)


def _tickable_ids(tree: ttk.Treeview) -> list[str]:
    return [iid for iid in tree.get_children("") if tree.set(iid, "pick") != "—"]


def _select_all(tree: ttk.Treeview, ticked: set[str]) -> None:
    for iid in _tickable_ids(tree):
        ticked.add(iid)
        _set_tick(tree, iid, True)


def _deselect_all(tree: ttk.Treeview, ticked: set[str]) -> None:
    ticked.clear()
    for iid in _tickable_ids(tree):
        _set_tick(tree, iid, False)


def _headed_table(parent: tk.Misc, columns: tuple[tuple[str, str, int], ...], height: int = 14):
    holder, tree = table_with_scroll(
        parent,
        columns=[c[0] for c in columns],
        show="headings",
        selectmode="browse",
        height=height,
    )
    for key, title, width in columns:
        tree.heading(key, text=title)
        tree.column(key, width=width, minwidth=max(32, width // 2), stretch=False)
    return holder, tree


def _lock_columns(tree: ttk.Treeview) -> None:
    for key in tree["columns"]:
        tree.column(key, stretch=False)


def _bind_row_toggle(tree: ttk.Treeview, ticked: set[str], blocked: set[str] | None = None) -> None:
    blocked = blocked or set()

    def toggle_iid(iid: str) -> None:
        if not iid or iid in blocked:
            return
        if iid in ticked:
            ticked.remove(iid)
            _set_tick(tree, iid, False)
        else:
            ticked.add(iid)
            _set_tick(tree, iid, True)

    def on_click(event) -> None:
        if tree.identify_region(event.x, event.y) not in ("cell", "tree"):
            return
        iid = tree.identify_row(event.y)
        if iid:
            tree.selection_set(iid)
            toggle_iid(iid)

    def on_space(_event=None):
        sel = tree.selection()
        if sel:
            toggle_iid(sel[0])
        return "break"

    tree.bind("<Button-1>", on_click)
    tree.bind("<space>", on_space)


def _wizard_frame(win: tk.Toplevel) -> ttk.Frame:
    frm = ttk.Frame(win, padding=16)
    frm.pack(fill="both", expand=True)
    frm.columnconfigure(0, weight=1)
    frm.rowconfigure(2, weight=1)
    return frm


def import_from_gnucash(host) -> None:
    path = (host.store.settings().get("gnucash_book") or "").strip()
    month = host.selected_month
    if not month:
        messagebox.showerror("BudgetBuddy", "Set a start month first.", parent=host.root)
        return
    try:
        book = Book(path)
    except BookError as exc:
        messagebox.showerror("BudgetBuddy", str(exc), parent=host.root)
        return
    win = tk.Toplevel(host.root)
    win.title("Import from GnuCash")
    host.appearance.style_widget(win)
    win.transient(host.root)
    bound_toplevel(win, 880, 560)
    frm = _wizard_frame(win)
    ttk.Label(
        frm,
        text=f"Step 1 — accounts to add in {month}. Tick BANK first if you also want cards or loans.",
        wraplength=800,
    ).grid(row=0, column=0, sticky="ew")
    actions = ttk.Frame(frm)
    actions.grid(row=1, column=0, sticky="ew", pady=(8, 4))
    card, tree = _headed_table(
        frm,
        (
            ("pick", "", 40),
            ("name", "Name", 180),
            ("kind", "Kind", 90),
            ("balance", f"Balance {month}-01", 180),
            ("path", "Book path", 360),
        ),
    )
    card.grid(row=2, column=0, sticky="nsew", pady=8)
    already = linked_account_guids(host.store.entities())
    book_data = load_wizard_book(book, month)
    kind_label = {"BANK": "checking", "CREDIT": "card", "LIABILITY": "loan"}
    ticked: set[str] = set()
    unused: set[str] = set()
    day1_names: list[str] = []
    for acc in sorted(book.step1_accounts(), key=lambda a: a.path.casefold()):
        disabled = acc.guid in already
        info = account_summary(book_data, acc.guid, month)
        if not info["used"]:
            unused.add(acc.guid)
            bal_text = "no transactions"
        else:
            bal_text = format_money(info["balance"])
        if info["day1_count"]:
            day1_names.append(acc.name)
            bal_text += " *"
        tree.insert(
            "",
            "end",
            iid=acc.guid,
            values=("—" if disabled else "☐", acc.name, kind_label[acc.account_type], bal_text, acc.path),
        )
    _lock_columns(tree)
    _bind_row_toggle(tree, ticked, already)
    def select_used() -> None:
        _select_all(tree, ticked)
        for iid in unused & ticked:
            ticked.discard(iid)
            _set_tick(tree, iid, False)

    btn_all = ttk.Button(actions, text="Select all", command=select_used)
    btn_none = ttk.Button(actions, text="Deselect all", command=lambda: _deselect_all(tree, ticked))
    btn_all.pack(side="left")
    btn_none.pack(side="left", padx=6)
    tips = host.tooltips
    tips.attach(btn_all, "Tick every account that is not already linked and has transactions.")
    tips.attach(btn_none, "Clear every tick.")
    hint = "Click a row to tick. Next imports the ticked accounts, then scans bills and income."
    if day1_names:
        hint += (
            f"\n* {len(day1_names)} account(s) have transactions dated {month}-01 (e.g. opening balances). "
            "Day-1 transactions aren't in the balance shown — pick the next month as start month to include them."
        )
    err = ttk.Label(frm, text=hint, wraplength=800, justify="left")
    err.grid(row=3, column=0, sticky="ew")

    def next_step() -> None:
        picked = [a for a in book.step1_accounts() if a.guid in ticked]
        if any(a.account_type != "BANK" for a in picked):
            _step1_details(host, win, book, month, picked)
            return
        try:
            created = import_book_accounts(host.store, book, month, [a.guid for a in picked])
        except ValidationError as exc:
            err.configure(text=str(exc))
            return
        host.month_pane.refresh()
        _step2(host, win, book, month, created)

    def cancel() -> None:
        book.close()
        win.destroy()

    btns = ttk.Frame(frm)
    btns.grid(row=4, column=0, sticky="ew", pady=(8, 0))
    btn_cancel = ttk.Button(btns, text="Cancel", command=cancel)
    btn_next = ttk.Button(btns, text="Next", command=next_step, style="Accent.TButton")
    btn_next.pack(side="right")
    btn_cancel.pack(side="right", padx=8)
    btn_next_bar = ttk.Button(actions, text="Next", command=next_step, style="Accent.TButton")
    btn_next_bar.pack(side="right")
    tips.attach(btn_cancel, "Close without importing.")
    tips.attach(btn_next, "Import ticked accounts, then scan recurring items (Enter).")
    tips.attach(btn_next_bar, "Import ticked accounts, then scan recurring items (Enter).")
    bind_dialog_keys(win, next_step, cancel)
    win.bind("<Return>", lambda e: (next_step(), "break")[1])
    win.bind("<Control-a>", lambda e: (select_used(), "break")[1])
    win.protocol("WM_DELETE_WINDOW", cancel)
    host.manager.repaint(win)
    wait_modal(host.root, win)


def _step1_details(host, win, book, month: str, picked) -> None:
    """Step 1, cards and loans: APR, due day, pay from (required, §6.2).

    Pre-filled from the most recent debt payment in the book.
    """
    for child in win.winfo_children():
        child.destroy()
    win.unbind("<Control-a>")  # step 1's Select all: its table is gone
    settings = host.store.settings()
    tolerance = {"pct": str(settings["tolerance_pct"]), "abs_cents": int(settings["tolerance_abs"])}
    book_data = load_wizard_book(book, month)
    body, buttons = dialog_shell(win, host.appearance)
    ttk.Label(
        body,
        text=(
            "Step 1 — cards and loans need APR, due day and Pay from. Pre-filled from the book: "
            f"a card from its last payment before {month}, a loan from its monthly payment."
        ),
        wraplength=780,
    ).grid(row=0, column=0, columnspan=6, sticky="w", pady=(0, 10))
    # Pay-from choices: checking entities in range + BANK rows ticked in step 1.
    choices: list[tuple[str, object]] = [
        (e.name, e.id) for e in host.store.entities() if e.kind == "checking" and e.is_in_range(month)
    ]
    linked = {e.gnucash_account: e.id for e in host.store.entities() if e.kind == "checking" and e.gnucash_account}
    choices += [(f"{a.name} (new)", a.guid) for a in picked if a.account_type == "BANK"]
    labels = [c[0] for c in choices]
    for col, head in enumerate(("Name", "Kind", "APR %", "Due day", "Pay from", "Payment (loan)")):
        ttk.Label(body, text=head, style="Muted.TLabel").grid(row=1, column=col, sticky="w", padx=4)
    rows = {}
    for r, acc in enumerate([a for a in picked if a.account_type != "BANK"], start=2):
        kind = GNUCASH_KIND[acc.account_type]
        d = debt_defaults(book_data, acc.guid, month, kind=kind, **tolerance)
        ttk.Label(body, text=acc.name).grid(row=r, column=0, sticky="w", padx=4, pady=2)
        ttk.Label(body, text=kind).grid(row=r, column=1, sticky="w", padx=4)
        apr = ttk.Entry(body, width=8)
        apr.insert(0, "0")
        apr.grid(row=r, column=2, padx=4)
        due = ttk.Spinbox(body, from_=1, to=31, width=5)
        due.set(str(d.get("due_day", 1)))
        due.grid(row=r, column=3, padx=4)
        pay = ttk.Combobox(body, values=labels, state="readonly", width=28)
        guid = d.get("pay_from_guid")
        default = None
        for i, (_lab, val) in enumerate(choices):
            if val == guid or (guid and val == linked.get(guid)):
                default = i
                break
        if default is None and choices:
            default = 0
        if default is not None:
            pay.current(default)
        pay.grid(row=r, column=4, padx=4)
        amt = ttk.Entry(body, width=12)
        if kind == "loan":
            if d.get("payment") is not None:
                amt.insert(0, f"{d['payment'] / 100:.2f}")
            else:  # nothing detected: the user must type it
                host.tooltips.attach(amt, "No payment found in the book — enter the monthly payment.")
        else:
            amt.insert(0, "Auto")
            amt.state(["disabled"])
        amt.grid(row=r, column=5, padx=4)
        rows[acc.guid] = (kind, apr, due, pay, amt)
        host.tooltips.attach(pay, "Checking account the payment comes from.")
    err = ttk.Label(body, text="", style="Danger.TLabel", wraplength=780)
    err.grid(row=len(rows) + 3, column=0, columnspan=6, sticky="w", pady=(10, 0))

    def go() -> None:
        details = {}
        for guid, (kind, apr, due, pay, amt) in rows.items():
            if pay.current() < 0:
                err.configure(text="Pick Pay from for every card and loan.")
                pay.focus_set()
                return
            val = choices[pay.current()][1]
            det = {"apr": apr.get().strip() or "0", "due_day": due.get().strip()}
            det["pay_from" if isinstance(val, int) else "pay_from_guid"] = val
            if kind == "loan":
                try:
                    if not amt.get().strip():
                        raise ValidationError("Payment is required.")
                    det["amount"] = parse_money(amt.get())
                except ValidationError as exc:
                    err.configure(text=f"Payment: {exc}")
                    amt.focus_set()
                    return
            details[guid] = det
        try:
            created = import_book_accounts(host.store, book, month, [a.guid for a in picked], details)
        except ValidationError as exc:
            err.configure(text=str(exc))
            return
        host.month_pane.refresh()
        _step2(host, win, book, month, created)

    def cancel() -> None:
        book.close()
        win.destroy()

    btn_next = ttk.Button(buttons, text="Next", command=go, style="Accent.TButton")
    btn_next.pack(side="right")
    ttk.Button(buttons, text="Cancel", command=cancel).pack(side="right", padx=8)
    host.tooltips.attach(btn_next, "Import these accounts, then scan recurring items (Ctrl+Enter).")
    bind_dialog_keys(win, go, cancel)
    win.protocol("WM_DELETE_WINDOW", cancel)
    host.manager.repaint(win)


def _step2(host, win, book, month: str, accounts_created) -> None:
    for child in win.winfo_children():
        child.destroy()
    candidates = detect_recurring_from(host.store, book, month)
    data = load(host.store)
    frm = _wizard_frame(win)
    ttk.Label(
        frm,
        text=f"Step 2 — recurring items from the last 12–25 months ending {month}. Tick to add.",
        wraplength=800,
    ).grid(row=0, column=0, sticky="ew")
    actions = ttk.Frame(frm)
    actions.grid(row=1, column=0, sticky="ew", pady=(8, 4))
    card, tree = _headed_table(
        frm,
        (
            ("pick", "", 40),
            ("name", "Name", 220),
            ("kind", "Kind", 90),
            ("freq", "Frequency", 100),
            ("amount", "Amount", 110),
            ("account", "Pay from / Deposit to", 220),
        ),
    )
    card.grid(row=2, column=0, sticky="nsew", pady=8)
    by_iid = {}
    ticked: set[str] = set()
    names = {e.id: e.name for e in host.store.entities()}
    # Pay from / Deposit to per row: the linked entity, else the user must pick (§6.2).
    picks: dict[str, int | None] = {}
    for idx, cand in enumerate(candidates):
        iid = str(idx)
        by_iid[iid] = cand
        picks[iid] = linked_choice(data, month, cand)
        tree.insert(
            "",
            "end",
            iid=iid,
            values=(
                "☐", cand.name, cand.kind, cand.frequency, format_money(cand.amount),
                names.get(picks[iid], "") if picks[iid] is not None else "— pick —",
            ),
        )
    _lock_columns(tree)
    _bind_row_toggle(tree, ticked)
    pick_bar = ttk.Frame(frm)
    pick_bar.grid(row=3, column=0, sticky="ew", pady=(0, 4))
    pick_label = ttk.Label(pick_bar, text="Pay from / Deposit to for the selected row:")
    pick_label.pack(side="left")
    pick_box = ttk.Combobox(pick_bar, state="readonly", width=32)
    pick_box.pack(side="left", padx=6)
    pick_ids: list[int] = []

    def show_pick(_event=None) -> None:
        sel = tree.selection()
        if not sel:
            return
        cand = by_iid[sel[0]]
        options = account_choices(data, month, cand.kind)
        pick_ids[:] = [e.id for e in options]
        pick_box.configure(values=[e.name for e in options])
        pick_label.configure(text=f"{'Pay from' if cand.kind == 'expense' else 'Deposit to'} for {cand.name}:")
        current = picks.get(sel[0])
        if current in pick_ids:
            pick_box.current(pick_ids.index(current))
        else:
            pick_box.set("")

    def set_pick(_event=None) -> None:
        sel = tree.selection()
        if not sel or pick_box.current() < 0:
            return
        picks[sel[0]] = pick_ids[pick_box.current()]
        tree.set(sel[0], "account", names.get(picks[sel[0]], ""))

    tree.bind("<<TreeviewSelect>>", show_pick, add="+")
    pick_box.bind("<<ComboboxSelected>>", set_pick)
    btn_all = ttk.Button(actions, text="Select all", command=lambda: _select_all(tree, ticked))
    btn_none = ttk.Button(actions, text="Deselect all", command=lambda: _deselect_all(tree, ticked))
    btn_all.pack(side="left")
    btn_none.pack(side="left", padx=6)
    tips = host.tooltips
    tips.attach(btn_all, "Tick every recurring item.")
    tips.attach(btn_none, "Clear every tick.")
    err = ttk.Label(frm, text="" if candidates else "No recurring items found in that window.")
    err.grid(row=4, column=0, sticky="ew")

    def finish(skip: bool = False) -> None:
        rows = [] if skip else sorted(ticked, key=int)
        missing = [by_iid[i].name for i in rows if picks.get(i) is None]
        if missing:
            err.configure(text="Pick Pay from / Deposit to (below the list) for: " + ", ".join(missing) + ".")
            return
        try:
            chosen = [by_iid[i] for i in rows]
            created = import_recurring(host.store, book, month, chosen, [picks[i] for i in rows])
        except ValidationError as exc:
            err.configure(text=str(exc))
            return
        host.month_pane.refresh()
        host.proj_pane.refresh()
        book.close()
        win.destroy()
        messagebox.showinfo(
            "BudgetBuddy",
            f"Imported {len(accounts_created)} account(s) and {len(created)} recurring item(s) starting {month}.",
            parent=host.root,
        )

    def cancel() -> None:
        book.close()
        host.month_pane.refresh()
        win.destroy()

    btns = ttk.Frame(frm)
    btns.grid(row=5, column=0, sticky="ew", pady=(8, 0))
    btn_skip = ttk.Button(btns, text="Skip", command=lambda: finish(skip=True))
    btn_cancel = ttk.Button(btns, text="Cancel", command=cancel)
    btn_import = ttk.Button(btns, text="Import", command=finish, style="Accent.TButton")
    btn_skip.pack(side="left")
    btn_import.pack(side="right")
    btn_cancel.pack(side="right", padx=8)
    btn_import_bar = ttk.Button(actions, text="Import", command=finish, style="Accent.TButton")
    btn_import_bar.pack(side="right")
    tips.attach(btn_skip, "Finish without adding recurring items.")
    tips.attach(btn_cancel, "Close without adding recurring items.")
    tips.attach(btn_import, "Add ticked recurring items (Enter).")
    tips.attach(btn_import_bar, "Add ticked recurring items (Enter).")
    bind_dialog_keys(win, finish, cancel)
    win.bind("<Return>", lambda e: (finish(), "break")[1])
    win.bind("<Control-a>", lambda e: (_select_all(tree, ticked), "break")[1])
    win.protocol("WM_DELETE_WINDOW", cancel)
    host.manager.repaint(win)
