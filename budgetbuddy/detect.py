"""Recurring expense/income detection from past GnuCash transactions (§6.2).

Pure: every function takes a :class:`~budgetbuddy.snapshot.BudgetData` and / or a
:class:`~budgetbuddy.gnucash.BookData` and returns new frozen values; nothing
here reads the book file or the database. :func:`detect_recurring_from` is the
thin shell that loads both and calls :func:`detect_recurring`.
"""

from __future__ import annotations

import calendar
import itertools
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from budgetbuddy.bookpick import ineligible_reason
from budgetbuddy.gnucash import (
    DEBT_TYPES,
    Book,
    BookAccount,
    BookChart,
    BookData,
    BookSplit,
    BookTx,
    in_days,
    is_foreign,
    is_template,
    load_book_data,
    split_cents,
    splits_cents,
)
from budgetbuddy.model import Entity, Store
from budgetbuddy.money import cents_to_decimal, round_cents
from budgetbuddy.snapshot import BudgetData, Rule, load

YEARLY_MONTHS = 25  # §6.2: the yearly test looks back 25 months; the monthly one 12
MONTHLY_MONTHS = 12


def _ymd(raw: str | None) -> str:
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    return digits[:8]


def _as_date(ymd: str) -> date | None:
    if len(ymd) != 8:
        return None
    try:
        return date(int(ymd[:4]), int(ymd[4:6]), int(ymd[6:8]))
    except ValueError:
        return None


def shift_month(value: str, delta: int) -> str:
    """``value`` (YYYY-MM) moved by ``delta`` months, with no year limits.

    Args:
        value: the month to start from.
        delta: months to move (negative = earlier).

    Returns:
        The YYYY-MM month. Book reads around a month near 1900 or 2999 go past
        the §4.0d limits, which cover entered months only.
    """
    year, month = int(value[:4]), int(value[5:7])
    idx = year * 12 + (month - 1) + delta
    year, month0 = divmod(idx, 12)
    return f"{year:04d}-{month0 + 1:02d}"


def _window(end_month: str, months: int) -> tuple[str, str]:
    start_month = shift_month(end_month, 1 - months)
    ey, em = int(end_month[:4]), int(end_month[5:7])
    return f"{start_month[:4]}{start_month[5:7]}01", f"{ey:04d}{em:02d}{calendar.monthrange(ey, em)[1]:02d}"


def detect_window(end_month: str) -> tuple[str, str]:
    """The months of book data :func:`detect_recurring` needs: ``(first, last)``, ``YYYY-MM``.

    Args:
        end_month: the selected month the detection windows end with.

    Returns:
        The 25 months ending with ``end_month`` (the yearly window holds the monthly one).
    """
    return shift_month(end_month, 1 - YEARLY_MONTHS), end_month


def _require(book: BookData, first: str, last: str) -> None:
    # A snapshot that misses part of the window would silently drop members.
    if not (book.first_month <= first and last <= book.last_month):
        raise ValueError(f"book data covers {book.first_month}–{book.last_month}, not {first}–{last}")


def _median(values: Sequence[int]) -> int:
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2:
        return ordered[mid]
    # Even count: mean of the two middle values, rounded half up (§6.2).
    half = (Decimal(ordered[mid - 1]) + Decimal(ordered[mid])) / 2
    return int(half.quantize(Decimal(1), rounding=ROUND_HALF_UP))


_ID_RUN = re.compile(r"\d{4,}")


def description_key(desc: str) -> str:
    """Grouping key: casefolded, long digit runs (reference / ID numbers) masked, spaces collapsed."""
    return " ".join(_ID_RUN.sub("#", desc.casefold()).split())


def rule_text(desc: str) -> str:
    """Match-rule text for a description group (§6.2): the text every member shares.

    Args:
        desc: the most recent member's trimmed description.

    Returns:
        The longest stretch of ``desc`` between masked digit runs (the first if
        several are as long), trimmed; "" when nothing but digits is left. The
        whole description would carry this month's reference number, so the
        rule would never match next month's payment.
    """
    return max((part.strip() for part in _ID_RUN.split(desc)), key=len)


def tolerance_cents(amount: int, pct: str, abs_cents: int) -> int:
    """Amount tolerance ``max((pct / 100) × amount, abs)`` in cents (§6.3).

    Args:
        amount: the amount in effect (the group median in detection), in cents.
        pct: the percent part, as stored (e.g. "10").
        abs_cents: the absolute part, in cents.

    Returns:
        The tolerance, the percent part rounded once half up (§4.0b).
    """
    return max(round_cents(cents_to_decimal(abs(amount)) * Decimal(pct) / 100), abs_cents)


def _within_tolerance(amount: int, median: int, pct: str, abs_cents: int) -> bool:
    return abs(amount - median) <= tolerance_cents(median, pct, abs_cents)


def is_debt_payment(chart: BookChart, splits: Sequence[BookSplit]) -> bool:
    """True for a debt payment (§1.2, §6.1): a split reducing a CREDIT / LIABILITY account plus a BANK split.

    Args:
        chart: the book's accounts, for account types.
        splits: the transaction's non-zero, non-template splits.

    Returns:
        Whether the transaction is a debt payment. Reducing what's owed is a
        debit (positive quantity) before the sign flip.
    """
    types = [(chart.accounts.get(s.account_guid), s.quantity_num) for s in splits]
    reducing = any(a is not None and a.account_type in DEBT_TYPES and q > 0 for a, q in types)
    bank = any(a is not None and a.account_type == "BANK" for a, _q in types)
    return reducing and bank


@dataclass(frozen=True, slots=True)
class Member:
    """One book transaction taken as detection input (§6.2)."""

    tx_guid: str
    post_date: str  # YYYYMMDD, local
    enter_date: str
    description: str
    amount: int  # cents, positive
    counter_guid: str  # the INCOME / EXPENSE account (the BANK account for a debt payment)
    source_guid: str | None  # the BANK / CREDIT / LIABILITY account it was paid from or into
    day: int
    month_num: int
    accounts: tuple[str, ...] = ()  # every split's account


@dataclass(frozen=True, slots=True)
class Candidate:
    """A recurring group that passed the §6.2 test: what Add as entity / step 2 offers."""

    key: str  # "d:" + description key, or "a:" + counter account GUID
    kind: str
    frequency: str
    name: str
    amount: int
    day: int
    month_num: int | None
    counter_guid: str
    source_guid: str | None
    by_description: bool
    members: tuple[Member, ...] = ()


def detect_recurring(data: BudgetData, book: BookData, end_month: str) -> tuple[Candidate, ...]:
    """Recurring expenses and income not yet tracked (§6.2 step 2, §6.4 Untracked).

    Args:
        data: app data, for the Settings tolerance and the entities that already track.
        book: the book snapshot; it must cover :func:`detect_window` of ``end_month``.
        end_month: the selected month; the 12- and 25-month windows end with it.

    Returns:
        Monthly candidates, then yearly ones not already found monthly, in the
        book's read order, without groups a linked entity already matches.
    """
    _require(book, *detect_window(end_month))
    pct = str(data.settings["tolerance_pct"])
    abs_cents = int(data.settings["tolerance_abs"])
    monthly = _detect_window(book, end_month, MONTHLY_MONTHS, "monthly", pct, abs_cents)
    yearly = _detect_window(book, end_month, YEARLY_MONTHS, "yearly", pct, abs_cents)
    monthly_keys = {c.key for c in monthly}
    monthly_txs = {m.tx_guid for c in monthly for m in c.members}
    # Same group when the key matches or a member is shared; monthly wins (§6.2).
    yearly = [
        c for c in yearly if c.key not in monthly_keys and not any(m.tx_guid in monthly_txs for m in c.members)
    ]
    return tuple(c for c in (*monthly, *yearly) if not _already_tracked(data, book.chart, c))


def detect_recurring_from(store: Store, book: Book, end_month: str) -> tuple[Candidate, ...]:
    """Shell: load the app and book data for ``end_month`` and run :func:`detect_recurring`."""
    return detect_recurring(load(store), load_book_data(book, *detect_window(end_month)), end_month)


def _group_members(members: Sequence[Member]) -> dict[str, list[Member]]:
    """Description groups (``d:`` + key, ≥ 2 members), the rest by ``counter_guid`` (``a:`` + GUID)."""
    groups: dict[str, list[Member]] = {}
    leftovers: list[Member] = []
    by_desc: dict[str, list[Member]] = {}
    for mem in members:
        desc = mem.description.strip()
        if not desc:
            leftovers.append(mem)
            continue
        by_desc.setdefault(description_key(desc), []).append(mem)
    for key, group in by_desc.items():
        if len(group) < 2:
            leftovers.extend(group)
        else:
            groups[f"d:{key}"] = group
    by_acc: dict[str, list[Member]] = {}
    for mem in leftovers:
        by_acc.setdefault(mem.counter_guid, []).append(mem)
    for guid, group in by_acc.items():
        groups[f"a:{guid}"] = group
    return groups


def _detect_window(
    book: BookData, end_month: str, months: int, frequency: str, pct: str, abs_cents: int
) -> list[Candidate]:
    start_day, end_day = _window(end_month, months)
    groups = _group_members(_members(book, start_day, end_day))
    out: list[Candidate] = []
    for key, group in groups.items():
        cand = _test_group(book.chart, key, group, frequency, end_month, pct, abs_cents)
        if cand is not None:
            out.append(cand)
    return out


def _tx_splits(
    book: BookData, start_day: str, end_day: str, touching: str | None = None
) -> Iterator[tuple[BookTx, tuple[BookSplit, ...]]]:
    """Transactions in the window with their splits, without zero and template splits (§6.1).

    ``touching`` keeps only transactions with a split (of any amount) in that account.
    """
    for tx in book.transactions:
        if not in_days(tx, start_day, end_day):
            continue
        if touching is not None and not any(s.account_guid == touching for s in tx.splits):
            continue
        kept = tuple(s for s in tx.splits if s.quantity_num and not is_template(book.chart, s.account_guid))
        if kept:
            yield tx, kept


def _members(book: BookData, start_day: str, end_day: str) -> list[Member]:
    chart = book.chart
    members: list[Member] = []
    for tx, splits in _tx_splits(book, start_day, end_day):
        if is_debt_payment(chart, splits):
            continue  # §6.2: debt payments are that debt's payment, not detection input
        counter = _pick_split(chart, splits, {"INCOME", "EXPENSE"})
        if counter is None:
            continue
        acc = chart.accounts.get(counter.account_guid)
        if acc is None or acc.hidden or acc.placeholder or is_foreign(chart, acc):
            continue  # §6.2: foreign, placeholder or hidden counter accounts are excluded
        if acc.account_type not in {"INCOME", "EXPENSE"}:
            continue
        source = _pick_split(chart, splits, {"BANK", *DEBT_TYPES})
        amount_guid = source.account_guid if source is not None else counter.account_guid
        amount = abs(splits_cents(s for s in splits if s.account_guid == amount_guid))
        ymd = _ymd(tx.post_date)
        d = _as_date(ymd)
        if d is None or amount <= 0:
            continue
        members.append(
            Member(
                tx_guid=tx.guid,
                post_date=ymd,
                enter_date=tx.enter_date,
                description=tx.description.strip(),
                amount=amount,
                counter_guid=acc.guid,
                source_guid=source.account_guid if source is not None else None,
                day=d.day,
                month_num=d.month,
                accounts=tuple(s.account_guid for s in splits),
            )
        )
    return members


def _pick_split(chart: BookChart, splits: Sequence[BookSplit], types: set[str]) -> BookSplit | None:
    """The split of one of ``types`` with the largest absolute amount; ties: lower split GUID (§6.1)."""
    ranked = [
        (abs(split_cents(s)), s.guid, s)
        for s in splits
        if (acc := chart.accounts.get(s.account_guid)) is not None and acc.account_type in types
    ]
    if not ranked:
        return None
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return ranked[0][2]


def _recurring_members(
    group: Sequence[Member], frequency: str, end_month: str, pct: str, abs_cents: int
) -> tuple[Member, ...] | None:
    """The kept members, oldest first, if ``group`` passes the §6.2 test for ``frequency``; else None.

    Args:
        group: one description or account group.
        frequency: "monthly" (≥ 3 kept, gaps 25–35 days, one in the last 2 months)
            or "yearly" (≥ 2 kept, gaps 350–380 days, one in the last 13 months).
        end_month: the selected month.
        pct, abs_cents: the Settings tolerance around the group's median amount.

    Returns:
        The members within tolerance of the median, oldest first, or None.
    """
    if len(group) < 2:
        return None
    median = _median([m.amount for m in group])
    kept = sorted(
        (m for m in group if _within_tolerance(m.amount, median, pct, abs_cents)),
        key=lambda m: (m.post_date, m.enter_date, m.tx_guid),
    )
    min_n = 3 if frequency == "monthly" else 2
    if len(kept) < min_n:
        return None
    lo, hi = (25, 35) if frequency == "monthly" else (350, 380)
    for prev, cur in itertools.pairwise(kept):
        a, b = _as_date(prev.post_date), _as_date(cur.post_date)
        if a is None or b is None:
            return None
        gap = (b - a).days
        if gap < lo or gap > hi:
            return None
    recent = kept[-1]
    lookback = 1 if frequency == "monthly" else 12
    recent_from = shift_month(end_month, -lookback)
    recent_month = f"{recent.post_date[:4]}-{recent.post_date[4:6]}"
    if recent_month < recent_from or recent_month > end_month:
        return None
    return tuple(kept)


def _test_group(
    chart: BookChart,
    key: str,
    group: Sequence[Member],
    frequency: str,
    end_month: str,
    pct: str,
    abs_cents: int,
) -> Candidate | None:
    kept = _recurring_members(group, frequency, end_month, pct, abs_cents)
    if kept is None:
        return None
    recent = kept[-1]
    acc = chart.accounts.get(recent.counter_guid)
    if acc is None:
        return None
    kind = "income" if acc.account_type == "INCOME" else "expense"
    by_description = key.startswith("d:")
    name = recent.description if by_description else acc.name
    return Candidate(
        key=key,
        kind=kind,
        frequency=frequency,
        name=name,
        amount=recent.amount,
        day=recent.day,
        month_num=recent.month_num if frequency == "yearly" else None,
        counter_guid=recent.counter_guid,
        source_guid=recent.source_guid,
        by_description=by_description,
        members=kept,
    )


def detect_debt_payment(book: BookData, guid: str, end_month: str, pct: str, abs_cents: int) -> Member | None:
    """Step-1 loan detection (§6.2): the most recent member of the loan's recurring payment.

    Args:
        book: the book snapshot; it must cover the 12 months ending with ``end_month``.
        guid: the loan's CREDIT / LIABILITY book account.
        end_month: the selected month; the 12-month detection window ends with it.
        pct, abs_cents: the Settings tolerance (§6.3 default).

    Returns:
        The most recent member (its ``amount`` is the BANK split's absolute
        amount, ``counter_guid`` that split's BANK account), or None when no
        group passes the monthly test.
    """
    _require(book, shift_month(end_month, 1 - MONTHLY_MONTHS), end_month)
    chart = book.chart
    start_day, end_day = _window(end_month, MONTHLY_MONTHS)
    members: list[Member] = []
    for tx, splits in _tx_splits(book, start_day, end_day, touching=guid):
        reducing = [s for s in splits if s.account_guid == guid and s.quantity_num > 0]
        banks = [s for s in splits if _type_of(chart.accounts, s.account_guid) == "BANK"]
        d = _as_date(_ymd(tx.post_date))
        if not reducing or not banks or d is None:
            continue
        bank = min(banks, key=lambda s: (-abs(split_cents(s)), s.guid))
        members.append(
            Member(
                tx_guid=tx.guid,
                post_date=_ymd(tx.post_date),
                enter_date=tx.enter_date,
                description=tx.description.strip(),
                amount=abs(split_cents(bank)),
                counter_guid=bank.account_guid,
                source_guid=bank.account_guid,
                day=d.day,
                month_num=d.month,
                accounts=tuple(s.account_guid for s in splits),
            )
        )
    passing = [
        kept
        for group in _group_members(members).values()
        if (kept := _recurring_members(group, "monthly", end_month, pct, abs_cents)) is not None
    ]
    if not passing:
        return None
    # Latest most recent member, then more members, then the lower BANK account GUID:
    # max() keeps the first of equals, so pre-sort by that GUID.
    ordered = sorted(passing, key=lambda kept: kept[-1].counter_guid)
    best = max(ordered, key=lambda kept: ((kept[-1].post_date, kept[-1].enter_date, kept[-1].tx_guid), len(kept)))
    return best[-1]


def _type_of(accounts: Mapping[str, BookAccount], guid: str) -> str | None:
    acc = accounts.get(guid)
    return acc.account_type if acc is not None else None


def _already_tracked(data: BudgetData, chart: BookChart, cand: Candidate) -> bool:
    """True if any kept member meets the §6.1 link conditions of a linked entity (§6.2 step 2, §6.4 Untracked).

    Args:
        data: app data: the entities and their match rules.
        chart: the book's accounts, to drop Link-broken entities.
        cand: the candidate group.

    Returns:
        Whether an entity already tracks it. Entities count whatever their
        start and end months; Link-broken ones don't.
    """
    texts = {eid: _rule_text_of(rule) for eid, rule in data.rules.items()}
    tracking = [
        e
        for e in data.entities
        if e.kind in ("expense", "income", "loan", "card")
        and (e.gnucash_account or texts.get(e.id))
        and not (e.gnucash_account and ineligible_reason(chart, e.gnucash_account, e.kind) is not None)
    ]
    return any(_meets_link(e, texts.get(e.id, ""), mem) for mem in cand.members for e in tracking)


def _rule_text_of(rule: Rule) -> str:
    return (rule.description_contains or "").strip()


def _meets_link(ent: Entity, text: str, mem: Member) -> bool:
    """Book account / rule (and debt-payment) conditions of §6.1, without window or tolerance."""
    if ent.kind in ("loan", "card") and ent.gnucash_account:
        # Such a debt matches only debt payments, and members never are one (§6.2 input).
        return False
    if ent.gnucash_account and ent.gnucash_account not in mem.accounts:
        return False
    return not (text and text.casefold() not in mem.description.casefold())
