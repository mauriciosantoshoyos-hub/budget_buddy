"""What-if scratch edits for the Projections tab (§7)."""

from __future__ import annotations

from dataclasses import dataclass

from budgetbuddy.errors import ValidationError
from budgetbuddy.model import Store
from budgetbuddy.money import format_money, parse_money
from budgetbuddy.projection import (
    ScratchStore,
    _in_range,
    _month_at,
    _shown,
    rolled_balances,
)


@dataclass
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


def rows(store: Store, start: str, horizon: int) -> list[WhatIfRow]:
    """Every entity shown and every account in range in some month of the horizon."""
    months = [_month_at(start, i) for i in range(horizon)]
    last = months[-1]
    out: list[WhatIfRow] = []
    order = {"income": 0, "expense": 1, "loan": 2, "card": 3, "checking": 4}
    for e in sorted(store.entities(), key=lambda x: (order.get(x.kind, 9), x.name.casefold(), x.id)):
        if e.kind in ("expense", "income", "loan", "card") and any(_shown(e, m) for m in months):
            eff = max(start, e.start_month)
            later = store.conn.execute(
                "SELECT MIN(effective_month) FROM amount_history WHERE entity_id = ? AND effective_month > ?",
                (e.id, eff),
            ).fetchone()[0]
            note = f"a later change from {later} still applies" if later and later <= last else ""
            out.append(WhatIfRow(e.id, e.name, e.kind, "amount", eff, store.amount_in_effect(e.id, eff), note))
    rolled = {m: rolled_balances(store, m) for m in {max(start, e.start_month) for e in store.entities()}}
    for e in sorted(store.entities(), key=lambda x: (order.get(x.kind, 9), x.name.casefold(), x.id)):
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


def scratch(store: Store, edits: dict[tuple[int, str], tuple[WhatIfRow, int | None]]) -> ScratchStore:
    amounts = {r.entity_id: (r.effective, v) for (_, f), (r, v) in edits.items() if f == "amount"}
    balances = {r.entity_id: v or 0 for (_, f), (r, v) in edits.items() if f == "balance"}
    return ScratchStore(store, amounts, balances)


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
