"""Projections tab: horizon, charts, warnings, payoff."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from budgetbuddy.errors import ValidationError
from budgetbuddy.money import format_money
from budgetbuddy.prefs import HORIZONS, save_prefs
from budgetbuddy.projection import simulate
from budgetbuddy.ui.charts import ChartCanvas
from budgetbuddy.ui.dialogs import text_with_scroll


class ProjPane:
    def __init__(self, host) -> None:
        self.host = host
        self.tab = host.proj_tab
        for child in list(self.tab.winfo_children()):
            child.destroy()
        top = ttk.Frame(self.tab)
        top.pack(fill="x")
        ttk.Label(top, text="Horizon").pack(side="left")
        self.horizon_var = tk.StringVar(value=str(host.prefs.get("horizon") or 12))
        box = ttk.Combobox(top, textvariable=self.horizon_var, values=[str(h) for h in HORIZONS], state="readonly", width=4)
        box.pack(side="left", padx=6)
        box.bind("<<ComboboxSelected>>", lambda e: self._on_horizon())
        ttk.Label(top, text="months").pack(side="left")
        host.tooltips.attach(box, "How many months to project (3 / 6 / 12 / 24).")
        self.chart_checking = ChartCanvas(self.tab, host.appearance, height=160)
        self.chart_checking.pack(fill="both", expand=True, pady=4)
        self.chart_debt = ChartCanvas(self.tab, host.appearance, height=160)
        self.chart_debt.pack(fill="both", expand=True, pady=4)
        warn_hold, self.warn = text_with_scroll(self.tab, height=6, wrap="none")
        warn_hold.pack(fill="both", expand=True)
        host.appearance.style_widget(self.warn)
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

    def refresh(self) -> None:
        month = self.host.selected_month
        if not month:
            return
        horizon = int(self.host.prefs.get("horizon") or 12)
        sim = simulate(self.host.store, month, horizon)
        checking_series = {}
        debt_series = {"Total debt": []}
        labels = []
        ids = set()
        for p in sim.points:
            if p.day != 1 and p is not sim.points[-1]:
                continue
            labels.append(f"{p.month}-{p.day:02d}")
            for cid, bal in p.checking.items():
                checking_series.setdefault(cid, []).append(bal)
                ids.add(cid)
            debt_series["Total debt"].append(sum(p.debts.values()))
        names = {}
        for cid in checking_series:
            try:
                names[cid] = self.host.store.entity(cid).name
            except ValidationError:
                names[cid] = str(cid)
        named = {names[k]: v for k, v in checking_series.items()}
        self.chart_checking.redraw(named)
        self.chart_debt.redraw(debt_series)
        self.warn.configure(state="normal")
        self.warn.delete("1.0", "end")
        lines = [
            f"{w.label}: {w.text} ({w.start}" + ("" if w.end == w.start else f" – {w.end}") + ")"
            for w in sim.warnings
        ]
        for p in sim.payoff:
            lines.append(f"{p.name}: {p.text}")
        self.warn.insert("1.0", "\n".join(lines) or "No warnings.")
        self.warn.configure(state="disabled")
        _ = format_money
