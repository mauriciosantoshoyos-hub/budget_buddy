"""Audit linked BudgetBuddy entities against a read-only GnuCash book (§6.1, §6.4).

Pure core: :func:`run_audit` takes a :class:`~budgetbuddy.snapshot.BudgetData`, a
:class:`~budgetbuddy.gnucash.BookData` and the month, and returns frozen
findings; :func:`ignore_row` and :func:`sync_plan` compute what the actions
write. Shell: :func:`run_audit_from` loads both snapshots; :func:`ignore_finding`,
:func:`unignore_finding`, :func:`update_amount` and :func:`sync_balance` write.
"""

from __future__ import annotations

import calendar
import dataclasses
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, NamedTuple

from budgetbuddy.bookpick import ineligible_reason
from budgetbuddy.detect import (
    Candidate,
    detect_recurring,
    detect_window,
    shift_month,
    tolerance_cents,
)
from budgetbuddy.gnucash import (
    DEBT_TYPES,
    Book,
    BookData,
    BookProblem,
    BookSplit,
    BookTx,
    balance_on,
    in_days,
    is_template,
    load_book_data,
    split_cents,
    splits_cents,
)
from budgetbuddy.model import Entity, Store
from budgetbuddy.money import format_money
from budgetbuddy.months import FIRST_MONTH, LAST_MONTH
from budgetbuddy.snapshot import (
    BudgetData,
    Ignore,
    amount_in_effect,
    entity_by_id,
    load,
)

FINDING_TYPES = ("book_error", "untracked", "missing", "amount_drift", "balance_drift", "stale", "link_broken")
FINDING_LABELS = {
    "book_error": "Book error",
    "untracked": "Untracked",
    "missing": "Missing",
    "amount_drift": "Amount drift",
    "balance_drift": "Balance drift",
    "stale": "Stale",
    "link_broken": "Link broken",
}
FLOW_KINDS = ("expense", "income", "loan", "card")
YEARLY_STALE = 13  # §6.4: a yearly item is Stale after 13 months without a match


@dataclass(frozen=True, slots=True)
class Finding:
    """One audit finding (§6.4).

    month: the month the finding is about (Balance drift: the balance as-of).
    matched_amount: Amount drift: the book amount matched to this month's occurrence.
    book_balance: Balance drift: the book balance on day 1 of the audited month.
    candidate: Untracked: the recurring group behind it.
    ignored: whether an ignore hides it.
    can_update_amount: Amount drift: whether Update amount may write (not a card on Auto).
    match_months: Stale: every month with a Stale-match, oldest first.
    ignore_month: Stale: the month of the ignore that hides it.
    """

    finding_type: str
    message: str
    entity_id: int | None = None
    month: str | None = None
    book_account: str | None = None
    description: str | None = None
    matched_amount: int | None = None
    book_balance: int | None = None
    candidate: Candidate | None = None
    ignored: bool = False
    can_update_amount: bool = False
    match_months: tuple[str, ...] = ()
    ignore_month: str | None = None


@dataclass(frozen=True, slots=True)
class AuditResult:
    """Every finding, sorted for display, and how many in-range entities aren't linked."""

    findings: tuple[Finding, ...]
    not_linked: int


class _Group(NamedTuple):
    """One book transaction as the audit sees it: its usable splits and its day."""

    tx: BookTx
    splits: tuple[BookSplit, ...]
    day: date | None


class _Pair(NamedTuple):
    """One possible (transaction, entity occurrence) match (§6.1)."""

    distance: int
    day: date
    enter_date: str
    tx: str
    entity_id: int
    amount: int
    splits: frozenset[str]
    occurrence: str


# -- small pure helpers -------------------------------------------------------


def _rule_text(data: BudgetData, e: Entity) -> str:
    rule = data.rules.get(e.id)
    return (rule.description_contains or "").strip() if rule is not None else ""


def _is_linked(data: BudgetData, e: Entity) -> bool:
    """Linked = has a book account, or a match rule with non-blank text (§6.4)."""
    return bool(e.gnucash_account) or bool(_rule_text(data, e))


def _link_ok(book: BookData, e: Entity) -> bool:
    """Linked book account exists and is eligible for the kind (§5.2, §6.4)."""
    return bool(e.gnucash_account) and ineligible_reason(book.chart, str(e.gnucash_account), e.kind) is None


def _ym(dt: date) -> str:
    return dt.strftime("%Y-%m")


def _date(raw: str | None) -> date | None:
    s = "".join(c for c in str(raw or "") if c.isdigit())[:8]
    try:
        return date(int(s[:4]), int(s[4:6]), int(s[6:8]))
    except (ValueError, TypeError):
        return None


def amount_for(data: BudgetData, e: Entity, month: str) -> int | None:
    """The amount of flow entity ``e`` in ``month`` (glossary: Amount in effect).

    Args:
        data: app data: amount histories and, for a card on Auto, its charges.
        e: an expense, income, loan or card.
        month: the month asked about.

    Returns:
        The amount in effect; a card on Auto has the sum of the expenses
        charged to it that are shown that month (§4.1).
    """
    stored = amount_in_effect(data.amounts.get(e.id, ()), month)
    if e.kind != "card" or stored is not None:
        return stored
    return sum(
        amount_in_effect(data.amounts.get(x.id, ()), month) or 0
        for x in data.entities
        if x.is_shown(month) and x.kind == "expense" and x.pay_from == e.id
    )


def _occurrences(data: BudgetData, e: Entity, selected: str) -> list[date]:
    """Expected due dates of ``e`` in the months around ``selected`` (amount ≠ $0)."""
    out = []
    for offset in (-1, 0, 1):
        mon = shift_month(selected, offset)
        if not FIRST_MONTH <= mon <= LAST_MONTH:
            continue  # no entity is in range past the §4.0d year limits
        if e.frequency == "yearly" and e.kind in ("expense", "income") and (
            (e.due_month if e.kind == "expense" else e.deposit_month) != int(mon[5:7])
        ):
            continue
        day = e.deposit_day if e.kind == "income" else e.due_day
        if not day or not amount_for(data, e, mon):
            continue
        y, m = map(int, mon.split("-"))
        out.append(date(y, m, min(day, calendar.monthrange(y, m)[1])))
    return out


def _largest(splits: Sequence[BookSplit]) -> BookSplit:
    """Split with the largest absolute amount; ties: lower split GUID (§6.1)."""
    return min(splits, key=lambda q: (-abs(split_cents(q)), q.guid))


# -- windows --------------------------------------------------------------------


def _read_days(data: BudgetData, month: str) -> tuple[str, str]:
    """``(first, last)`` YYYYMMDD days of the book the matching reads for ``month``.

    Args:
        data: app data: the Stale window and the earliest Stale ignore (its
            months back to ``month`` must be read).
        month: the selected month.

    Returns:
        The days, reaching back over the longest Stale window (13 months for
        yearly items) and forward past the next month's match window.
    """
    first = shift_month(month, -max(YEARLY_STALE, int(data.settings["stale_months"])))
    ignores = [r.month for r in data.ignored if r.finding_type == "stale" and r.month is not None and r.month <= month]
    if ignores and min(ignores) < first:
        first = min(ignores)
    return first.replace("-", "") + "01", shift_month(month, 13).replace("-", "") + "31"


def audit_window(data: BudgetData, month: str) -> tuple[str, str]:
    """The months of book data :func:`run_audit` needs for ``month``: ``(first, last)``, ``YYYY-MM``.

    Args:
        data: app data: settings, Stale ignores and the account balances' as-of months.
        month: the selected month.

    Returns:
        The window covering the matching, the detection and every Balance drift balance.
    """
    first_day, last_day = _read_days(data, month)
    firsts = [f"{first_day[:4]}-{first_day[4:6]}", detect_window(month)[0], month]
    lasts = [f"{last_day[:4]}-{last_day[4:6]}"]
    for e in data.entities:
        if e.kind in ("checking", "loan", "card") and e.gnucash_account and e.balance_as_of and e.is_in_range(month):
            firsts.append(e.balance_as_of)
            lasts.append(e.balance_as_of)
    return min(firsts), max(lasts)


def _groups(book: BookData, first_day: str, last_day: str) -> dict[str, _Group]:
    """Book transactions in the window by GUID, with only non-zero splits of real accounts (§6.1)."""
    chart = book.chart
    out: dict[str, _Group] = {}
    for tx in book.transactions:
        if not in_days(tx, first_day, last_day):
            continue
        kept = tuple(
            s
            for s in tx.splits
            if (a := chart.accounts.get(s.account_guid)) is not None
            and s.quantity_num != 0
            and a.account_type != "ROOT"
            and not is_template(chart, a.guid)
        )
        if kept:
            out[tx.guid] = _Group(tx, kept, _date(tx.post_date))
    return out


# -- matching -------------------------------------------------------------------


def _via_guid(data: BudgetData, e: Entity) -> str | None:
    """Book account of the entity ``e`` is paid from / deposited to, if it has one."""
    via = entity_by_id(data, e.deposit_to if e.kind == "income" else e.pay_from)
    return via.gnucash_account if via is not None else None


def _debt_match(
    book: BookData, e: Entity, splits: Sequence[BookSplit], via_guid: str | None
) -> tuple[int, frozenset[str]] | None:
    """Amount and used split of a debt payment to linked debt ``e`` (§6.1), or None if it isn't one.

    A debt payment is a split reducing what's owed (a debit, before the sign
    flip) in the debt's account plus a BANK split; the amount is the largest
    BANK split (only the pay-from account's, if that is linked).
    """
    acct = book.chart.accounts.get(e.gnucash_account) if e.gnucash_account else None
    linked = [q for q in splits if q.account_guid == e.gnucash_account]
    reducing = [q for q in linked if acct is not None and acct.account_type in DEBT_TYPES and q.quantity_num > 0]
    banks = [q for q in splits if book.chart.accounts[q.account_guid].account_type == "BANK"]
    if via_guid:
        banks = [q for q in banks if q.account_guid == via_guid]
    if not reducing or not banks:
        return None
    pick = _largest(banks)
    return abs(split_cents(pick)), frozenset({pick.guid})


def _flow_match(
    book: BookData, e: Entity, splits: Sequence[BookSplit], via_guid: str | None, stale: bool
) -> tuple[int, frozenset[str]] | None:
    """Amount and used splits of an expense / income (or rule-only debt) match, or None (§6.1).

    The amount comes from the pay-from / deposit-to account's splits, else the
    linked account's, else the largest split; it must go the right way
    (money out for an expense, in for income) except in the Stale test.
    """
    via_splits = [q for q in splits if via_guid and q.account_guid == via_guid]
    linked = [q for q in splits if q.account_guid == e.gnucash_account] if e.gnucash_account else []
    chosen = via_splits or linked or [_largest(splits)]
    signed = splits_cents(chosen)
    if not stale:
        kind_of = book.chart.accounts[chosen[0].account_guid].account_type
        # Income comes in: a negative INCOME split, else a positive one (the bank's).
        # An expense (or a rule-only debt) goes out: a positive EXPENSE split,
        # else a negative one (the bank's or card's).
        want_negative = kind_of == "INCOME" if e.kind == "income" else kind_of != "EXPENSE"
        if signed == 0 or (signed < 0) != want_negative:
            return None
    return abs(signed), frozenset(q.guid for q in chosen)


def _matches_entity(
    data: BudgetData,
    book: BookData,
    e: Entity,
    groups: Mapping[str, _Group],
    selected: str,
    window: int,
    *,
    stale: bool = False,
) -> list[_Pair]:
    """Candidate matches for ``e`` among ``groups`` (§6.1).

    Args:
        data: app data: the entity's rule, amounts and pay-from account.
        book: the book snapshot, for account types.
        e: a linked flow entity.
        groups: the audit's book transactions.
        selected: the audited month; occurrences are looked for in it and the months on each side.
        window: the match window in days around an occurrence.
        stale: the Stale-match test: no window, no direction (§6.4).

    Returns:
        One pair per matching transaction, at its nearest occurrence.
    """
    text = _rule_text(data, e).casefold()
    if not e.gnucash_account and not text:
        return []
    occurrences = [] if stale else _occurrences(data, e, selected)
    if not stale and not occurrences:
        return []
    acct = book.chart.accounts.get(e.gnucash_account) if e.gnucash_account else None
    debt = e.kind in ("loan", "card") and acct is not None
    via_guid = _via_guid(data, e)
    result = []
    for tx, g in groups.items():
        if text and text not in g.tx.description.casefold():
            continue
        if e.gnucash_account and not any(q.account_guid == e.gnucash_account for q in g.splits):
            continue
        dt = g.day
        if not dt:
            continue
        if stale:
            nearest = dt
        else:
            nearest = min(occurrences, key=lambda d: (abs((dt - d).days), d))
            if abs((dt - nearest).days) > window:
                continue
        found = _debt_match(book, e, g.splits, via_guid) if debt else _flow_match(book, e, g.splits, via_guid, stale)
        if found is None:
            continue
        amount, used = found
        result.append(_Pair(abs((dt - nearest).days), dt, g.tx.enter_date, tx, e.id, amount, used, _ym(nearest)))
    return result


def _assign(pairs: Iterable[_Pair]) -> dict[tuple[int, str], int]:
    """Nearest-first assignment (§6.1): each occurrence and each split is used at most once.

    Returns:
        (entity id, occurrence month) -> matched amount.
    """
    assignments: dict[tuple[int, str], int] = {}
    used: set[str] = set()
    for p in sorted(pairs, key=lambda p: (p.distance, p.day, p.enter_date, p.tx, p.entity_id)):
        if (p.entity_id, p.occurrence) in assignments or p.splits & used:
            continue
        assignments[(p.entity_id, p.occurrence)] = p.amount
        used.update(p.splits)
    return assignments


# -- findings -------------------------------------------------------------------


def _book_error(problem: BookProblem) -> Finding:
    """Return the Book error finding for a book transaction the app can't read (§6.4).

    Args:
        problem: the broken transaction and what's wrong with it.

    Returns:
        A finding naming the transaction by description and stored date, so it
        can be found and fixed in GnuCash. Its unreadable parts count as $0 /
        outside every window, which may cause other findings too.
    """
    name = problem.description.strip() or "(no description)"
    when = f" ({problem.post_date})" if problem.post_date else ""
    return Finding(
        "book_error",
        f"{name}{when}: {problem.reason}; fix it in GnuCash",
        description=name,
    )


def _ignored(ignored: Sequence[Ignore], f: Finding) -> Finding:
    """``f`` with ``ignored`` (and, for Stale, ``ignore_month``) set from the ignores (§6.4).

    Args:
        ignored: every ignored row.
        f: the finding.

    Returns:
        A copy of ``f``; an Untracked ignore is for good, a Stale ignore from
        month I hides Stale in M >= I while there's no Stale-match from I
        through M, the others hide that entity and month (Link broken: that
        book account).
    """
    rows = [r for r in ignored if r.finding_type == f.finding_type]
    if f.finding_type == "untracked":
        val = f.description or f.book_account
        hit = val is not None and any((r.description if f.description else r.book_account) == val for r in rows)
    elif f.finding_type == "link_broken":
        hit = f.entity_id is not None and f.book_account is not None and any(
            r.entity_id == f.entity_id and r.book_account == f.book_account for r in rows
        )
    elif f.finding_type == "stale":
        if f.entity_id is None or f.month is None:
            return dataclasses.replace(f, ignored=False)
        last = f.month
        months = sorted(
            (r.month for r in rows if r.entity_id == f.entity_id and r.month is not None and r.month <= last),
            reverse=True,
        )
        for m in months:
            if not any(m <= x <= last for x in f.match_months):
                return dataclasses.replace(f, ignored=True, ignore_month=m)
        hit = False
    else:
        hit = f.entity_id is not None and f.month is not None and any(
            r.entity_id == f.entity_id and r.month == f.month for r in rows
        )
    return dataclasses.replace(f, ignored=bool(hit))


def _occurrence_findings(data: BudgetData, e: Entity, month: str, amount: int, matched: int | None) -> list[Finding]:
    """Missing or Amount drift for ``e``'s occurrence in ``month`` (§6.4).

    Args:
        data: app data, for the entity's match rule, amount history and the default tolerance.
        e: the shown, linked entity.
        month: the selected month.
        amount: the entity's amount in effect that month (not $0).
        matched: the matched amount assigned to that occurrence, or None.

    Returns:
        Zero or one finding.
    """
    if matched is None:
        return [Finding("missing", f"{e.name}: no matching GnuCash transaction", e.id, month, e.gnucash_account)]
    rule = data.rules.get(e.id)
    settings = data.settings
    pct = str(rule.tolerance_pct if rule and rule.tolerance_pct is not None else settings["tolerance_pct"])
    abst = int(rule.tolerance_abs if rule and rule.tolerance_abs is not None else settings["tolerance_abs"])
    if abs(matched - amount) <= tolerance_cents(amount, pct, abst):
        return []
    auto = e.kind == "card" and amount_in_effect(data.amounts.get(e.id, ()), month) is None
    return [
        Finding(
            "amount_drift",
            f"{e.name} is {format_money(amount)} in app, {format_money(matched)} in GnuCash",
            e.id,
            month,
            e.gnucash_account,
            matched_amount=matched,
            can_update_amount=not auto,
        )
    ]


def _balance_finding(book: BookData, e: Entity, month: str) -> Finding | None:
    """Balance drift for account entity ``e`` (§6.4): app balance ≠ book balance on its as-of day."""
    if not (e.kind in ("checking", "loan", "card") and e.gnucash_account and e.balance is not None and e.balance_as_of):
        return None
    b = balance_on(book, e.gnucash_account, e.balance_as_of)
    if b is None or abs(e.balance - b) < 1:
        return None
    return Finding(
        "balance_drift",
        f"{e.name}: app {format_money(e.balance)}, book {format_money(b)}",
        e.id,
        e.balance_as_of,
        e.gnucash_account,
        book_balance=balance_on(book, e.gnucash_account, month),
    )


def _stale_finding(
    data: BudgetData, book: BookData, e: Entity, groups: Mapping[str, _Group], month: str
) -> Finding | None:
    """Stale for linked flow entity ``e`` (§6.4): no Stale-match in its whole Stale window.

    Loans and cards count as monthly (frequency None); only yearly items get 13 months.
    """
    stale = YEARLY_STALE if e.frequency == "yearly" else int(data.settings["stale_months"])
    start = shift_month(month, 1 - stale)
    if e.start_month > start:
        return None  # not around long enough to have missed the whole window
    all_months = tuple(sorted({_ym(p.day) for p in _matches_entity(data, book, e, groups, month, 0, stale=True)}))
    if any(start <= m <= month for m in all_months):
        return None
    return Finding(
        "stale",
        f"{e.name}: no GnuCash match in the last {stale} months (cancelled?)",
        e.id,
        month,
        e.gnucash_account,
        match_months=all_months,
    )


def _entity_findings(
    data: BudgetData, book: BookData, e: Entity, month: str, assignments: Mapping[tuple[int, str], int],
    groups: Mapping[str, _Group],
) -> list[Finding]:
    """Every finding about in-range entity ``e`` (Untracked aside)."""
    if e.gnucash_account and not _link_ok(book, e):
        return [Finding("link_broken", f"{e.name}: linked book account is unavailable or ineligible",
                        e.id, month, e.gnucash_account)]
    out = [f for f in (_balance_finding(book, e, month),) if f is not None]
    if e.kind not in FLOW_KINDS or not _is_linked(data, e):
        return out
    amount = amount_for(data, e, month)
    if not amount:
        return out
    # Missing / Amount drift need an expected occurrence this month: a yearly
    # item only in its due / deposit month (§6.4). Stale still runs below.
    if e.is_shown(month):
        out.extend(_occurrence_findings(data, e, month, amount, assignments.get((e.id, month))))
    stale = _stale_finding(data, book, e, groups, month)
    return [*out, stale] if stale is not None else out


def _untracked(cand: Candidate) -> Finding:
    return Finding(
        "untracked",
        f"{cand.name}: recurring transaction not tracked",
        book_account=None if cand.by_description else cand.counter_guid,
        description=cand.key[2:] if cand.by_description else None,
        candidate=cand,
    )


def run_audit(data: BudgetData, book: BookData | None, month: str) -> AuditResult:
    """Audit ``month`` (§6.4).

    Args:
        data: app data: entities, amounts, rules, ignores and Settings.
        book: the book snapshot (covering :func:`audit_window`), or None when no book is open.
        month: the selected month.

    Returns:
        The findings, sorted by type then entity name / description, with
        ``ignored`` set; no findings when there is no book.
    """
    if book is None:
        return AuditResult((), 0)
    errors = [_book_error(p) for p in book.problems]
    inrange = [e for e in data.entities if e.is_in_range(month)]
    not_linked = sum(not _is_linked(data, e) for e in inrange)
    groups = _groups(book, *_read_days(data, month))
    linked = [
        e
        for e in data.entities
        if e.kind != "checking" and _is_linked(data, e) and (not e.gnucash_account or _link_ok(book, e))
    ]
    window = int(data.settings["match_window_days"])
    assignments = _assign(p for e in linked for p in _matches_entity(data, book, e, groups, month, window))
    findings = [f for e in inrange for f in _entity_findings(data, book, e, month, assignments, groups)]
    # Detection has already left out groups a linked entity tracks.
    findings += [_untracked(c) for c in detect_recurring(data, book, month)]
    # A Book error can't be ignored: it stays until the entry is fixed in GnuCash.
    marked = errors + [_ignored(data.ignored, f) for f in findings]
    order = {t: i for i, t in enumerate(FINDING_TYPES)}
    names = {e.id: e.name.casefold() for e in data.entities}
    marked.sort(
        key=lambda f: (
            order[f.finding_type],
            names.get(f.entity_id, "") if f.entity_id else (f.description or f.book_account or "").casefold(),
        )
    )
    return AuditResult(tuple(marked), not_linked)


def run_audit_from(store: Store, month: str, book: Book | None) -> AuditResult:
    """Shell: load the app data and the book window for ``month``, then :func:`run_audit`.

    Args:
        store: the open database.
        month: the selected month.
        book: the open book, or None when there is none.

    Returns:
        The audit result.
    """
    if book is None:
        return AuditResult((), 0)
    data = load(store)
    return run_audit(data, load_book_data(book, *audit_window(data, month)), month)


# -- actions --------------------------------------------------------------------


def ignore_row(f: Finding) -> Ignore:
    """The ``ignored`` row that hides ``f`` (§6.4 scopes)."""
    if f.finding_type == "untracked":
        if f.description:
            return Ignore(f.finding_type, None, f.description, None, None)
        return Ignore(f.finding_type, None, None, f.book_account, None)
    if f.finding_type == "link_broken":
        return Ignore(f.finding_type, f.entity_id, None, f.book_account, None)
    return Ignore(f.finding_type, f.entity_id, None, None, f.month)


@dataclass(frozen=True, slots=True)
class SyncPlan:
    """What Sync balance writes (§4.2, §6.4)."""

    entity_id: int
    balance: int | None
    balance_as_of: str
    clear_target: bool  # the payoff target is before the new as-of month
    message: str | None  # shown when the target is cleared


def sync_plan(e: Entity, f: Finding, month: str) -> SyncPlan:
    """Sync balance for Balance drift ``f`` of entity ``e``, done in ``month``.

    Args:
        e: the entity, as stored now.
        f: the Balance drift finding (its ``book_balance`` is day 1 of ``month``).
        month: the audited month: the new balance as-of.

    Returns:
        The plan; a payoff target the new as-of passes is cleared, with a message.
    """
    cleared = e.target_month is not None and e.target_month < month
    message = f"{e.name}: payoff target {e.target_month} cleared (balance is now as of {month})." if cleared else None
    return SyncPlan(e.id, f.book_balance, month, cleared, message)


def ignore_finding(store: Store, f: Finding) -> None:
    """Shell: add the ignore for ``f`` unless the same row is already there."""
    vals = dataclasses.asdict(ignore_row(f))
    where = " AND ".join(f"{k} IS ?" for k in vals)
    with store.conn:
        if not store.conn.execute(f"SELECT 1 FROM ignored WHERE {where}", tuple(vals.values())).fetchone():
            store.conn.execute(
                f"INSERT INTO ignored ({','.join(vals)}) VALUES ({','.join('?' for _ in vals)})", tuple(vals.values())
            )


def unignore_finding(store: Store, f: Finding) -> None:
    """Shell: remove the ignore(s) that hide ``f``."""
    sql, args = _unignore_query(f)
    with store.conn:
        store.conn.execute(sql, args)


def _unignore_query(f: Finding) -> tuple[str, tuple[Any, ...]]:
    if f.finding_type == "untracked":
        return (
            "DELETE FROM ignored WHERE finding_type=? AND (description=? OR book_account=?)",
            (f.finding_type, f.description, f.book_account),
        )
    if f.finding_type == "link_broken":
        return (
            "DELETE FROM ignored WHERE finding_type=? AND entity_id=? AND book_account=?",
            (f.finding_type, f.entity_id, f.book_account),
        )
    # A Stale finding is hidden by the ignore found for it, which may be from an earlier month.
    month = f.ignore_month if f.finding_type == "stale" and f.ignore_month else f.month
    return "DELETE FROM ignored WHERE finding_type=? AND entity_id=? AND month=?", (f.finding_type, f.entity_id, month)


def update_amount(store: Store, f: Finding) -> None:
    """Shell: Update amount — the matched book amount becomes the amount from ``f.month`` on."""
    if f.entity_id is None or f.month is None or f.matched_amount is None:
        return
    with store.conn:
        store.set_amount(f.entity_id, f.month, abs(f.matched_amount), always_write=True)


def sync_balance(store: Store, f: Finding, month: str) -> str | None:
    """Shell: set balance / as-of from the book; a payoff target the new as-of passes is cleared (§4.2).

    Returns:
        A message to show when a target was cleared, else None.
    """
    if f.entity_id is None:
        return None
    plan = sync_plan(store.entity(f.entity_id), f, month)
    with store.conn:
        if plan.clear_target:
            store.conn.execute(
                "UPDATE entities SET balance=?,balance_as_of=?,target_month=NULL WHERE id=?",
                (plan.balance, plan.balance_as_of, plan.entity_id),
            )
        else:
            store.conn.execute(
                "UPDATE entities SET balance=?,balance_as_of=? WHERE id=?",
                (plan.balance, plan.balance_as_of, plan.entity_id),
            )
    return plan.message
