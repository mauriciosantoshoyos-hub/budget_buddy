"""What-if dialog (§7): scratch edits, live preview against the baseline, Apply."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from budgetbuddy import whatif
from budgetbuddy.errors import ValidationError
from budgetbuddy.money import format_money
from budgetbuddy.monthview import card_charges_total
from budgetbuddy.projection import simulate
from budgetbuddy.snapshot import load
from budgetbuddy.ui.charts import ChartCanvas, daily_series
from budgetbuddy.ui.dialogs import (
    attach_dialog_tips,
    bind_dialog_keys,
    bound_toplevel,
    wait_modal,
)
from budgetbuddy.ui.proj_tab import payoff_table, unique_names


class WhatIfDialog:
    def __init__(self, host, start: str, horizon: int) -> None:
        self.host = host
        self.store = host.store
        self.start = start
        self.horizon = horizon
        self.applied = False
        self.data = load(self.store)
        self.rows = whatif.rows(self.data, start, horizon)
        self.by_iid = {f"{r.entity_id}:{r.field}": r for r in self.rows}
        self.edits: dict[tuple[int, str], tuple[whatif.WhatIfRow, int | None]] = {}
        self.baseline = simulate(self.data, start, horizon)
        self.current: str | None = None

        win = self.win = tk.Toplevel(host.root)
        win.title(f"What-if — from {start}, {horizon} months")
        host.appearance.style_widget(win)
        win.columnconfigure(0, weight=1)
        win.rowconfigure(0, weight=1)
        panes = ttk.PanedWindow(win, orient=tk.HORIZONTAL)
        panes.grid(row=0, column=0, sticky="nsew", padx=10, pady=(10, 0))

        left = ttk.Frame(panes)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(0, weight=1)
        hold, self.tree = payoff_table(
            left,
            (("name", "Name", 180, "w"), ("value", "Amount / Balance", 160, "e"), ("note", "Note", 220, "w")),
            height=14,
        )
        self.tree.configure(selectmode="browse")
        hold.grid(row=0, column=0, sticky="nsew")
        edit = ttk.Frame(left)
        edit.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        edit.columnconfigure(1, weight=1)
        self.edit_label = ttk.Label(edit, text="Select a row")
        self.edit_label.grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.var = tk.StringVar()
        self.entry = ttk.Entry(edit, textvariable=self.var, justify="right")
        self.entry.grid(row=0, column=1, sticky="ew")
        self.entry.state(["disabled"])
        self.hint = ttk.Label(edit, text="", style="Muted.TLabel")
        self.hint.grid(row=1, column=0, columnspan=2, sticky="w")
        self.err = ttk.Label(edit, text="", foreground=host.appearance.palette()["warn"])
        self.err.grid(row=2, column=0, columnspan=2, sticky="w")
        panes.add(left, weight=1)

        right = ttk.Frame(panes)
        right.columnconfigure(0, weight=1)
        for r in (0, 1, 2):
            right.rowconfigure(r, weight=1)
        self.chart_checking = ChartCanvas(right, host.appearance, title="Checking", height=130, width=420)
        self.chart_checking.grid(row=0, column=0, sticky="nsew", pady=(0, 4))
        self.chart_debt = ChartCanvas(right, host.appearance, title="Total debt", height=130, width=420)
        self.chart_debt.grid(row=1, column=0, sticky="nsew", pady=(0, 4))
        phold, self.payoff = payoff_table(
            right,
            (("name", "Name", 140, "w"), ("baseline", "Baseline payoff", 210, "w"), ("whatif", "What-if payoff", 210, "w")),
            height=5,
        )
        phold.grid(row=2, column=0, sticky="nsew")
        panes.add(right, weight=1)

        ttk.Separator(win).grid(row=1, column=0, sticky="ew", pady=(8, 0))
        btns = ttk.Frame(win, padding=(10, 8))
        btns.grid(row=2, column=0, sticky="ew")
        self.btn_apply = ttk.Button(btns, text="Apply", command=self.apply)
        self.btn_cancel = ttk.Button(btns, text="Cancel", command=win.destroy)
        self.btn_cancel.pack(side="right")
        self.btn_apply.pack(side="right", padx=6)
        attach_dialog_tips(
            win,
            [
                (self.btn_apply, "Save these amounts and balances (Ctrl+Enter). One undo step."),
                (self.btn_cancel, "Discard the What-if changes (Escape)."),
                (self.entry, "Enter or leaving the field applies it to the preview. Card payment: blank = auto."),
            ],
        )
        bind_dialog_keys(win, self.apply, win.destroy)
        self.entry.bind("<Return>", self._commit_key)
        self.entry.bind("<KP_Enter>", self._commit_key)
        self.entry.bind("<FocusOut>", lambda e: self.commit())
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._select())
        self.tree.bind("<Double-1>", lambda e: self.entry.focus_set())
        self._fill()
        self.preview()
        bound_toplevel(win, 1100, 620)

    # -- table ----------------------------------------------------------------
    def value_of(self, row: whatif.WhatIfRow) -> int | None:
        key = (row.entity_id, row.field)
        return self.edits[key][1] if key in self.edits else row.value

    def _text(self, row: whatif.WhatIfRow) -> str:
        v = self.value_of(row)
        if v is None:
            return "auto"
        return format_money(v) + (" *" if (row.entity_id, row.field) in self.edits else "")

    def _fill(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for iid, r in self.by_iid.items():
            self.tree.insert("", "end", iid=iid, values=(r.label, self._text(r), r.note))

    def _select(self) -> None:
        if self.current is not None and not self.commit():
            return
        sel = self.tree.selection()
        if not sel:
            return
        self.current = sel[0]
        row = self.by_iid[self.current]
        v = self.value_of(row)
        self.var.set("" if v is None else format_money(v))
        self.entry.state(["!disabled"])
        self.edit_label.configure(text=f"{row.label} from {row.effective}")
        hint = ""
        if row.kind == "card" and row.field == "amount":
            auto = card_charges_total(self.store, row.entity_id, row.effective)
            hint = f"Blank = auto (auto {format_money(auto)} in {row.effective})"
        self.hint.configure(text=hint)
        self.err.configure(text="")

    def _commit_key(self, _event=None):
        self.commit()
        return "break"

    def commit(self) -> bool:
        """Validate the editor (§4.0d) and update the scratch copy and preview."""
        if self.current is None:
            return True
        row = self.by_iid[self.current]
        try:
            value = whatif.parse_cell(row, self.var.get())
        except ValidationError as exc:
            self.err.configure(text=str(exc))
            return False
        self.err.configure(text="")
        key = (row.entity_id, row.field)
        if value == row.value:
            self.edits.pop(key, None)
        else:
            self.edits[key] = (row, value)
        self.tree.item(self.current, values=(row.label, self._text(row), row.note))
        self.preview()
        return True

    # -- preview ----------------------------------------------------------------
    def preview(self) -> None:
        data, typed = whatif.scratch(self.data, self.edits)
        sim = simulate(data, self.start, self.horizon, typed=typed)
        names = unique_names(self.baseline.checking_names | sim.checking_names)
        base_ck, base_debt, labels = daily_series(self.baseline.points, names)
        new_ck, new_debt, _ = daily_series(sim.points, names)
        pal = self.host.appearance.palette()
        colors = [pal[f"series{i}"] for i in range(1, 7)]
        series: dict[str, list[int | None]] = {}
        col: dict[str, str] = {}
        dashed: set[str] = set()
        for idx, nm in enumerate(names.values()):
            c = colors[idx % 6]
            series[f"{nm} What-if"] = new_ck[nm]
            series[f"{nm} Baseline"] = base_ck[nm]
            col[f"{nm} What-if"] = col[f"{nm} Baseline"] = c
            dashed.add(f"{nm} Baseline")
        key = [(nm, colors[i % 6], False) for i, nm in enumerate(names.values())]
        key += [("What-if", pal["text"], False), ("Baseline", pal["text"], True)]
        self.chart_checking.redraw(series, labels=labels, dashed=dashed, colors=col, legend=key)
        self.chart_debt.redraw(
            {"What-if": list(new_debt), "Baseline": list(base_debt)},
            labels=labels,
            dashed={"Baseline"},
            colors={"What-if": colors[0], "Baseline": colors[0]},
        )
        base = {p.entity_id: p.text for p in self.baseline.payoff}
        self.payoff.delete(*self.payoff.get_children())
        for p in sim.payoff:
            self.payoff.insert("", "end", values=(p.name, base.get(p.entity_id, ""), p.text))

    # -- apply ------------------------------------------------------------------
    def apply(self) -> None:
        if not self.commit():
            return
        if not self.edits:
            self.win.destroy()
            return
        try:
            with self.host.undo.action(self.store.conn):
                told = whatif.apply(self.store, self.edits)
        except ValidationError as exc:
            self.err.configure(text=str(exc))
            return
        self.applied = True
        self.win.destroy()
        self.host.month_pane.refresh()
        self.host.proj_pane.refresh()
        if told:
            messagebox.showinfo("What-if", "\n".join(told), parent=self.host.root)


def whatif_dialog(host, start: str, horizon: int, *, modal: bool = True) -> WhatIfDialog:
    dlg = WhatIfDialog(host, start, horizon)
    if modal:
        wait_modal(host.root, dlg.win)
    return dlg
