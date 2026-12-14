"""Projections tab: projection start, horizon, charts, warnings, payoff, What-if (§7)."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from budgetbuddy.money import format_money
from budgetbuddy.months import surrounding_months
from budgetbuddy.prefs import HORIZONS, save_prefs
from budgetbuddy.projection import simulate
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
        panes = ttk.PanedWindow(self.tab, orient=tk.VERTICAL)
        panes.pack(fill="both", expand=True, pady=(6, 0))
        charts = ttk.Frame(panes)
        self.chart_checking = ChartCanvas(charts, host.appearance, title="Checking", height=150)
        self.chart_checking.pack(fill="both", expand=True, pady=(0, 4))
        self.chart_debt = ChartCanvas(charts, host.appearance, title="Total debt", height=150)
        self.chart_debt.pack(fill="both", expand=True)
        panes.add(charts, weight=3)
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
                ("balance", "Balance", 110, "e"),
                ("apr", "APR", 70, "e"),
                ("payment", "Payment", 110, "e"),
                ("payoff", "Payoff", 190, "w"),
            ),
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
        sim = simulate(self.host.store, self.start, self.horizon)
        self.sim = sim
        checking, debt, labels = daily_series(sim.points, unique_names(sim.checking_names))
        self.chart_checking.redraw(checking, labels=labels)
        self.chart_debt.redraw({"Total debt": list(debt)}, labels=labels)
        self.warn.configure(state="normal")
        self.warn.delete("1.0", "end")
        self.warn.insert("1.0", "\n".join(w.message for w in sim.warnings) or "No warnings.")
        self.warn.configure(state="disabled")
        self.payoff_tree.delete(*self.payoff_tree.get_children())
        for p in sim.payoff:
            self.payoff_tree.insert(
                "",
                "end",
                values=(
                    p.name,
                    format_money(p.balance),
                    f"{p.apr}%",
                    "" if p.payment is None else format_money(p.payment),
                    p.text,
                ),
            )
