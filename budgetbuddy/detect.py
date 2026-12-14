"""Recurring expense/income detection from past GnuCash transactions."""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from budgetbuddy.gnucash import Book
from budgetbuddy.model import Store
from budgetbuddy.money import cents_to_decimal
from budgetbuddy.months import add_months, last_day, split_month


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


def _window(end_month: str, months: int) -> tuple[str, str]:
    start_month = add_months(end_month, 1 - months)
    sy, sm = split_month(start_month)
    ey, em = split_month(end_month)
    return f"{sy:04d}{sm:02d}01", f"{ey:04d}{em:02d}{last_day(ey, em):02d}"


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


def _within_tolerance(amount: int, median: int, pct: str, abs_cents: int) -> bool:
    from decimal import Decimal

    limit = max(int(cents_to_decimal(median) * (Decimal(pct) / 100) * 100), abs_cents)
    return abs(amount - median) <= limit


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
    yearly = [c for c in yearly if c.key not in monthly_keys]
    found = monthly + yearly
    return [c for c in found if not _already_tracked(store, c)]


def _detect_window(
    book: Book, end_month: str, months: int, frequency: str, pct: str, abs_cents: int
) -> list[Candidate]:
    start_day, end_day = _window(end_month, months)
    members = _members(book, start_day, end_day)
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

    out: list[Candidate] = []
    for key, group in groups.items():
        cand = _test_group(book, key, group, frequency, end_month, months, pct, abs_cents)
        if cand is not None:
            out.append(cand)
    return out


def _members(book: Book, start_day: str, end_day: str) -> list[Member]:
    rows = book.conn.execute(
        """SELECT t.guid AS tx, local_date(t.post_date) AS post_date, t.enter_date, t.description,
                  s.guid AS split_guid, s.account_guid, s.quantity_num, s.quantity_denom
           FROM transactions t JOIN splits s ON s.tx_guid = t.guid
           WHERE replace(local_date(t.post_date), '-', '') BETWEEN ? AND ?""",
        (start_day, end_day),
    ).fetchall()
    by_tx: dict[str, list] = {}
    for row in rows:
        if not row["quantity_num"] or book.is_template(row["account_guid"]):
            continue  # §6.1: zero-quantity and template splits are ignored
        by_tx.setdefault(row["tx"], []).append(row)
    members: list[Member] = []
    for tx, splits in by_tx.items():
        counter = _pick_split(book, splits, {"INCOME", "EXPENSE"})
        if counter is None:
            continue
        acc = book.account(counter["account_guid"])
        if acc is None or acc.hidden or acc.placeholder or book.is_foreign(acc):
            continue  # §6.2: foreign, placeholder or hidden counter accounts are excluded
        if acc.account_type not in {"INCOME", "EXPENSE"}:
            continue
        source = _pick_split(book, splits, {"BANK", "CREDIT", "LIABILITY"})
        if source is not None:
            amount = abs(
                book.summed_quantity_cents(
                    [
                        (s["quantity_num"], s["quantity_denom"])
                        for s in splits
                        if s["account_guid"] == source["account_guid"]
                    ]
                )
            )
            source_guid = source["account_guid"]
        else:
            amount = abs(
                book.summed_quantity_cents(
                    [
                        (s["quantity_num"], s["quantity_denom"])
                        for s in splits
                        if s["account_guid"] == counter["account_guid"]
                    ]
                )
            )
            source_guid = None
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
                source_guid=source_guid,
                day=d.day,
                month_num=d.month,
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


def _test_group(
    book: Book,
    key: str,
    group: list[Member],
    frequency: str,
    end_month: str,
    months: int,
    pct: str,
    abs_cents: int,
) -> Candidate | None:
    if len(group) < 2:
        return None
    median = _median([m.amount for m in group])
    if key.startswith("d:"):
        kept = list(group)  # same payee: amounts may vary (utilities), keep every payment
    else:
        kept = [m for m in group if _within_tolerance(m.amount, median, pct, abs_cents)]
    min_n = 3 if frequency == "monthly" else 2
    if len(kept) < min_n:
        return None
    kept.sort(key=lambda m: (m.post_date, m.enter_date, m.tx_guid))
    lo, hi = (20, 40) if frequency == "monthly" else (350, 380)
    for prev, cur in itertools.pairwise(kept):
        a, b = _as_date(prev.post_date), _as_date(cur.post_date)
        if a is None or b is None:
            return None
        gap = (b - a).days
        if gap < lo or gap > hi:
            return None
    recent = kept[-1]
    lookback = 1 if frequency == "monthly" else 12
    recent_from = add_months(end_month, -lookback)
    recent_month = f"{recent.post_date[:4]}-{recent.post_date[4:6]}"
    if recent_month < recent_from or recent_month > end_month:
        return None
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


def _already_tracked(store: Store, cand: Candidate) -> bool:
    linked = [
        e
        for e in store.entities()
        if e.kind in ("expense", "income", "loan", "card") and e.gnucash_account
    ]
    if not linked:
        return False
    rules = {
        r["entity_id"]: (r["description_contains"] or "")
        for r in store.conn.execute("SELECT entity_id, description_contains FROM rules")
    }
    for mem in cand.members:
        desc = mem.description
        for ent in linked:
            if ent.gnucash_account != mem.counter_guid:
                continue
            text = rules.get(ent.id, "")
            if text and text.casefold() not in desc.casefold():
                continue
            return True
    return False
