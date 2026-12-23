"""Audit findings panel under the Month table (§6.4)."""

from __future__ import annotations

import dataclasses
import tkinter as tk
from tkinter import messagebox, ttk

from budgetbuddy.audit import (
    FINDING_TYPES,
    Finding,
    ignore_finding,
    run_audit_from,
    sync_balance,
    unignore_finding,
    update_amount,
)
from budgetbuddy.errors import BookError, ValidationError
from budgetbuddy.gnucash import Book
from budgetbuddy.ui.dialogs import table_with_scroll

TYPE_LABEL = {
    "book_error": "Book error",
    "untracked": "Untracked",
    "missing": "Missing",
    "amount_drift": "Amount drift",
    "balance_drift": "Balance drift",
    "stale": "Stale",
    "link_broken": "Link broken",
}


def open_book(path: str) -> tuple[Book | None, str | None]:
    """Open the configured book; ``(None, message)`` when it can't be used (§6.0)."""
    path = (path or "").strip()
    if not path:
        return None, "No book set — choose one in Settings."
    try:
        return Book(path), None
    except BookError as exc:
        return None, str(exc)
    except Exception as exc:  # noqa: BLE001 - any other read failure
        return None, f"Can't read book: {exc}"


class AuditPanel:
    """Findings list with Show ignored and per-finding actions.

    Findings belong to one month. Changing month clears them; any other data
    change marks them out of date (the data actions are disabled until re-run).
    """

    def __init__(self, host, parent: tk.Misc, on_changed) -> None:
        self.host = host
        self.on_changed = on_changed  # refresh the Month table after an action
        self.month: str | None = None
        self.findings: list[Finding] = []
        self.out_of_date = False
        self._busy = False
        self._by_iid: dict[str, Finding] = {}

        self.frame = ttk.Frame(parent)
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(1, weight=1)
        head = ttk.Frame(self.frame)
        head.grid(row=0, column=0, sticky="ew", pady=(4, 4))
        self.title_var = tk.StringVar(value="Audit")
        ttk.Label(head, textvariable=self.title_var, style="Heading.TLabel").pack(side="left")
        self.status_var = tk.StringVar(value="")
        ttk.Label(head, textvariable=self.status_var, style="Muted.TLabel").pack(side="left", padx=12)
        self.show_ignored = tk.BooleanVar(value=False)
        chk = ttk.Checkbutton(head, text="Show ignored", variable=self.show_ignored, command=self._fill)
        chk.pack(side="right")
        btn_close = ttk.Button(head, text="Hide", command=self.hide)
        btn_close.pack(side="right", padx=8)

        cols = ("type", "item", "detail", "state")
        holder, self.tree = table_with_scroll(self.frame, columns=cols, show="headings", selectmode="browse", height=6)
        for col, text, width in (
            ("type", "Finding", 120),
            ("item", "Item", 240),
            ("detail", "Detail", 480),
            ("state", "", 80),
        ):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, stretch=False)
        holder.grid(row=1, column=0, sticky="nsew")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._update_buttons())
        self.tree.bind("<Double-1>", lambda e: self._default_action())

        bar = ttk.Frame(self.frame)
        bar.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        self.btn_add = ttk.Button(bar, text="Add as entity", command=self.add_as_entity)
        self.btn_update = ttk.Button(bar, text="Update amount", command=self.update_amount)
        self.btn_sync = ttk.Button(bar, text="Sync balance", command=self.sync_balance)
        self.btn_ignore = ttk.Button(bar, text="Ignore", command=self.toggle_ignore)
        self.btn_rerun = ttk.Button(bar, text="Run again", command=self.run, style="Accent.TButton")
        for b in (self.btn_add, self.btn_update, self.btn_sync, self.btn_ignore):
            b.pack(side="left", padx=(0, 6))
        self.btn_rerun.pack(side="right")
        tips = getattr(host, "tooltips", None)
        if tips is not None:
            tips.attach(chk, "Also list findings you've ignored (Unignore brings them back).")
            tips.attach(btn_close, "Hide the findings panel.")
            tips.attach(self.btn_add, "Create an expense or income from this recurring transaction.")
            tips.attach(self.btn_update, "Set this month's amount to the matched GnuCash amount.")
            tips.attach(self.btn_sync, "Set the balance to GnuCash's balance on day 1 of the selected month.")
            tips.attach(self.btn_ignore, "Hide this finding (scope depends on the finding type).")
            tips.attach(self.btn_rerun, "Audit the selected month against the book again.")
        self._update_buttons()

    # -- lifecycle -------------------------------------------------------
    def hide(self) -> None:
        self.frame.event_generate("<<AuditHide>>")

    def data_changed(self, month: str | None) -> None:
        """Called on every Month refresh: clear on month change, else mark out of date."""
        if self._busy or self.month is None:
            return
        if month != self.month:
            self.clear()
        elif not self.out_of_date:
            self.out_of_date = True
            self._header()
            self._update_buttons()

    def clear(self) -> None:
        self.month = None
        self.findings = []
        self.out_of_date = False
        self._fill()

    def run(self) -> bool:
        """Audit the selected month. Returns False (with a message) if no book."""
        month = self.host.selected_month
        book, problem = open_book(self.host.store.settings().get("gnucash_book") or "")
        if book is None:
            self.month = month
            self.findings = []
            self.out_of_date = False
            self._fill()
            self.status_var.set(problem or "")
            return False
        try:
            result = run_audit_from(self.host.store, month, book)
        except Exception as exc:  # noqa: BLE001 - corrupt book etc.
            self.status_var.set(f"Can't read book: {exc}")
            return False
        finally:
            book.close()
        self.month = month
        self.findings = list(result.findings)
        self.not_linked = result.not_linked
        self.out_of_date = False
        self._fill()
        return True

    # -- view ------------------------------------------------------------
    def _header(self) -> None:
        if self.month is None:
            self.title_var.set("Audit")
            self.status_var.set("")
            return
        shown = [f for f in self.findings if not f.ignored]
        n_ign = len(self.findings) - len(shown)
        self.title_var.set(f"Audit {self.month}: {len(shown)} finding(s)")
        parts = []
        if getattr(self, "not_linked", 0):
            parts.append(f"{self.not_linked} entities not linked (not audited)")
        if n_ign:
            parts.append(f"{n_ign} ignored")
        if self.out_of_date:
            parts.append("out of date — run again")
        self.status_var.set(" · ".join(parts))

    def _fill(self) -> None:
        sel = self._selected()
        self.tree.delete(*self.tree.get_children())
        self._by_iid.clear()
        names = {e.id: e.name for e in self.host.store.entities()}
        order = {t: i for i, t in enumerate(FINDING_TYPES)}
        for i, f in enumerate(sorted(self.findings, key=lambda f: order.get(f.finding_type, 99))):
            if f.ignored and not self.show_ignored.get():
                continue
            iid = str(i)
            self._by_iid[iid] = f
            if f.entity_id:
                item = names.get(f.entity_id, "")
            elif getattr(f, "candidate", None) is not None:
                item = f.candidate.name
            else:
                item = f.description or ""
            detail = f.message.split(": ", 1)[1] if ": " in f.message and f.entity_id else f.message
            self.tree.insert(
                "",
                "end",
                iid=iid,
                values=(TYPE_LABEL.get(f.finding_type, f.finding_type), item, detail, "ignored" if f.ignored else ""),
            )
            if sel is f:
                self.tree.selection_set(iid)
        self._header()
        self._update_buttons()

    def _selected(self) -> Finding | None:
        sel = self.tree.selection()
        return self._by_iid.get(sel[0]) if sel else None

    def _update_buttons(self) -> None:
        f = self._selected()

        def able(btn, on: bool) -> None:
            btn.state(["!disabled"] if on else ["disabled"])

        fresh = f is not None and not self.out_of_date
        ftype = f.finding_type if f is not None else ""
        able(self.btn_add, fresh and ftype == "untracked")
        able(self.btn_update, fresh and ftype == "amount_drift" and f is not None and bool(f.can_update_amount))
        able(self.btn_sync, fresh and ftype == "balance_drift")
        able(self.btn_ignore, f is not None and ftype != "book_error")
        self.btn_ignore.configure(text="Unignore" if f is not None and f.ignored else "Ignore")
        able(self.btn_rerun, self.host.selected_month is not None)

    def _default_action(self) -> None:
        f = self._selected()
        if f is None:
            return
        if f.finding_type in ("link_broken", "missing", "stale") and f.entity_id:
            self.host.month_pane.edit_entity(f.entity_id)

    # -- actions ---------------------------------------------------------
    def _changed(self, mark: bool = True) -> None:
        self._busy = True
        try:
            self.on_changed()
        finally:
            self._busy = False
        if mark:
            self.out_of_date = True
        self._fill()

    def toggle_ignore(self) -> None:
        f = self._selected()
        if f is None:
            return
        with self.host.undo.action(self.host.store.conn):
            if f.ignored:
                unignore_finding(self.host.store, f)
            else:
                ignore_finding(self.host.store, f)
        # Findings are frozen: swap in a copy with the new flag, keeping the selection on it.
        flipped = dataclasses.replace(f, ignored=not f.ignored)
        self.findings = [flipped if x is f else x for x in self.findings]
        self._by_iid = {k: (flipped if v is f else v) for k, v in self._by_iid.items()}
        self._changed()

    def update_amount(self) -> None:
        f = self._selected()
        if f is None or self.out_of_date:
            return
        try:
            with self.host.undo.action(self.host.store.conn):
                update_amount(self.host.store, f)
        except ValidationError as exc:
            self.status_var.set(str(exc))
            return
        self._changed()

    def sync_balance(self) -> None:
        f = self._selected()
        if f is None or self.out_of_date or self.month is None:
            return
        with self.host.undo.action(self.host.store.conn):
            told = sync_balance(self.host.store, f, self.month)
        self._changed()
        if told:
            messagebox.showinfo("Sync balance", told, parent=self.host.root)

    def add_as_entity(self) -> None:
        f = self._selected()
        if f is None or self.out_of_date or self.month is None or getattr(f, "candidate", None) is None:
            return
        from budgetbuddy.snapshot import load
        from budgetbuddy.ui.entity_dialog import entity_dialog
        from budgetbuddy.wizard import candidate_fields

        fields = candidate_fields(load(self.host.store), self.month, f.candidate)
        type_id = fields.pop("type_id")
        with self.host.undo.action(self.host.store.conn):
            saved = entity_dialog(
                self.host.root,
                self.host.store,
                self.host.appearance,
                month=self.month,
                type_id=type_id,
                prefill=fields,
                on_save=lambda: None,
                tooltips=getattr(self.host, "tooltips", None),
            )
        if saved:
            self._changed()
