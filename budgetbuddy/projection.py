"""Deterministic day-by-day budget projections (§7, §7a).

Pure: every function takes a :class:`~budgetbuddy.snapshot.BudgetData` and returns
new values; nothing here reads the database, the clock or any global state, and
nothing passed in is changed. The shell loads the snapshot (``snapshot.load``).
"""

from __future__ import annotations

import calendar
import dataclasses
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import NamedTuple

from budgetbuddy.model import Entity
from budgetbuddy.money import format_money, interest_cents
from budgetbuddy.months import clamp_day, parse_month
from budgetbuddy.snapshot import BudgetData, amount_in_effect

DEBT_KINDS = ("loan", "card")
FLOW_KINDS = ("expense", "income", "loan", "card")
PAYOFF_MONTHS = 360  # §7: the payoff run is the projection start and the 359 following months


@dataclass(frozen=True)
class DayPoint:
    """End-of-day balances for the charts (cents)."""

    date: date
    month: str
    day: int
    checking: Mapping[int, int]  # checking account id -> balance, accounts in range that month
    debts: Mapping[int, int]  # loan / card id -> balance owed, debts in range that month
    debt_total: int


@dataclass(frozen=True)
class Warning:
    """One grouped projection warning (§7)."""

    kind: str
    start: str
    end: str
    label: str
    text: str
    entity_id: int | None = None
    detail: str = ""

    @property
    def message(self) -> str:
        """Display line, e.g. "Main Bank below $0, Jan 1–10 (lowest −$212.40)" (§7)."""
        return f"{self.text}, {self.label}" + (f" ({self.detail})" if self.detail else "")


@dataclass(frozen=True)
class Payoff:
    """One row of the Payoff list (§7, glossary: Payoff)."""

    entity_id: int
    name: str
    kind: str
    balance: int  # Current balance: carried forward to the projection start
    apr: str
    payment: int | None  # payment in effect in the first simulated month
    text: str
    interest_month: int = 0  # interest charged in the first projected month
    interest_total: int | None = 0  # interest until payoff / end month; None when it never pays off
    months_left: int | None = None  # payments until payoff; None if never / ended
    start_balance: int = 0  # balance as entered, on day 1 of its as-of month
    end_balance: int = 0  # balance at the end of the horizon's last day
    avg_paid: int = 0  # average payment really made per due day until payoff
    payment_changes: bool = False  # the set payment differs on a later due day before payoff


@dataclass(frozen=True)
class MonthSummary:
    """Money flow of one projected month (all cents)."""

    month: str
    income: int = 0
    bills: int = 0  # expenses paid from checking
    charged: int = 0  # expenses charged to cards
    debt_paid: int = 0  # card + loan payments actually made
    interest: int = 0  # interest added to cards + loans
    checking_end: int = 0
    checking_low: int = 0
    debt_end: int = 0

    @property
    def net(self) -> int:
        """Change in checking from income, bills and debt payments."""
        return self.income - self.bills - self.debt_paid


@dataclass(frozen=True)
class Simulation:
    """Everything the Projections tab shows for one projection."""

    start: str
    horizon: int
    points: tuple[DayPoint, ...] = ()
    warnings: tuple[Warning, ...] = ()
    payoff: tuple[Payoff, ...] = ()
    checking_names: Mapping[int, str] = dataclasses.field(default_factory=dict)
    months: tuple[MonthSummary, ...] = ()
    start_checking: int = 0
    start_debt: int = 0


class DueRow(NamedTuple):
    """One debt's due day in a run: what happened to it that day (cents)."""

    month: str
    balance: int  # after interest and payment
    payment: int  # the set payment (before the cap)
    interest: int
    charges: int  # card charges added that month
    paid: int  # what was really paid (capped; 0 after the debt's end month)


MonthKey = tuple[int, str]  # (entity id, month)
DailyRecord = tuple[date, int]  # (day, balance)
EndedRecord = tuple[int, str, Entity, Entity]  # (entity id, month, entity, ended account)


class Run(NamedTuple):
    """Result of one day-by-day run (see :func:`_simulate`)."""

    points: tuple[DayPoint, ...]
    daily: Mapping[tuple[str, int], tuple[DailyRecord, ...]]  # (warning kind, id) -> days
    ended: tuple[EndedRecord, ...]
    due_rows: Mapping[int, tuple[DueRow, ...]]  # debt id -> its due days
    charges: Mapping[MonthKey, int]  # card charges per card and month
    payments: Mapping[MonthKey, int]  # set payment per debt and month (card Auto = charges)
    ledger: tuple[MonthSummary, ...]
    final: Mapping[int, int]  # every account's balance after the last day
    paid: Mapping[MonthKey, int]  # what each debt payment really was (capped)


def _in_range(e: Entity, month: str) -> bool:
    return month >= e.start_month and (e.end_month is None or month <= e.end_month)


def _shown(e: Entity, month: str) -> bool:
    """Return True when ``e`` is shown in ``month`` (glossary: Shown)."""
    if not _in_range(e, month):
        return False
    if e.kind in ("checking", "loan", "card") or e.frequency != "yearly":
        return True
    return (e.due_month if e.kind == "expense" else e.deposit_month) == int(month[5:7])


def _month_at(start: str, offset: int) -> str:
    """Return the month ``offset`` months after ``start``, with no year bounds (§7)."""
    y, m = map(int, start.split("-"))
    n = y * 12 + m - 1 + offset
    y, m = divmod(n, 12)
    return f"{y:04d}-{m + 1:02d}"


def _months_between(first: str, month: str) -> int:
    """Return how many months run from ``first`` up to, not including, ``month``."""
    y0, m0 = map(int, first.split("-"))
    y1, m1 = map(int, month.split("-"))
    return (y1 - y0) * 12 + m1 - m0


def _date_label(a: date, b: date) -> str:
    if a == b:
        return f"{a:%b} {a.day}"
    if a.year == b.year and a.month == b.month:
        return f"{a:%b} {a.day}–{b.day}"
    if a.year == b.year:
        return f"{a:%b}–{b:%b} {b.year}"
    return f"{a:%b %Y}–{b:%b %Y}"


def _month_label(a: str, b: str) -> str:
    ay, am = map(int, a.split("-"))
    by, bm = map(int, b.split("-"))
    if a == b:
        return f"{calendar.month_abbr[am]} {ay}"
    if ay == by:
        return f"{calendar.month_abbr[am]}–{calendar.month_abbr[bm]} {by}"
    return f"{calendar.month_abbr[am]} {ay}–{calendar.month_abbr[bm]} {by}"


def _runs(items: Sequence[date]) -> list[list[date]]:
    """Split sorted days into runs of consecutive days."""
    runs: list[list[date]] = []
    for d in items:
        if runs and (d - runs[-1][-1]).days == 1:
            runs[-1].append(d)
        else:
            runs.append([d])
    return runs


def _warnings_daily(kind: str, e: Entity, records: Sequence[DailyRecord]) -> list[Warning]:
    """Group a daily warning's days into one warning per run of consecutive days (§7)."""
    by_day = dict(sorted(records))
    return [_daily_warning(kind, e, [(d, by_day[d]) for d in run]) for run in _runs(list(by_day))]


def _daily_warning(kind: str, e: Entity, rows: Sequence[DailyRecord]) -> Warning:
    a, b = rows[0][0], rows[-1][0]
    if kind == "below_zero":
        worst = min(x[1] for x in rows)
        text = f"{e.name} below $0"
        detail = f'lowest {format_money(worst).replace("-", "−")}'
    else:
        worst = max(x[1] for x in rows)
        text = f"{e.name} over its limit"
        detail = f"highest {format_money(worst)}"
    return Warning(kind, a.isoformat(), b.isoformat(), _date_label(a, b), text, e.id, detail)


def _month_runs(months: Collection[str]) -> list[list[str]]:
    """Split months into runs of consecutive months, sorted."""
    runs: list[list[str]] = []
    for m in sorted(set(months)):
        if runs and _month_at(runs[-1][-1], 1) == m:
            runs[-1].append(m)
        else:
            runs.append([m])
    return runs


def _monthly_warnings(kind: str, e: Entity, acc: Entity | None, months: Collection[str]) -> list[Warning]:
    """Group a monthly warning's months into one warning per run of consecutive months (§7)."""
    if kind == "override_below_auto":
        text = f"{e.name} payment is below its charges"
    else:
        text = f"{e.name} pays from {acc.name if acc else '?'}, which has ended"
    return [Warning(kind, g[0], g[-1], _month_label(g[0], g[-1]), text, e.id) for g in _month_runs(months)]


def _amount(data: BudgetData, entity_id: int, month: str) -> int | None:
    return amount_in_effect(data.amounts.get(entity_id, ()), month)


def _flows(
    data: BudgetData, entities: Sequence[Entity], months: Sequence[str]
) -> tuple[dict[MonthKey, int], dict[MonthKey, int], dict[MonthKey, int]]:
    """Return amounts, card charges and set payments for every entity and month.

    Args:
        data: where the amount histories come from.
        entities: the entities simulated.
        months: the months simulated.

    Returns:
        (amount in effect or 0, card charges per card, set payment per debt), each
        keyed by (entity id, month). A card on Auto pays its charges (§4.1).
    """
    amounts: dict[MonthKey, int] = {}
    charges: dict[MonthKey, int] = {}
    payments: dict[MonthKey, int] = {}
    for m in months:
        for e in entities:
            if e.kind in FLOW_KINDS:
                amounts[e.id, m] = _amount(data, e.id, m) or 0
        for e in entities:
            if e.kind == "card":
                charges[e.id, m] = sum(
                    amounts.get((x.id, m), 0)
                    for x in entities
                    if x.kind == "expense" and x.pay_from == e.id and _shown(x, m)
                )
                stored = _amount(data, e.id, m)
                payments[e.id, m] = charges[e.id, m] if stored is None else stored
            elif e.kind == "loan":
                payments[e.id, m] = amounts.get((e.id, m), 0)
    return amounts, charges, payments


def _debt_interest(
    e: Entity, m: str, start: str, bal: int, prev_due: int, payment: int, charges: int,
    anchors: Mapping[int, str],
) -> int:
    """Return the interest a debt is charged on its due day (§7).

    Args:
        e: the loan or card; its ``balance`` is its balance at the start of the run.
        m: the month of the due day.
        start: the run's first month.
        bal: the balance owed right now (card charges included).
        prev_due: a card's carried balance (end of its previous due day).
        payment: the set payment this month.
        charges: the card's charges this month.
        anchors: accounts reset to their entered balance in a month (carry-forward).

    Returns:
        Cents. A loan pays interest on its balance; a card on its carried balance, and
        in its first simulated month on its starting balance unless the payment clears
        the balance plus charges (grace).
    """
    if e.kind == "loan":
        return interest_cents(max(bal, 0), e.apr or "0")
    first = m == start or m == e.start_month or anchors.get(e.id) == m
    if first:
        opening = e.balance or 0
        if opening <= 0 or payment >= opening + charges:
            return 0
        return interest_cents(max(opening, 0), e.apr or "0")
    return interest_cents(max(prev_due, 0), e.apr or "0")


def _simulate(
    data: BudgetData,
    entities: Sequence[Entity],
    start: str,
    count: int,
    *,
    chart_count: int = 0,
    collect_warnings: bool = False,
    anchors: Mapping[int, str] | None = None,
) -> Run:
    """Simulate ``count`` months day by day from ``start`` (§7).

    Args:
        data: where amount histories come from.
        entities: the entities to simulate, with their starting balances.
        start: the first month.
        count: how many months to run.
        chart_count: how many leading months get chart points.
        collect_warnings: True to collect "ended account" records.
        anchors: account id -> month: reset that account to its entered balance on day 1
            of that month (flows before it don't count), for the carry-forward (§7a).

    Returns:
        The run's points, warning records, due rows, flows, month summaries, final
        balances and real payments. Only locals are updated while it runs.
    """
    anchors = anchors or {}
    months = [_month_at(start, i) for i in range(count)]
    checking = {e.id: e.balance or 0 for e in entities if e.kind == "checking"}
    debts = {e.id: e.balance or 0 for e in entities if e.kind in DEBT_KINDS}
    byid = {e.id: e for e in entities}
    amounts, charges, payments = _flows(data, entities, months)
    prev_due = dict(debts)
    points: list[DayPoint] = []
    daily: dict[tuple[str, int], list[DailyRecord]] = {}
    ended: list[EndedRecord] = []
    due_rows: dict[int, list[DueRow]] = {e.id: [] for e in entities if e.kind in DEBT_KINDS}
    paid: dict[MonthKey, int] = {}
    ledger: list[MonthSummary] = []
    for mi, m in enumerate(months):
        y, mo = map(int, m.split("-"))
        last = calendar.monthrange(y, mo)[1]
        income = bills = charged = debt_paid = interest_total = 0
        low: int | None = None
        for day in range(1, last + 1):
            dt = date(y, mo, day)
            if day == 1:
                for e in entities:
                    if anchors.get(e.id) == m:
                        if e.kind == "checking":
                            checking[e.id] = e.balance or 0
                        else:
                            debts[e.id] = prev_due[e.id] = e.balance or 0
                for e in entities:
                    if e.kind == "card" and m >= e.start_month:
                        debts[e.id] = debts.get(e.id, 0) + charges[e.id, m]
                        charged += charges[e.id, m]
            # §7 day order: income first, then bills, then debt due days.
            for e in entities:
                if (e.kind == "income" and _shown(e, m) and e.deposit_to in checking
                        and clamp_day(y, mo, e.deposit_day or 1) == day):
                    checking[e.deposit_to] += amounts[e.id, m]
                    income += amounts[e.id, m]
            for e in entities:
                if (e.kind == "expense" and _shown(e, m) and e.extra.get("pay_from_kind") == "checking"
                        and e.pay_from in checking and clamp_day(y, mo, e.due_day or 1) == day):
                    checking[e.pay_from] -= amounts[e.id, m]
                    bills += amounts[e.id, m]
            for e in entities:
                if e.kind not in DEBT_KINDS or m < e.start_month or clamp_day(y, mo, e.due_day or 1) != day:
                    continue
                interest = _debt_interest(
                    e, m, start, debts[e.id], prev_due.get(e.id, 0), payments[e.id, m],
                    charges.get((e.id, m), 0), anchors,
                )
                bal = debts[e.id] + interest
                pay = max(0, min(payments[e.id, m], bal)) if bal > 0 else 0  # payment cap (§7)
                interest_total += interest
                active = e.end_month is None or m <= e.end_month  # no payments after its end month
                if active:
                    if e.pay_from in checking:
                        checking[e.pay_from] -= pay
                    bal -= pay
                    debt_paid += pay
                    paid[e.id, m] = pay
                debts[e.id] = prev_due[e.id] = bal
                due_rows[e.id].append(
                    DueRow(m, bal, payments[e.id, m], interest, charges.get((e.id, m), 0), pay if active else 0)
                )
            for e in entities:
                if e.kind == "card" and m >= e.start_month and e.card_limit and debts.get(e.id, 0) > e.card_limit:
                    daily.setdefault(("over_limit", e.id), []).append((dt, debts[e.id]))
            for e in entities:
                if e.kind == "checking" and m >= e.start_month and checking[e.id] < 0:
                    daily.setdefault(("below_zero", e.id), []).append((dt, checking[e.id]))
            if collect_warnings:
                ended.extend(_ended_records(entities, byid, m))
            total = sum(v for k, v in checking.items() if m >= byid[k].start_month)
            low = total if low is None else min(low, total)
            if mi < chart_count:
                cd = {e.id: checking[e.id] for e in entities if e.kind == "checking" and _in_range(e, m)}
                dd = {e.id: debts[e.id] for e in entities if e.kind in DEBT_KINDS and _in_range(e, m)}
                points.append(DayPoint(dt, m, day, cd, dd, sum(dd.values())))
        checking_end = sum(v for k, v in checking.items() if m >= byid[k].start_month)
        ledger.append(MonthSummary(
            m, income, bills, charged, debt_paid, interest_total, checking_end,
            low if low is not None else checking_end,
            sum(v for k, v in debts.items() if _in_range(byid[k], m)),
        ))
    return Run(
        tuple(points),
        {k: tuple(v) for k, v in daily.items()},
        tuple(ended),
        {k: tuple(v) for k, v in due_rows.items()},
        charges,
        payments,
        tuple(ledger),
        {**checking, **debts},
        paid,
    )


def _ended_records(entities: Sequence[Entity], byid: Mapping[int, Entity], m: str) -> list[EndedRecord]:
    """Return the items in range in ``m`` whose pay-from / deposit-to account has ended (§7)."""
    out: list[EndedRecord] = []
    for e in entities:
        if e.kind in FLOW_KINDS and _in_range(e, m):
            acc = byid.get((e.pay_from if e.kind != "income" else e.deposit_to) or -1)
            if acc and acc.end_month and m > acc.end_month:
                out.append((e.id, m, e, acc))
    return out


def _anchor(e: Entity) -> str:
    return max(e.balance_as_of or e.start_month, e.start_month)


def rolled_balances(data: BudgetData, month: str, *, skip: Collection[int] = ()) -> dict[int, int]:
    """Return account balances on day 1 of ``month``, carried forward from each as-of month (§7a).

    Each account starts from its entered balance on day 1 of its as-of month (or its start
    month, if later) and every income, bill, card charge, payment and interest after that is
    applied up to the end of the month before ``month``.

    Args:
        data: the snapshot to carry through.
        month: the month whose day-1 balances are wanted.
        skip: account ids to leave out (What-if balances typed as the start balance).

    Returns:
        Account id -> cents, only for accounts whose as-of month is before ``month``;
        the rest keep their entered balance.
    """
    month = parse_month(month, bounded=False)
    anchors = {
        e.id: _anchor(e)
        for e in data.entities
        if e.kind in ("checking", "loan", "card") and e.id not in skip and _anchor(e) < month
    }
    if not anchors:
        return {}
    first = min(anchors.values())
    run = _simulate(data, data.entities, first, _months_between(first, month), anchors=anchors)
    return {k: run.final[k] for k in anchors}


def payments_made(data: BudgetData, month: str) -> dict[int, int]:
    """Return what each loan and card payment in ``month`` really comes to, when it differs.

    The set payment is capped at what the account owes on its due day, as Projections
    pays it. A loan entered at $0 keeps its payment: that's a balance not entered yet
    (sheet import).

    Args:
        data: the snapshot.
        month: the month asked about.

    Returns:
        Debt id -> cents really paid, only for debts whose balance is entered as of
        ``month`` or earlier and whose real payment differs from the set amount.
    """
    month = parse_month(month, bounded=False)
    anchors = {
        e.id: _anchor(e) for e in data.entities if e.kind in ("checking", "loan", "card") and _anchor(e) <= month
    }
    debts = [
        e for e in data.entities
        if e.kind in DEBT_KINDS and e.id in anchors and _in_range(e, month)
        and (e.kind == "card" or (e.balance or 0) > 0)
    ]
    if not debts:
        return {}
    first = min(anchors.values())
    run = _simulate(data, data.entities, first, _months_between(first, month) + 1, anchors=anchors)
    real = {e.id: run.paid.get((e.id, month), 0) for e in debts}
    return {eid: v for eid, v in real.items() if v != run.payments.get((eid, month), 0)}


def balance_at(data: BudgetData, ent: Entity, month: str) -> int | None:
    """Return ``ent``'s balance on day 1 of ``month``, carried forward from its as-of month.

    Args:
        data: the snapshot the balance is carried through.
        ent: the account asked about.
        month: the month whose day-1 balance is wanted.

    Returns:
        Cents, or None when the account has no balance entered.
    """
    if ent.balance is None:
        return None
    return rolled_balances(data, month).get(ent.id, ent.balance)


def _average_paid(rows: Sequence[DueRow]) -> int:
    """Return the average payment really made per due day, in whole cents (half up).

    Args:
        rows: due rows up to payoff (or the whole run).

    Returns:
        0 for no rows. Shown beside the set payment so a payment that changes later in
        the run (a later amount row, or Auto following card charges) still adds up (§7).
    """
    if not rows:
        return 0
    total = sum(r.paid for r in rows)
    return (2 * total + len(rows)) // (2 * len(rows))


def _payoff_text(e: Entity, bal: int, rows: Sequence[DueRow], end: str | None) -> str:
    """Return the Payoff text: the first §7 payoff case that applies.

    Args:
        e: the loan or card.
        bal: its balance at the projection start.
        rows: its due rows in the payoff run, up to its end month when set.
        end: its end month, or None (also when it falls after the run).
    """
    if e.kind == "loan" and bal <= 0:
        return "Paid off"
    if e.kind == "card" and bal <= 0 and all(r.balance <= 0 for r in rows):
        return "Paid in full"
    positive = bal > 0
    for r in rows:
        # A card entered at ≤ $0 pays off only after a due day that ended > $0 (§7 case 3).
        if r.balance <= 0 and (e.kind != "card" or positive):
            return r.month
        if r.balance > 0:
            positive = True
    if end:
        return f"Ended {end}"
    def owed(r: DueRow) -> int:
        return r.interest if e.kind == "loan" else r.interest + r.charges

    if rows and all(r.payment <= owed(r) for r in rows):
        return "Never (payment ≤ interest)"
    return "> 30 years"


def _payoff_row(
    e: Entity, start: str, rows: Sequence[DueRow], payment: int, entered: int, ending: int
) -> Payoff:
    """Build one Payoff row (§7).

    Args:
        e: the loan or card, with its balance carried to the projection start.
        start: the projection start.
        rows: its due rows in the whole payoff run.
        payment: the set payment in its first simulated month.
        entered: its balance as entered (Start).
        ending: its balance at the end of the horizon (End).
    """
    bal = e.balance or 0
    # Cases 2-4 ignore an end_month after the run's last month (§7).
    end = e.end_month if e.end_month and e.end_month <= _month_at(start, PAYOFF_MONTHS - 1) else None
    kept = [r for r in rows if end is None or r.month <= end]
    text = _payoff_text(e, bal, kept, end)
    reached = text[:1].isdigit()
    upto = [r for r in kept if not (reached and r.month > text)]
    return Payoff(
        e.id, e.name, e.kind, bal, e.apr or "0", payment, text,
        interest_month=kept[0].interest if kept else 0,
        interest_total=None if text.startswith(("Never", ">")) else sum(r.interest for r in upto),
        months_left=len(upto) if reached else None,
        start_balance=entered,
        end_balance=ending,
        avg_paid=_average_paid(upto),
        payment_changes=any(r.payment != payment for r in upto),
    )


def _override_months(data: BudgetData, e: Entity, months: Sequence[str], charges: Mapping[MonthKey, int]) -> list[str]:
    """Return the months a card's override is below its auto amount (§7, §4.1)."""
    out: list[str] = []
    for m in months:
        stored = _amount(data, e.id, m)
        if (_in_range(e, m) and (not e.end_month or m <= e.end_month) and stored is not None
                and charges.get((e.id, m), 0) > stored):
            out.append(m)
    return out


def _warnings(
    data: BudgetData, entities: Sequence[Entity], run: Run, months: Sequence[str]
) -> tuple[Warning, ...]:
    """Return every horizon warning (§7), sorted by date then text."""
    byid = {e.id: e for e in entities}
    out: list[Warning] = []
    for (kind, eid), records in run.daily.items():
        out.extend(_warnings_daily(kind, byid[eid], records))
    ended: dict[tuple[int, int], tuple[Entity, Entity, list[str]]] = {}
    for eid, m, e, acc in run.ended:
        ended.setdefault((eid, acc.id), (e, acc, []))[2].append(m)
    for e, acc, ms in ended.values():
        out.extend(_monthly_warnings("ended_account", e, acc, ms))
    for e in entities:
        if e.kind == "card":
            ms = _override_months(data, e, months, run.charges)
            if ms:
                out.extend(_monthly_warnings("override_below_auto", e, None, ms))
    return tuple(sorted(out, key=lambda w: (w.start, w.text)))


def simulate(
    data: BudgetData, start_month: str, horizon: int, *, payoff: bool = True, typed: Collection[int] = ()
) -> Simulation:
    """Run the projection (§7) and, unless ``payoff`` is False, the 360-month payoff run.

    Args:
        data: the saved data, or a What-if scratch copy of it (snapshot.with_edits).
        start_month: the projection start, ``YYYY-MM``.
        horizon: how many months the charts, warnings and By month table cover (≥ 1).
        payoff: False skips the payoff run, for callers that only need the horizon.
        typed: ids of accounts whose balance was typed in What-if; that balance is the
            start balance as typed, not carried forward.

    Returns:
        The day points, warnings, month summaries and payoff list.

    Raises:
        ValueError: ``horizon`` is below 1 (a bug in the caller).
    """
    start = parse_month(start_month)
    if horizon < 1:
        raise ValueError("horizon must be positive")
    rolled = rolled_balances(data, start, skip=typed)
    entered = {e.id: e.balance or 0 for e in data.entities}
    entities = [dataclasses.replace(e, balance=rolled[e.id]) if e.id in rolled else e for e in data.entities]
    months = [_month_at(start, i) for i in range(horizon)]
    run = _simulate(data, entities, start, horizon, chart_count=horizon, collect_warnings=True)
    in_horizon = [e for e in entities if any(_in_range(e, m) for m in months)]
    payoff_rows: tuple[Payoff, ...] = ()
    if payoff:
        long_run = _simulate(data, entities, start, PAYOFF_MONTHS)
        debts = sorted(
            (e for e in in_horizon if e.kind in DEBT_KINDS),
            key=lambda x: (0 if x.kind == "loan" else 1, x.name.casefold()),
        )
        payoff_rows = tuple(
            _payoff_row(
                e, start, long_run.due_rows[e.id], run.payments.get((e.id, max(start, e.start_month)), 0),
                entered[e.id], run.final.get(e.id, e.balance or 0),
            )
            for e in debts
        )
    return Simulation(
        start,
        horizon,
        run.points,
        _warnings(data, entities, run, months),
        payoff_rows,
        {e.id: e.name for e in in_horizon if e.kind == "checking"},
        run.ledger,
        sum(e.balance or 0 for e in entities if e.kind == "checking" and _in_range(e, start)),
        sum(e.balance or 0 for e in entities if e.kind in DEBT_KINDS and _in_range(e, start)),
    )
