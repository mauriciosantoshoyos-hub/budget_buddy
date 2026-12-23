"""Bi-weekly paychecks as income rows, adjusted month by month.

Paychecks come every N days (15 by default), so a month gets one, two or
three. Starting at the first paycheck's month, each paycheck slot of the month
is an open-ended monthly-income row: ``<name>``, ``<name> 2``, ``<name> 3``.
Walking month by month to the final month, a row whose day moves is split at
that month (same name, new deposit day) and a slot with no paycheck that month
is ended; it starts again when a paycheck lands in it. After the final month
the rows carry on into the future with that month's days. Running it again
rebuilds the rows from the first month on; earlier months are kept.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from budgetbuddy.errors import ValidationError
from budgetbuddy.model import Entity, Store
from budgetbuddy.money import format_money
from budgetbuddy.months import (
    add_months,
    clamp_day,
    month_before,
    parse_month,
    split_month,
)
from budgetbuddy.undo import capture, restore

INTERVAL_DAYS = 15
DEFAULT_MONTHS = 12
MAX_SLOTS = 9
_SLOT_RE = re.compile(r"^(?P<base>.*\S) (?P<n>[2-9])$")


@dataclass(frozen=True)
class Plan:
    base: str
    first: date
    amount: int | None
    every: int
    final: str  # last month adjusted (YYYY-MM)
    type_id: int
    deposit_to: int | None
    category: str | None = None


def month_of(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def months_between(start: str, end: str) -> list[str]:
    out, m = [], start
    while m <= end:
        out.append(m)
        m = add_months(m, 1)
    return out


def days_by_month(first: date, final: str, every: int = INTERVAL_DAYS) -> dict[str, list[int]]:
    """Paycheck days of each month from the first paycheck's month to ``final``."""
    if every < 1:
        raise ValidationError("Days between paychecks must be at least 1.")
    start = month_of(first)
    if final < start:
        raise ValidationError("Final month can't be before the first paycheck.")
    out: dict[str, list[int]] = {m: [] for m in months_between(start, final)}
    year, mon = split_month(final)
    last = date(year, mon, clamp_day(year, mon, 31))
    day = first
    while day <= last:
        out[month_of(day)].append(day.day)
        day += timedelta(days=every)
    return out


def slot_name(base: str, slot: int) -> str:
    return base if slot == 1 else f"{base} {slot}"


def _is_pay(e: Entity) -> bool:
    return e.kind == "income" and e.frequency == "monthly"


def can_calculate(ent: Entity) -> bool:
    return _is_pay(ent)


def base_name(store: Store, ent: Entity) -> str:
    """``Paycheck`` for ``Paycheck 2`` when a ``Paycheck`` row exists, else the name itself."""
    m = _SLOT_RE.match(ent.name)
    if m and any(_is_pay(e) and e.name == m["base"] for e in store.entities()):
        return m["base"]
    return ent.name


def segments(store: Store, name: str) -> list[Entity]:
    """Monthly income rows called ``name``, oldest first."""
    return sorted((e for e in store.entities() if _is_pay(e) and e.name == name), key=lambda e: e.start_month)


def _at(segs: list[Entity], month: str) -> Entity | None:
    return next((e for e in segs if e.is_in_range(month)), None)


def defaults(store: Store, ent: Entity, month: str) -> Plan:
    """Prefill: the viewed month (or the row's start) on the first row's deposit day."""
    base = base_name(store, ent)
    first_segs = segments(store, base)
    start = month if ent.is_in_range(month) else ent.start_month
    ref = _at(first_segs, start) or ent
    year, mon = split_month(start)
    latest = max((e.start_month for i in range(1, MAX_SLOTS + 1) for e in segments(store, slot_name(base, i))),
                 default=start)
    return Plan(
        base=base,
        first=date(year, mon, clamp_day(year, mon, ref.deposit_day or 1)),
        amount=store.amount_in_effect(ref.id, start),
        every=INTERVAL_DAYS,
        final=max(add_months(start, DEFAULT_MONTHS - 1), latest),
        type_id=ref.type_id,
        deposit_to=ref.deposit_to,
        category=ref.category,
    )


def _slot_count(store: Store, plan: Plan, days: dict[str, list[int]]) -> tuple[int, int]:
    """(slots the plan needs, slots to touch including old ones from the first month on).

    Raises ``ValidationError`` when a month would need more than ``MAX_SLOTS``
    rows: ``<name> 10`` and up aren't recognised as slots, so re-runs could
    never end them.
    """
    need = max(len(d) for d in days.values())
    if need > MAX_SLOTS:
        raise ValidationError(
            f"Too many paychecks: a month would get {need} (at most {MAX_SLOTS}). Use more days between paychecks."
        )
    start = month_of(plan.first)
    touch = need
    for i in range(need + 1, MAX_SLOTS + 1):
        if any(e.end_month is None or e.end_month >= start for e in segments(store, slot_name(plan.base, i))):
            touch = i
    return need, touch


def describe(store: Store, plan: Plan) -> str:
    days = days_by_month(plan.first, plan.final, plan.every)
    need, touch = _slot_count(store, plan, days)
    start = month_of(plan.first)
    total = sum(len(d) for d in days.values())
    names = ", ".join(slot_name(plan.base, i) for i in range(1, need + 1))
    three = [f"{m} ({', '.join(map(str, d))})" for m, d in days.items() if len(d) >= 3]
    lines = [
        f"{start} to {plan.final}: {total} paychecks"
        + (f" of {format_money(plan.amount)}" if plan.amount else "")
        + f" in rows {names}.",
        ("Three paychecks in " + ", ".join(three) + ".") if three else "No month gets three paychecks.",
        (
            f"Rows are rebuilt from {start} on (earlier months are kept). "
            f"After {plan.final} they carry on with {plan.final}'s days."
        ),
    ]
    if touch > need:
        lines.append(f"{slot_name(plan.base, touch)} and up end after {month_before(start)}.")
    return "\n".join(lines)


def apply_plan(store: Store, plan: Plan) -> int:
    """Build the rows, all or nothing. Returns how many rows (segments) were created."""
    if not (plan.base or "").strip():
        raise ValidationError("Name cannot be blank.")
    if plan.amount is None or plan.amount <= 0:
        raise ValidationError("Amount per paycheck must be greater than $0.")
    if not plan.deposit_to:
        raise ValidationError("Deposit to is required.")
    final = parse_month(plan.final)
    days = days_by_month(plan.first, final, plan.every)
    need, touch = _slot_count(store, plan, days)
    start = month_of(plan.first)
    conn = store.conn
    before = capture(conn)
    created = 0
    try:
        for slot in range(1, touch + 1):
            name = slot_name(plan.base, slot)
            created += _rebuild_slot(store, plan, name, slot if slot <= need else 0, start, days)
        conn.commit()
    except Exception:
        conn.rollback()
        restore(conn, before)
        raise
    return created


def _rebuild_slot(store: Store, plan: Plan, name: str, slot: int, start: str, days: dict[str, list[int]]) -> int:
    """Rebuild one slot's rows from ``start``; slot 0 just ends the old rows."""
    conn = store.conn
    segs = segments(store, name)
    ref = _at(segs, start) or (segs[-1] if segs else None)
    keep = {  # month notes / Paid from the first month on, put back on the new rows
        (r["month"]): (r["paid"], r["note"])
        for e in segs
        for r in conn.execute(
            "SELECT month, paid, note FROM month_entries WHERE entity_id = ? AND month >= ?", (e.id, start)
        )
    }
    prev = month_before(start)
    for e in segs:
        if e.start_month >= start:
            store.delete_entity(e.id)
        elif e.end_month is None or e.end_month >= start:
            conn.execute("UPDATE entities SET end_month = ? WHERE id = ?", (prev, e.id))
            conn.execute("DELETE FROM amount_history WHERE entity_id = ? AND effective_month >= ?", (e.id, start))
    if not slot:
        return 0
    fields = {
        "type_id": ref.type_id if ref else plan.type_id,
        "name": name,
        "amount": plan.amount,
        "deposit_to": plan.deposit_to,
        "category": plan.category,
        "gnucash_account": ref.gnucash_account if ref else None,
        "notes": ref.notes if ref else None,
    }
    created = 0
    current: tuple[int, int] | None = None  # (entity id, deposit day)
    for month, month_days in days.items():
        day = month_days[slot - 1] if len(month_days) >= slot else None
        if current and current[1] == day:
            continue
        if current:
            conn.execute("UPDATE entities SET end_month = ? WHERE id = ?", (month_before(month), current[0]))
            current = None
        if day is not None:
            ent = store.add_entity({**fields, "start_month": month, "deposit_day": day})
            current = (ent.id, day)
            created += 1
    for month, (paid, note) in keep.items():
        seg = _at(segments(store, name), month)
        if seg is not None and seg.start_month >= start:
            conn.execute(
                "INSERT OR REPLACE INTO month_entries (entity_id, month, paid, note) VALUES (?, ?, ?, ?)",
                (seg.id, month, paid, note),
            )
    return created
