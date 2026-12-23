"""What-if scratch edits for the Projections tab (§7).

``rows``, ``parse_cell`` and ``scratch`` are pure (they work on a snapshot);
``apply`` is the shell step that writes the edits to the database.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from budgetbuddy.errors import ValidationError
from budgetbuddy.model import Store
from budgetbuddy.money import format_money, parse_money
from budgetbuddy.projection import (
    _in_range,
    _month_at,
    _shown,
    rolled_balances,
)
from budgetbuddy.snapshot import BudgetData, amount_in_effect, with_edits


@dataclass(frozen=True)
class WhatIfRow:
    entity_id: int
    name: str
    kind: str
    field: str  # "amount" or "balance"
    effective: str  # amount: max(start, start_month); balance: the new balance_as_of
    value: int | None  # cents; None = card on auto
    note: str = ""

    @property
    def label(self) -> str:
        if self.field == "balance":
            return f"{self.name} (balance)"
        return f"{self.name} (payment)" if self.kind in ("loan", "card") else self.name

    def display(self, value: int | None = None, *, edited: bool = False) -> str:
        v = self.value if not edited else value
        if v is None:
            return ""
        return format_money(v)


def rows(data: BudgetData, start: str, horizon: int) -> list[WhatIfRow]:
    """Return the What-if rows: every entity shown and every account in range in the horizon.

    Args:
        data: the saved data.
        start: the projection start; amounts and balances are taken at
            ``max(start, entity's start month)``.
        horizon: number of months the projection covers.

    Returns:
        Amount rows (income, expenses, loans, cards) then balance rows (accounts).
    """
    months = [_month_at(start, i) for i in range(horizon)]
    last = months[-1]
    out: list[WhatIfRow] = []
    order = {"income": 0, "expense": 1, "loan": 2, "card": 3, "checking": 4}
    ordered = sorted(data.entities, key=lambda x: (order.get(x.kind, 9), x.name.casefold(), x.id))
    for e in ordered:
        if e.kind in ("expense", "income", "loan", "card") and any(_shown(e, m) for m in months):
            eff = max(start, e.start_month)
            history = data.amounts.get(e.id, ())
            later = next((m for m, _ in history if m > eff), None)
            note = f"a later change from {later} still applies" if later and later <= last else ""
            out.append(WhatIfRow(e.id, e.name, e.kind, "amount", eff, amount_in_effect(history, eff), note))
    rolled = {m: rolled_balances(data, m) for m in {max(start, e.start_month) for e in data.entities}}
    for e in ordered:
        if e.kind in ("checking", "loan", "card") and any(_in_range(e, m) for m in months):
            eff = max(start, e.start_month)  # balance carried forward to that month
            out.append(WhatIfRow(e.id, e.name, e.kind, "balance", eff, rolled[eff].get(e.id, e.balance or 0)))
    return out


def parse_cell(row: WhatIfRow, text: str) -> int | None:
    """Validate one What-if cell with the §4.0d rules; raises ValidationError."""
    if row.field == "balance":
        return parse_money(text, allow_negative=True)
    if row.kind == "card":
        return parse_money(text, allow_blank=True)  # blank = auto (§4.1)
    if not str(text).strip():
        raise ValidationError("Amount is required.")
    return parse_money(text)


def scratch(
    data: BudgetData, edits: Mapping[tuple[int, str], tuple[WhatIfRow, int | None]]
) -> tuple[BudgetData, frozenset[int]]:
    """Return the What-if scratch copy of ``data`` and the accounts whose balance was typed.

    Args:
        data: the saved data; it is not changed.
        edits: (entity id, field) -> (its row, the new cents value; None = card Auto).

    Returns:
        The edited copy, and the ids to pass to ``simulate(..., typed=...)`` so a typed
        balance is the start balance as typed.
    """
    amounts = {r.entity_id: (r.effective, v) for (_, f), (r, v) in edits.items() if f == "amount"}
    balances = {r.entity_id: v or 0 for (_, f), (r, v) in edits.items() if f == "balance"}
    return with_edits(data, amounts, balances), frozenset(balances)


def apply(store: Store, edits: dict[tuple[int, str], tuple[WhatIfRow, int | None]]) -> list[str]:
    """Save the edits in one transaction (all or nothing, §8).

    Amounts follow §4.0c (an unchanged value writes no row); changed balances get
    ``balance_as_of`` = the row's effective month. A ``target_month`` that the new
    ``balance_as_of`` passes is cleared (§4.2); the returned messages say so.
    """
    told: list[str] = []
    conn = store.conn
    try:
        for (eid, f), (row, value) in edits.items():
            if f == "amount":
                store.set_amount(eid, row.effective, value)
        for (eid, f), (row, value) in edits.items():
            if f != "balance":
                continue
            e = store.entity(eid)
            if value == row.value or (value == (e.balance or 0) and e.balance_as_of == row.effective):
                continue  # unchanged from what was shown
            target = e.target_month
            if target and target < row.effective:
                conn.execute(
                    "UPDATE entities SET balance = ?, balance_as_of = ?, target_month = NULL WHERE id = ?",
                    (value or 0, row.effective, eid),
                )
                told.append(f"{e.name}: payoff target {target} cleared (balance is now as of {row.effective}).")
            else:
                conn.execute(
                    "UPDATE entities SET balance = ?, balance_as_of = ? WHERE id = ?",
                    (value or 0, row.effective, eid),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return told
