"""Daily projection. Never uses the clock."""

from __future__ import annotations

from dataclasses import dataclass, field

from budgetbuddy.model import Entity, Store
from budgetbuddy.money import interest_cents
from budgetbuddy.months import add_months, clamp_day, last_day, parse_month
from budgetbuddy.monthview import amount_for, attach_kinds, card_charges_total


@dataclass
class DayPoint:
    month: str
    day: int
    checking: dict[int, int]
    debts: dict[int, int]


@dataclass
class Warning:
    kind: str
    message: str
    month: str
    day: int | None = None


@dataclass
class Payoff:
    entity_id: int
    name: str
    text: str


@dataclass
class Simulation:
    start: str
    horizon: int
    points: list[DayPoint] = field(default_factory=list)
    warnings: list[Warning] = field(default_factory=list)
    payoff: list[Payoff] = field(default_factory=list)
    ended_ids: set[int] = field(default_factory=set)


def _months(start: str, horizon: int) -> list[str]:
    parse_month(start)
    out = [start]
    for i in range(1, horizon):
        try:
            out.append(add_months(start, i))
        except Exception:
            year = int(out[-1][:4]) + (int(out[-1][5:7]) // 12)
            month = int(out[-1][5:7]) % 12 + 1
            if int(out[-1][5:7]) == 12:
                year = int(out[-1][:4]) + 1
                month = 1
            else:
                year = int(out[-1][:4])
                month = int(out[-1][5:7]) + 1
            out.append(f"{year:04d}-{month:02d}")
    return out[:horizon]


def simulate(store: Store, start_month: str, horizon: int) -> Simulation:
    start_month = parse_month(start_month)
    months = _months(start_month, horizon)
    entities = [attach_kinds(store, e) for e in store.entities()]
    checking = {e.id: (e.balance or 0) for e in entities if e.kind == "checking"}
    debts = {e.id: (e.balance or 0) for e in entities if e.kind in ("loan", "card")}
    sim = Simulation(start=start_month, horizon=horizon)
    prev_due_balance = dict(debts)

    def in_month(ent: Entity, month: str) -> bool:
        return ent.is_in_range(month)

    for month in months:
        year, mon = int(month[:4]), int(month[5:7])
        last = last_day(year, mon)
        charges_by_card: dict[int, int] = {}
        for ent in entities:
            if ent.kind == "expense" and ent.extra.get("pay_from_kind") == "card" and ent.is_shown(month):
                amt = store.amount_in_effect(ent.id, month) or 0
                if ent.pay_from:
                    charges_by_card[ent.pay_from] = charges_by_card.get(ent.pay_from, 0) + amt
        for day in range(1, last + 1):
            if day == 1:
                for cid, amt in charges_by_card.items():
                    if cid in debts:
                        debts[cid] += amt
            for ent in entities:
                if not in_month(ent, month):
                    continue
                if ent.kind == "income" and clamp_day(year, mon, ent.deposit_day or 1) == day and ent.is_shown(month):
                    amt = store.amount_in_effect(ent.id, month) or 0
                    if ent.deposit_to in checking:
                        checking[ent.deposit_to] += amt
            for ent in entities:
                if ent.kind not in ("loan", "card") or not in_month(ent, month):
                    continue
                due = clamp_day(year, mon, ent.due_day or 1)
                if due != day:
                    continue
                bal = debts.get(ent.id, 0)
                if bal > 0:
                    first = month == start_month or not any(
                        e.id == ent.id and e.is_in_range(add_months(start_month, -1) if start_month > "1900-01" else start_month)
                        for e in [ent]
                    )
                    carried = prev_due_balance.get(ent.id, bal)
                    if ent.kind == "card":
                        interest_on = carried if carried > 0 else 0
                    else:
                        interest_on = bal if bal > 0 else 0
                    extra = interest_cents(interest_on, ent.apr or "0")
                    debts[ent.id] = bal + extra
                    bal = debts[ent.id]
                payment = amount_for(store, ent, month) or 0
                if bal < 0:
                    payment = 0
                else:
                    payment = max(0, min(payment, bal))
                if ent.pay_from in checking:
                    checking[ent.pay_from] -= payment
                    if checking[ent.pay_from] < 0:
                        sim.warnings.append(
                            Warning(
                                kind="overdraft",
                                message=f"{store.entity(ent.pay_from).name} below $0",
                                month=month,
                                day=day,
                            )
                        )
                debts[ent.id] = bal - payment
                prev_due_balance[ent.id] = debts[ent.id]
                if ent.kind == "card" and ent.card_limit and debts[ent.id] > ent.card_limit:
                    sim.warnings.append(
                        Warning(
                            kind="over_limit",
                            message=f"{ent.name} over limit",
                            month=month,
                            day=day,
                        )
                    )
            for ent in entities:
                if ent.kind != "expense" or not ent.is_shown(month):
                    continue
                if ent.extra.get("pay_from_kind") != "checking":
                    continue
                if clamp_day(year, mon, ent.due_day or 1) != day:
                    continue
                amt = store.amount_in_effect(ent.id, month) or 0
                if ent.pay_from in checking:
                    checking[ent.pay_from] -= amt
                    if checking[ent.pay_from] < 0:
                        sim.warnings.append(
                            Warning(
                                kind="overdraft",
                                message=f"{store.entity(ent.pay_from).name} below $0",
                                month=month,
                                day=day,
                            )
                        )
            sim.points.append(
                DayPoint(month=month, day=day, checking=dict(checking), debts=dict(debts))
            )

    sim.payoff = _payoff(store, entities, start_month, debts)
    return sim


def _payoff(store: Store, entities: list[Entity], start: str, end_balances: dict[int, int]) -> list[Payoff]:
    out = []
    for ent in entities:
        if ent.kind not in ("loan", "card"):
            continue
        if not ent.is_in_range(start) and (ent.end_month or "2999-12") < start:
            continue
        bal = end_balances.get(ent.id, ent.balance or 0)
        if bal <= 0:
            out.append(Payoff(ent.id, ent.name, "Paid off" if ent.kind == "loan" else "Paid in full"))
            continue
        payment = amount_for(store, ent, start) or 0
        monthly_int = interest_cents(max(bal, 0), ent.apr or "0")
        charges = card_charges_total(store, ent.id, start) if ent.kind == "card" else 0
        if ent.kind == "loan" and payment <= monthly_int:
            out.append(Payoff(ent.id, ent.name, "Never (payment ≤ interest)"))
        elif ent.kind == "card" and payment <= charges + monthly_int:
            out.append(Payoff(ent.id, ent.name, "Never (payment ≤ interest)"))
        else:
            out.append(Payoff(ent.id, ent.name, "> 30 years"))
    return out
