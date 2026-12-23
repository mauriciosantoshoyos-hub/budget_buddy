"""Recurring expense/income detection from past GnuCash transactions."""

from __future__ import annotations

import calendar
import itertools
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from budgetbuddy.gnucash import Book
from budgetbuddy.model import Store
from budgetbuddy.money import cents_to_decimal, round_cents


def _ymd(raw: str) -> str:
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

    value: the month to start from.
    delta: months to move (negative = earlier).
    Returns the YYYY-MM month. Book reads around a month near 1900 or 2999 go
    past the §4.0d limits, which cover entered months only.
    """
    year, month = int(value[:4]), int(value[5:7])
    idx = year * 12 + (month - 1) + delta
    year, month0 = divmod(idx, 12)
    return f"{year:04d}-{month0 + 1:02d}"


def _window(end_month: str, months: int) -> tuple[str, str]:
    start_month = shift_month(end_month, 1 - months)
    ey, em = int(end_month[:4]), int(end_month[5:7])
    return f"{start_month[:4]}{start_month[5:7]}01", f"{ey:04d}{em:02d}{calendar.monthrange(ey, em)[1]:02d}"


def _abs_cents(book: Book, num: int, denom: int) -> int:
    return abs(book.quantity_cents(num, denom))


def _median(values: list[int]) -> int:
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

    desc: the most recent member's trimmed description.
    Returns the longest stretch of ``desc`` between masked digit runs (the
    first if several are as long), trimmed; "" when nothing but digits is
    left. The whole description would carry this month's reference number,
    so the rule would never match next month's payment.
    """
    return max((part.strip() for part in _ID_RUN.split(desc)), key=len)


def tolerance_cents(amount: int, pct: str, abs_cents: int) -> int:
    """Amount tolerance ``max((pct / 100) × amount, abs)`` in cents (§6.3).

    amount: the amount in effect (the group median in detection), in cents.
    pct: the percent part, as stored (e.g. "10").
    abs_cents: the absolute part, in cents.
    Returns the tolerance, the percent part rounded once half up (§4.0b).
    """
    return max(round_cents(cents_to_decimal(abs(amount)) * Decimal(pct) / 100), abs_cents)


def _within_tolerance(amount: int, median: int, pct: str, abs_cents: int) -> bool:
    return abs(amount - median) <= tolerance_cents(median, pct, abs_cents)


def is_debt_payment(book: Book, splits: list) -> bool:
    """True for a debt payment (§1.2, §6.1): a split reducing a CREDIT / LIABILITY account plus a BANK split.

    book: the open book, for account types.
    splits: the transaction's non-zero, non-template split rows
        (``account_guid``, ``quantity_num``).
    Returns whether the transaction is a debt payment. Reducing what's owed
    is a debit (positive quantity) before the sign flip.
    """
    types = [(book.account(s["account_guid"]), int(s["quantity_num"])) for s in splits]
    reducing = any(a is not None and a.account_type in ("CREDIT", "LIABILITY") and q > 0 for a, q in types)
    bank = any(a is not None and a.account_type == "BANK" for a, _q in types)
    return reducing and bank


@dataclass
class Member:
    tx_guid: str
    post_date: str
    enter_date: str
    description: str
    amount: int
    counter_guid: str
    source_guid: str | None
    day: int
    month_num: int
    accounts: tuple[str, ...] = ()


@dataclass
class Candidate:
    key: str
    kind: str
    frequency: str
    name: str
    amount: int
    day: int
    month_num: int | None
    counter_guid: str
    source_guid: str | None
    by_description: bool
    members: list[Member] = field(default_factory=list)


def detect_recurring(store: Store, book: Book, end_month: str) -> list[Candidate]:
    settings = store.settings()
    pct = str(settings["tolerance_pct"])
    abs_cents = int(settings["tolerance_abs"])
    monthly = _detect_window(book, end_month, 12, "monthly", pct, abs_cents)
    yearly = _detect_window(book, end_month, 25, "yearly", pct, abs_cents)
    monthly_keys = {c.key for c in monthly}
    monthly_txs = {m.tx_guid for c in monthly for m in c.members}
    # Same group when the key matches or a member is shared; monthly wins (§6.2).
    yearly = [
        c for c in yearly if c.key not in monthly_keys and not any(m.tx_guid in monthly_txs for m in c.members)
    ]
    found = monthly + yearly
    return [c for c in found if not _already_tracked(store, book, c)]


def _group_members(members: list[Member]) -> dict[str, list[Member]]:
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
    book: Book, end_month: str, months: int, frequency: str, pct: str, abs_cents: int
) -> list[Candidate]:
    start_day, end_day = _window(end_month, months)
    groups = _group_members(_members(book, start_day, end_day))
    out: list[Candidate] = []
    for key, group in groups.items():
        cand = _test_group(book, key, group, frequency, end_month, pct, abs_cents)
        if cand is not None:
            out.append(cand)
    return out


def _tx_splits(book: Book, start_day: str, end_day: str, where: str = "", args: tuple = ()) -> dict[str, list]:
    """Book splits by transaction in the window, without zero and template splits (§6.1)."""
    rows = book.conn.execute(
        f"""SELECT t.guid AS tx, local_date(t.post_date) AS post_date, t.enter_date, t.description,
                  s.guid AS split_guid, s.account_guid, s.quantity_num, s.quantity_denom
           FROM transactions t JOIN splits s ON s.tx_guid = t.guid
           WHERE replace(local_date(t.post_date), '-', '') BETWEEN ? AND ? {where}""",
        (start_day, end_day, *args),
    ).fetchall()
    by_tx: dict[str, list] = {}
    for row in rows:
        if not row["quantity_num"] or book.is_template(row["account_guid"]):
            continue
        by_tx.setdefault(row["tx"], []).append(row)
    return by_tx


def _members(book: Book, start_day: str, end_day: str) -> list[Member]:
    members: list[Member] = []
    for tx, splits in _tx_splits(book, start_day, end_day).items():
        if is_debt_payment(book, splits):
            continue  # §6.2: debt payments are that debt's payment, not detection input
        counter = _pick_split(book, splits, {"INCOME", "EXPENSE"})
        if counter is None:
            continue
        acc = book.account(counter["account_guid"])
        if acc is None or acc.hidden or acc.placeholder or book.is_foreign(acc):
            continue  # §6.2: foreign, placeholder or hidden counter accounts are excluded
        if acc.account_type not in {"INCOME", "EXPENSE"}:
            continue
        source = _pick_split(book, splits, {"BANK", "CREDIT", "LIABILITY"})
        amount_guid = source["account_guid"] if source is not None else counter["account_guid"]
        amount = abs(
            book.summed_quantity_cents(
                [(s["quantity_num"], s["quantity_denom"]) for s in splits if s["account_guid"] == amount_guid]
            )
        )
        ymd = _ymd(splits[0]["post_date"])
        d = _as_date(ymd)
        if d is None or amount <= 0:
            continue
        members.append(
            Member(
                tx_guid=tx,
                post_date=ymd,
                enter_date=str(splits[0]["enter_date"] or ""),
                description=(splits[0]["description"] or "").strip(),
                amount=amount,
                counter_guid=acc.guid,
                source_guid=source["account_guid"] if source is not None else None,
                day=d.day,
                month_num=d.month,
                accounts=tuple(s["account_guid"] for s in splits),
            )
        )
    return members


def _pick_split(book: Book, splits: list, types: set[str]):
    ranked = []
    for split in splits:
        acc = book.account(split["account_guid"])
        if acc is None or acc.account_type not in types:
            continue
        ranked.append((_abs_cents(book, split["quantity_num"], split["quantity_denom"]), split["split_guid"], split))
    if not ranked:
        return None
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return ranked[0][2]


def _recurring_members(
    group: list[Member], frequency: str, end_month: str, pct: str, abs_cents: int
) -> list[Member] | None:
    """The kept members, oldest first, if ``group`` passes the §6.2 test for ``frequency``; else None."""
    if len(group) < 2:
        return None
    median = _median([m.amount for m in group])
    kept = [m for m in group if _within_tolerance(m.amount, median, pct, abs_cents)]
    min_n = 3 if frequency == "monthly" else 2
    if len(kept) < min_n:
        return None
    kept.sort(key=lambda m: (m.post_date, m.enter_date, m.tx_guid))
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
    return kept


def _test_group(
    book: Book,
    key: str,
    group: list[Member],
    frequency: str,
    end_month: str,
    pct: str,
    abs_cents: int,
) -> Candidate | None:
    kept = _recurring_members(group, frequency, end_month, pct, abs_cents)
    if kept is None:
        return None
    recent = kept[-1]
    acc = book.account(recent.counter_guid)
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


def detect_debt_payment(book: Book, guid: str, end_month: str, pct: str, abs_cents: int) -> Member | None:
    """Step-1 loan detection (§6.2): the most recent member of the loan's recurring payment.

    book: the open book.
    guid: the loan's CREDIT / LIABILITY book account.
    end_month: the selected month; the 12-month detection window ends with it.
    pct, abs_cents: the Settings tolerance (§6.3 default).
    Returns the most recent member (its ``amount`` is the BANK split's absolute
    amount, ``counter_guid`` that split's BANK account), or None when no group
    passes the monthly test.
    """
    start_day, end_day = _window(end_month, 12)
    by_tx = _tx_splits(
        book, start_day, end_day, "AND t.guid IN (SELECT tx_guid FROM splits WHERE account_guid = ?)", (guid,)
    )
    members: list[Member] = []
    for tx, splits in by_tx.items():
        reducing = [s for s in splits if s["account_guid"] == guid and int(s["quantity_num"]) > 0]
        banks = [s for s in splits if (a := book.account(s["account_guid"])) is not None and a.account_type == "BANK"]
        d = _as_date(_ymd(splits[0]["post_date"]))
        if not reducing or not banks or d is None:
            continue
        bank = min(banks, key=lambda s: (-_abs_cents(book, s["quantity_num"], s["quantity_denom"]), s["split_guid"]))
        members.append(
            Member(
                tx_guid=tx,
                post_date=_ymd(splits[0]["post_date"]),
                enter_date=str(splits[0]["enter_date"] or ""),
                description=(splits[0]["description"] or "").strip(),
                amount=_abs_cents(book, bank["quantity_num"], bank["quantity_denom"]),
                counter_guid=bank["account_guid"],
                source_guid=bank["account_guid"],
                day=d.day,
                month_num=d.month,
                accounts=tuple(s["account_guid"] for s in splits),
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


def _already_tracked(store: Store, book: Book, cand: Candidate) -> bool:
    """True if any kept member meets the §6.1 link conditions of a linked entity (§6.2 step 2, §6.4 Untracked).

    Entities count whatever their start and end months; Link-broken ones don't.
    """
    from budgetbuddy.bookpick import ineligible_reason

    rules = {
        r["entity_id"]: (r["description_contains"] or "").strip()
        for r in store.conn.execute("SELECT entity_id, description_contains FROM rules")
    }
    tracking = [
        e
        for e in store.entities()
        if e.kind in ("expense", "income", "loan", "card")
        and (e.gnucash_account or rules.get(e.id))
        and not (e.gnucash_account and ineligible_reason(book, e.gnucash_account, e.kind) is not None)
    ]
    return any(_meets_link(e, rules.get(e.id, ""), mem) for mem in cand.members for e in tracking)


def _meets_link(ent, text: str, mem: Member) -> bool:
    """Book account / rule (and debt-payment) conditions of §6.1, without window or tolerance."""
    if ent.kind in ("loan", "card") and ent.gnucash_account:
        # Such a debt matches only debt payments, and members never are one (§6.2 input).
        return False
    if ent.gnucash_account and ent.gnucash_account not in mem.accounts:
        return False
    return not (text and text.casefold() not in mem.description.casefold())
