"""Bi-weekly paychecks as income rows, adjusted month by month (§5.2b).

Paychecks come every N days (15 by default), so a month gets one, two or
three. Starting at the first paycheck's month, each paycheck slot of the month
is an open-ended monthly-income row: ``<name>``, ``<name> 2``, ``<name> 3``.
Walking month by month to the final month, a row whose day moves is split at
that month (same name, new deposit day) and a slot with no paycheck that month
is ended; it starts again when a paycheck lands in it. After the final month
the rows carry on into the future with that month's days. Running it again
rebuilds the rows from the first month on; earlier months are kept.

The calculation is pure: :func:`plan_defaults`, :func:`describe_plan` and
:func:`plan_rows` work on a :class:`~budgetbuddy.snapshot.BudgetData` and the
user's :class:`Plan`, and return new values. :func:`apply_plan` is the shell:
it loads the snapshot, asks for the :class:`RowPlan` and writes it, all or
nothing. ``defaults`` / ``describe`` / ``base_name`` / ``segments`` are thin
shell wrappers that load the snapshot for the dialog.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from types import MappingProxyType
from typing import Any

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
from budgetbuddy.snapshot import BudgetData, amount_in_effect, load
from budgetbuddy.undo import capture, restore

INTERVAL_DAYS = 15
DEFAULT_MONTHS = 12
# "<name> 10" and up don't match _SLOT_RE, so re-runs could never end them.
MAX_SLOTS = 9
_SLOT_RE = re.compile(r"^(?P<base>.*\S) (?P<n>[2-9])$")

Days = Mapping[str, tuple[int, ...]]
"""Month (``YYYY-MM``) -> its paycheck days, in date order."""


@dataclass(frozen=True)
class Plan:
    """What the user asks for in the Bi-weekly dialog (or its prefill).

    base: name of the first slot's row; later slots add " 2", " 3" ….
    first: date of the first paycheck; rows are rebuilt from its month on.
    amount: cents per paycheck; None when the row had no amount in effect.
    every: days between paychecks.
    final: last month adjusted (``YYYY-MM``); later months keep its days.
    type_id: entity type of new rows when the slot has no older row to copy.
    deposit_to: checking account every new row deposits to.
    category: category of every new row.
    """

    base: str
    first: date
    amount: int | None
    every: int
    final: str
    type_id: int
    deposit_to: int | None
    category: str | None = None


@dataclass(frozen=True)
class NewRow:
    """One income row (segment) to add.

    fields: the ``Store.add_entity`` fields, ``start_month`` and ``deposit_day`` included.
    end_month: its last month, set right after the add; None when it carries on.
    """

    fields: Mapping[str, Any]
    end_month: str | None


@dataclass(frozen=True)
class CarriedNote:
    """A month's Paid/Due and note moved from an old row onto a new one.

    row: index of the new row in :attr:`SlotPlan.create`.
    month: the month (``YYYY-MM``) the status and note belong to.
    paid: the stored Paid/Due value (None when unset).
    note: the stored this-month note (None when unset).
    """

    row: int
    month: str
    paid: int | None
    note: str | None


@dataclass(frozen=True)
class SlotPlan:
    """What happens to one slot's rows (``<name>``, ``<name> 2`` …).

    name: the slot's row name.
    delete: ids of old rows starting in or after the first month: deleted.
    end: ids of older rows still running in the first month: they end the
        month before, and their amounts from the first month on are dropped.
    create: the new rows, oldest first (empty for a slot no month needs any more).
    notes: Paid/Due and notes from the first month on, put on the new rows.
    """

    name: str
    delete: tuple[int, ...]
    end: tuple[int, ...]
    create: tuple[NewRow, ...]
    notes: tuple[CarriedNote, ...]


@dataclass(frozen=True)
class RowPlan:
    """Everything :func:`apply_plan` writes, worked out from a snapshot.

    start: the first paycheck's month; rows are rebuilt from here on.
    days: each month's paycheck days, start to final month.
    amount: cents per paycheck.
    need: slots some month needs.
    slots: one entry per slot touched, slot 1 first (old extra slots last).
    """

    start: str
    days: Days
    amount: int
    need: int
    slots: tuple[SlotPlan, ...]

    @property
    def created(self) -> int:
        """How many rows (segments) the plan adds."""
        return sum(len(s.create) for s in self.slots)

    @property
    def totals(self) -> Mapping[str, int]:
        """Month -> income from paychecks that month (cents)."""
        return MappingProxyType({m: len(d) * self.amount for m, d in self.days.items()})


def month_of(day: date) -> str:
    """Return the ``YYYY-MM`` month that ``day`` falls in."""
    return f"{day.year:04d}-{day.month:02d}"


def months_between(start: str, end: str) -> tuple[str, ...]:
    """Return every month from ``start`` to ``end``, both included (empty when end < start)."""
    out: list[str] = []
    m = start
    while m <= end:
        out.append(m)
        m = add_months(m, 1)
    return tuple(out)


def days_by_month(first: date, final: str, every: int = INTERVAL_DAYS) -> Days:
    """Paycheck days of each month from the first paycheck's month to ``final``.

    Args:
        first: date of the first paycheck.
        final: last month to list (``YYYY-MM``).
        every: days between paychecks.

    Returns:
        Month -> its paycheck days in order; a month with none maps to ``()``.

    Raises:
        ValidationError: ``every`` is below 1 or ``final`` is before ``first``'s month.
    """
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
    return MappingProxyType({m: tuple(d) for m, d in out.items()})


def slot_name(base: str, slot: int) -> str:
    """Return the row name of paycheck ``slot`` (1 = ``base``, 2 = ``base 2`` …)."""
    return base if slot == 1 else f"{base} {slot}"


def _is_pay(e: Entity) -> bool:
    return e.kind == "income" and e.frequency == "monthly"


def can_calculate(ent: Entity) -> bool:
    """True when ``ent`` (with its kind attached) is a monthly income the dialog can build."""
    return _is_pay(ent)


def base_name_of(data: BudgetData, ent: Entity) -> str:
    """Return the series name of ``ent``.

    Args:
        data: the snapshot whose monthly incomes are searched.
        ent: the selected income row.

    Returns:
        ``Paycheck`` for ``Paycheck 2`` when a ``Paycheck`` row exists, else ``ent``'s own name.
    """
    m = _SLOT_RE.match(ent.name)
    if m and any(_is_pay(e) and e.name == m["base"] for e in data.entities):
        return m["base"]
    return ent.name


def segments_of(data: BudgetData, name: str) -> tuple[Entity, ...]:
    """Return the monthly income rows called ``name`` in ``data``, oldest start month first."""
    return tuple(sorted((e for e in data.entities if _is_pay(e) and e.name == name), key=lambda e: e.start_month))


def _at(segs: tuple[Entity, ...], month: str) -> Entity | None:
    return next((e for e in segs if e.is_in_range(month)), None)


def plan_defaults(data: BudgetData, ent: Entity, month: str) -> Plan:
    """Prefill the dialog: the viewed month (or the row's start) on the first row's deposit day.

    Args:
        data: the snapshot the rows and amounts are read from.
        ent: the selected income row.
        month: the month on screen.

    Returns:
        The prefilled plan; ``final`` is 12 months on, or later to cover rows already built.
    """
    base = base_name_of(data, ent)
    start = month if ent.is_in_range(month) else ent.start_month
    ref = _at(segments_of(data, base), start) or ent
    year, mon = split_month(start)
    latest = max(
        (e.start_month for i in range(1, MAX_SLOTS + 1) for e in segments_of(data, slot_name(base, i))),
        default=start,
    )
    return Plan(
        base=base,
        first=date(year, mon, clamp_day(year, mon, ref.deposit_day or 1)),
        amount=amount_in_effect(data.amounts.get(ref.id, ()), start),
        every=INTERVAL_DAYS,
        final=max(add_months(start, DEFAULT_MONTHS - 1), latest),
        type_id=ref.type_id,
        deposit_to=ref.deposit_to,
        category=ref.category,
    )


def _slot_count(data: BudgetData, plan: Plan, days: Days) -> tuple[int, int]:
    """Return (slots the plan needs, slots to touch including old ones from the first month on).

    Raises:
        ValidationError: a month would need more than ``MAX_SLOTS`` rows.
    """
    need = max(len(d) for d in days.values())
    if need > MAX_SLOTS:
        raise ValidationError(
            f"Too many paychecks: a month would get {need} (at most {MAX_SLOTS}). Use more days between paychecks."
        )
    start = month_of(plan.first)
    touch = need
    for i in range(need + 1, MAX_SLOTS + 1):
        if any(e.end_month is None or e.end_month >= start for e in segments_of(data, slot_name(plan.base, i))):
            touch = i
    return need, touch


def describe_plan(data: BudgetData, plan: Plan) -> str:
    """Return the dialog's live preview of ``plan``.

    Args:
        data: the snapshot, for the old rows the plan would end.
        plan: what the user entered.

    Returns:
        A few lines: paycheck count and rows used, months with three paychecks,
        what is rebuilt, and which old extra rows end.

    Raises:
        ValidationError: the days or the slot count are invalid (see :func:`days_by_month`).
    """
    days = days_by_month(plan.first, plan.final, plan.every)
    need, touch = _slot_count(data, plan, days)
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


def _slot_spans(days: Days, slot: int) -> tuple[tuple[str, int, str | None], ...]:
    """Return (start month, deposit day, end month or None) of each row ``slot`` needs.

    A row runs while the slot's day stays the same; a month without that
    paycheck ends it, and the slot starts again when a paycheck lands in it.
    """
    spans: list[tuple[str, int, str | None]] = []
    current: tuple[str, int] | None = None  # (start month, day) of the open row
    for month, month_days in days.items():
        day = month_days[slot - 1] if len(month_days) >= slot else None
        if current is not None and current[1] == day:
            continue
        if current is not None:
            spans.append((current[0], current[1], month_before(month)))
            current = None
        if day is not None:
            current = (month, day)
    if current is not None:
        spans.append((current[0], current[1], None))
    return tuple(spans)


def _carried_notes(
    data: BudgetData, segs: tuple[Entity, ...], start: str, spans: tuple[tuple[str, int, str | None], ...]
) -> tuple[CarriedNote, ...]:
    """Paid/Due and notes of ``segs`` from ``start`` on, each on the new row covering its month.

    When two old rows have an entry for the same month the later-starting one
    wins, as both can't be shown that month anyway. A month no new row covers
    loses its entry.
    """
    seg_ids = {e.id for e in segs}
    order = {e.id: i for i, e in enumerate(segs)}
    keep: dict[str, tuple[int | None, str | None]] = {}
    for (eid, month), entry in sorted(data.month_entries.items(), key=lambda kv: (order.get(kv[0][0], -1), kv[0][1])):
        if eid in seg_ids and month >= start:
            keep[month] = (entry.paid, entry.note)
    out: list[CarriedNote] = []
    for month, (paid, note) in sorted(keep.items()):
        row = next(
            (i for i, (s, _d, e) in enumerate(spans) if s <= month and (e is None or month <= e)),
            None,
        )
        if row is not None:
            out.append(CarriedNote(row, month, paid, note))
    return tuple(out)


def _slot_plan(data: BudgetData, plan: Plan, name: str, slot: int, start: str, days: Days) -> SlotPlan:
    """Plan one slot's rows from ``start``; slot 0 just ends or deletes the old rows."""
    segs = segments_of(data, name)
    ref = _at(segs, start) or (segs[-1] if segs else None)
    delete = tuple(e.id for e in segs if e.start_month >= start)
    end = tuple(e.id for e in segs if e.start_month < start and (e.end_month is None or e.end_month >= start))
    if not slot:
        return SlotPlan(name, delete, end, (), ())
    fields = {
        "type_id": ref.type_id if ref else plan.type_id,
        "name": name,
        "amount": plan.amount,
        "deposit_to": plan.deposit_to,
        "category": plan.category,
        "gnucash_account": ref.gnucash_account if ref else None,
        "notes": ref.notes if ref else None,
    }
    spans = _slot_spans(days, slot)
    create = tuple(
        NewRow(MappingProxyType({**fields, "start_month": s, "deposit_day": d}), e) for s, d, e in spans
    )
    return SlotPlan(name, delete, end, create, _carried_notes(data, segs, start, spans))


def plan_rows(data: BudgetData, plan: Plan) -> RowPlan:
    """Work out every row change for ``plan`` (pure).

    Args:
        data: the snapshot holding the old rows, their amounts and month entries.
        plan: what the user entered.

    Returns:
        The :class:`RowPlan` for :func:`apply_plan` to write.

    Raises:
        ValidationError: a blank name, an amount of $0 or less, no deposit
            account, a bad final month or days, or too many slots.
    """
    if not (plan.base or "").strip():
        raise ValidationError("Name cannot be blank.")
    if plan.amount is None or plan.amount <= 0:
        raise ValidationError("Amount per paycheck must be greater than $0.")
    if not plan.deposit_to:
        raise ValidationError("Deposit to is required.")
    final = parse_month(plan.final)
    days = days_by_month(plan.first, final, plan.every)
    need, touch = _slot_count(data, plan, days)
    start = month_of(plan.first)
    slots = tuple(
        _slot_plan(data, plan, slot_name(plan.base, slot), slot if slot <= need else 0, start, days)
        for slot in range(1, touch + 1)
    )
    return RowPlan(start=start, days=days, amount=plan.amount, need=need, slots=slots)


# --- Shell: read the database, write the plan. ---


def base_name(store: Store, ent: Entity) -> str:
    """Shell wrapper of :func:`base_name_of` on the current database."""
    return base_name_of(load(store), ent)


def segments(store: Store, name: str) -> tuple[Entity, ...]:
    """Shell wrapper of :func:`segments_of` on the current database."""
    return segments_of(load(store), name)


def defaults(store: Store, ent: Entity, month: str) -> Plan:
    """Shell wrapper of :func:`plan_defaults` on the current database."""
    return plan_defaults(load(store), ent, month)


def describe(store: Store, plan: Plan) -> str:
    """Shell wrapper of :func:`describe_plan` on the current database."""
    return describe_plan(load(store), plan)


def apply_plan(store: Store, plan: Plan) -> int:
    """Build the rows, all or nothing.

    Args:
        store: the database to change.
        plan: what the user entered.

    Returns:
        How many rows (segments) were created.

    Raises:
        ValidationError: the plan is invalid (nothing is written) or a row is
            refused (every table is put back as it was).
    """
    rows = plan_rows(load(store), plan)
    conn = store.conn
    # Store.add_entity / delete_entity commit, so a failure part-way puts back the snapshot.
    before = capture(conn)
    try:
        for slot in rows.slots:
            _write_slot(store, rows.start, slot)
        conn.commit()
    except Exception:
        conn.rollback()
        restore(conn, before)
        raise
    return rows.created


def _write_slot(store: Store, start: str, slot: SlotPlan) -> None:
    """Write one slot's part of the plan (shell)."""
    conn = store.conn
    prev = month_before(start)
    for eid in slot.delete:
        store.delete_entity(eid)
    for eid in slot.end:
        conn.execute("UPDATE entities SET end_month = ? WHERE id = ?", (prev, eid))
        conn.execute("DELETE FROM amount_history WHERE entity_id = ? AND effective_month >= ?", (eid, start))
    ids: list[int] = []
    for row in slot.create:
        # Added open-ended, then ended, so add_entity checks the deposit account as before.
        ent = store.add_entity(dict(row.fields))
        ids.append(ent.id)
        if row.end_month is not None:
            conn.execute("UPDATE entities SET end_month = ? WHERE id = ?", (row.end_month, ent.id))
    for n in slot.notes:
        conn.execute(
            "INSERT OR REPLACE INTO month_entries (entity_id, month, paid, note) VALUES (?, ?, ?, ?)",
            (ids[n.row], n.month, n.paid, n.note),
        )
