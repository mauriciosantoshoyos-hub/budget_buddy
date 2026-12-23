"""Projections tab: projection start, horizon, charts, warnings, payoff, What-if (§7)."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from budgetbuddy.money import format_money
from budgetbuddy.months import surrounding_months
from budgetbuddy.prefs import HORIZONS, save_prefs
from budgetbuddy.projection import simulate
from budgetbuddy.snapshot import load
from budgetbuddy.ui.charts import ChartCanvas, daily_series
from budgetbuddy.ui.dialogs import table_with_scroll, text_with_scroll


def unique_names(names: dict[int, str]) -> dict[int, str]:
    """Chart legend names; two accounts with the same name get their id appended."""
    seen: dict[str, int] = {}
    for nm in names.values():
        seen[nm.casefold()] = seen.get(nm.casefold(), 0) + 1
    return {i: (nm if seen[nm.casefold()] == 1 else f"{nm} (#{i})") for i, nm in names.items()}


def payoff_table(parent: tk.Misc, columns: tuple[tuple[str, str, int, str], ...], height: int = 6):
    cols = tuple(c[0] for c in columns)
    hold, tree = table_with_scroll(parent, columns=cols, show="headings", height=height)
    for c, title, w, anchor in columns:
        tree.heading(c, text=title, anchor=anchor)  # type: ignore[arg-type]
        tree.column(c, width=w, anchor=anchor, stretch=anchor == "w")  # type: ignore[arg-type]
    return hold, tree


class ProjPane:
    def __init__(self, host) -> None:
        self.host = host
        self.tab = host.proj_tab
        for child in list(self.tab.winfo_children()):
            child.destroy()
        self._seen_selected = host.selected_month
        self.start: str | None = host.selected_month
        self.sim = None
        top = ttk.Frame(self.tab)
        top.pack(fill="x")
        ttk.Label(top, text="Projection start").pack(side="left")
        self.start_var = tk.StringVar(value=self.start or "")
        self.start_box = ttk.Combobox(top, textvariable=self.start_var, state="readonly", width=8)
        self.start_box.pack(side="left", padx=(6, 14))
        self.start_box.bind("<<ComboboxSelected>>", lambda e: self._on_start())
        host.tooltips.attach(
            self.start_box,
            "First month of the projection. Resets to the selected month when that changes.",
        )
        ttk.Label(top, text="Horizon").pack(side="left")
        self.horizon_var = tk.StringVar(value=str(host.prefs.get("horizon") or 12))
        box = ttk.Combobox(top, textvariable=self.horizon_var, values=[str(h) for h in HORIZONS], state="readonly", width=4)
        box.pack(side="left", padx=6)
        box.bind("<<ComboboxSelected>>", lambda e: self._on_horizon())
        ttk.Label(top, text="months").pack(side="left")
        host.tooltips.attach(box, "How many months to project (3 / 6 / 12 / 24).")
        self.btn_whatif = ttk.Button(top, text="What-if…", command=self.open_whatif)
        self.btn_whatif.pack(side="right")
        host.tooltips.attach(
            self.btn_whatif,
            "Try different amounts and balances against the baseline. Nothing is saved until Apply.",
        )
        self.summary_var = tk.StringVar()
        self.summary = ttk.Label(self.tab, textvariable=self.summary_var, justify="left")
        self.summary.pack(fill="x", pady=(6, 0))
        self.summary.bind("<Configure>", lambda e: self.summary.configure(wraplength=max(200, e.width - 8)))
        host.tooltips.attach(self.summary, "Totals over the whole horizon, from the same day-by-day run as the charts.")
        panes = ttk.PanedWindow(self.tab, orient=tk.VERTICAL)
        panes.pack(fill="both", expand=True, pady=(6, 0))
        charts = ttk.Frame(panes)
        self.chart_checking = ChartCanvas(charts, host.appearance, title="Checking", height=150)
        self.chart_checking.pack(fill="both", expand=True, pady=(0, 4))
        self.chart_debt = ChartCanvas(charts, host.appearance, title="Total debt", height=150)
        self.chart_debt.pack(fill="both", expand=True)
        panes.add(charts, weight=3)
        by_month = ttk.Frame(panes)
        ttk.Label(by_month, text="By month").pack(anchor="w")
        month_hold, self.month_tree = payoff_table(
            by_month,
            (
                ("month", "Month", 80, "w"),
                ("income", "Income", 100, "e"),
                ("bills", "Bills", 110, "e"),
                ("debt_paid", "Debt paid", 110, "e"),
                ("net", "Net", 100, "e"),
                ("charged", "On cards", 110, "e"),
                ("interest", "Interest", 90, "e"),
                ("checking_low", "Low", 110, "e"),
                ("checking_end", "Checking", 110, "e"),
                ("debt_end", "Debt", 120, "e"),
            ),
            height=6,
        )
        month_hold.pack(fill="both", expand=True)
        host.tooltips.attach(
            self.month_tree,
            "Bills = paid from checking. On cards = charged to cards. Net = income − bills − debt paid. "
            "Low / Checking = lowest and month-end total checking. Debt = month-end card + loan balances. "
                        "Red rows: checking goes below $0 that month.",
        )
        panes.add(by_month, weight=2)
        lower = ttk.Frame(panes)
        lower.columnconfigure(0, weight=1)
        lower.columnconfigure(1, weight=1)
        lower.rowconfigure(1, weight=1)
        ttk.Label(lower, text="Warnings").grid(row=0, column=0, sticky="w")
        ttk.Label(lower, text="Payoff").grid(row=0, column=1, sticky="w", padx=(8, 0))
        warn_hold, self.warn = text_with_scroll(lower, height=6, wrap="none")
        warn_hold.grid(row=1, column=0, sticky="nsew")
        host.appearance.style_widget(self.warn)
        self.warn.configure(font=host.appearance.fonts["default"])
        pay_hold, self.payoff_tree = payoff_table(
            lower,
            (
                ("name", "Name", 150, "w"),
                ("start_bal", "Start", 110, "e"),
                ("balance", "Current", 110, "e"),
                ("end_bal", "End", 110, "e"),
                ("apr", "APR", 70, "e"),
                ("payment", "Payment", 110, "e"),
                ("avg_paid", "Avg. paid", 100, "e"),
                ("payoff", "Payoff", 150, "w"),
                ("left", "Months", 85, "e"),
                ("int_mo", "Int./mo", 90, "e"),
                ("int_total", "Total int.", 120, "e"),
            ),
        )
        host.tooltips.attach(
            self.payoff_tree,
            "Start: balance as entered (as of its month). Current: balance at the projection start. "
            "End: balance at the end of the horizon. Payment: the set payment in the first month "
            "(* = it changes later). Avg. paid: average really paid per month until payoff. Months: payments left. Int./mo: interest in the first projected month. Total int.: interest "
            "until the balance reaches $0 (— when it never does).",
        )
        pay_hold.grid(row=1, column=1, sticky="nsew", padx=(8, 0))
        panes.add(lower, weight=2)
        self.refresh()

    # -- controls -----------------------------------------------------------
    def _sync_start(self) -> None:
        sel = self.host.selected_month
        if sel != self._seen_selected or self.start is None:
            self._seen_selected = sel
            self.start = sel  # §7: resets whenever the selected month changes
        if sel:
            self.start_box["values"] = surrounding_months(sel, 12)
        self.start_var.set(self.start or "")

    def _on_start(self) -> None:
        value = self.start_var.get()
        if value:
            self.start = value
            self.refresh()

    def _on_horizon(self) -> None:
        try:
            h = int(self.horizon_var.get())
        except ValueError:
            return
        if h not in HORIZONS:
            return
        self.host.prefs["horizon"] = h
        save_prefs(self.host.prefs)
        self.refresh()

    @property
    def horizon(self) -> int:
        return int(self.host.prefs.get("horizon") or 12)

    def open_whatif(self) -> None:
        if not self.start:
            return
        from budgetbuddy.ui.whatif_dialog import whatif_dialog

        whatif_dialog(self.host, self.start, self.horizon)

    # -- drawing ------------------------------------------------------------
    def refresh(self) -> None:
        self._sync_start()
        if not self.start:
            return
        sim = simulate(load(self.host.store), self.start, self.horizon)
        self.sim = sim
        checking, debt, labels = daily_series(sim.points, unique_names(sim.checking_names))
        self.chart_checking.redraw(checking, labels=labels)
        self.chart_debt.redraw({"Total debt": list(debt)}, labels=labels)
        self.warn.configure(state="normal")
        self.warn.delete("1.0", "end")
        self.warn.insert("1.0", "\n".join(w.message for w in sim.warnings) or "No warnings.")
        self.warn.configure(state="disabled")
        self._fill_summary(sim)
        self.month_tree.tag_configure("negative", foreground=self.host.appearance.palette()["warn"])
        self.month_tree.delete(*self.month_tree.get_children())
        for row in sim.months:
            self.month_tree.insert(
                "",
                "end",
                values=(
                    row.month,
                    format_money(row.income),
                    format_money(row.bills),
                    format_money(row.debt_paid),
                    format_money(row.net),
                    format_money(row.charged),
                    format_money(row.interest),
                    format_money(row.checking_low),
                    format_money(row.checking_end),
                    format_money(row.debt_end),
                ),
                tags=("negative",) if row.checking_low < 0 else (),
            )
        self.payoff_tree.delete(*self.payoff_tree.get_children())
        for p in sim.payoff:
            self.payoff_tree.insert(
                "",
                "end",
                values=(
                    p.name,
                    format_money(p.start_balance),
                    format_money(p.balance),
                    format_money(p.end_balance),
                    f"{p.apr}%",
                    "" if p.payment is None else format_money(p.payment) + (" *" if p.payment_changes else ""),
                    format_money(p.avg_paid),
                    p.text,
                    "" if p.months_left is None else str(p.months_left),
                    format_money(p.interest_month),
                    "—" if p.interest_total is None else format_money(p.interest_total),
                ),
            )

    def _fill_summary(self, sim) -> None:
        rows = sim.months
        if not rows:
            self.summary_var.set("")
            return
        income = sum(r.income for r in rows)
        out = sum(r.bills + r.debt_paid for r in rows)
        interest = sum(r.interest for r in rows)
        low = min(rows, key=lambda r: r.checking_low)
        debt_change = rows[-1].debt_end - sim.start_debt
        paid_off = [p.name for p in sim.payoff if p.months_left and p.text <= rows[-1].month]
        parts = [
            (f"Over {len(rows)} months: income {format_money(income)}, out {format_money(out)}, "
            f"interest {format_money(interest)}."),
            (f"Checking {format_money(sim.start_checking)} → {format_money(rows[-1].checking_end)} "
            f"(lowest {format_money(low.checking_low)} in {low.month})."),
            (f"Debt {format_money(sim.start_debt)} → {format_money(rows[-1].debt_end)} "
            f"({'down' if debt_change <= 0 else 'up'} {format_money(abs(debt_change))})."),
        ]
        if paid_off:
            parts.append("Paid off in this horizon: " + ", ".join(paid_off) + ".")
        self.summary_var.set("  ".join(parts))
