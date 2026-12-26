"""Month tab rows and totals (§5.1). No Tk.

Pure: :func:`build_month` and its helpers take a :class:`~budgetbuddy.snapshot.BudgetData`
and the month and return frozen results; nothing here reads the database, the clock
or any global, and nothing passed in is changed. The shell loads the snapshot
(``snapshot.load``) and hands it in.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from budgetbuddy.errors import ValidationError
from budgetbuddy.model import Entity
from budgetbuddy.money import format_money
from budgetbuddy.months import clamp_day, split_month
from budgetbuddy.projection import balance_at, payments_made, rolled_balances
from budgetbuddy.snapshot import (
    BudgetData,
    MonthEntry,
    amount_in_effect,
    entity_by_id,
)

SECTIONS = (
    "checking",
    "spent_from_checking",
    "credit_cards",
    "loans",
    "charged_to_cards",
    "income",
)

SECTION_TITLES = {
    "checking": "Checking",
    "spent_from_checking": "Spent from Checking",
    "credit_cards": "Credit Cards",
    "loans": "Loans",
    "charged_to_cards": "Charged to Cards",
    "income": "Income",
}

BILL_SECTIONS = ("spent_from_checking", "credit_cards", "loans")  # rows that count as Expenses

STATUS_PAID = "✓ Paid"
STATUS_DUE = "● Due"
STATUS_ZERO = "—"  # a bill of $0 this month: neither Paid nor Due
STATUS_ON_CARD = "On card"


@dataclass(frozen=True, slots=True)
class MonthRow:
    """One row of the Month tab (§5.1)."""

    entity: Entity
    section: str
    amount_cents: int | None
    auto_cents: int | None
    status: str
    detail: str
    pay_label: str
    day: int | None
    notes_glyph: str
    overlap: bool
    overlap_with: tuple[str, ...] = ()
    type_name: str = ""


@dataclass(frozen=True, slots=True)
class MonthTotals:
    """The Month tab's totals line (§5.1), in cents.

    income: every Income row.
    expenses: every bill row (Spent from Checking, Credit Cards, Loans) except $0 ones.
    paid / due: the part of ``expenses`` marked Paid / still Due.
    left_over: income − expenses.
    checking: the checking accounts' balances on day 1 of the month.
    end_checking: checking + income − expenses, if everything is paid as shown.
    sections: section key -> the sum of its rows' amounts (the section header figure).
    """

    income: int
    expenses: int
    paid: int
    due: int
    left_over: int
    checking: int
    end_checking: int
    sections: Mapping[str, int]


@dataclass(frozen=True, slots=True)
class MonthView:
    """Everything the Month tab shows for one month.

    rows: section key -> its rows, in display order (every key of SECTIONS is present).
    totals: the totals line.
    """

    rows: Mapping[str, tuple[MonthRow, ...]]
    totals: MonthTotals


def is_bill(entity: Entity) -> bool:
    """Return whether ``entity`` is a bill with a Paid / Due status (§5.3).

    Args:
        entity: the entity, with ``pay_from_kind`` in ``extra`` (see :func:`attach_kinds`).

    Returns:
        True for loans, cards and expenses paid from a checking account.
    """
    if entity.kind in ("loan", "card"):
        return True
    if entity.kind == "expense" and entity.pay_from is not None:
        return bool(entity.extra.get("pay_from_kind") == "checking")
    return False


def is_card_charge(entity: Entity) -> bool:
    """Return whether ``entity`` is an expense charged to a card (glossary: Card charge).

    Args:
        entity: the entity, with ``pay_from_kind`` in ``extra``.

    Returns:
        True when it is an expense whose Pay from is a card.
    """
    return entity.kind == "expense" and entity.extra.get("pay_from_kind") == "card"


def _month_distance(a: str, b: str) -> int:
    """Return how many months apart ``a`` and ``b`` are (always ≥ 0)."""
    (ya, ma), (yb, mb) = split_month(a), split_month(b)
    return abs((ya - yb) * 12 + ma - mb)


def nearest_month_with_items(data: BudgetData, month: str) -> str | None:
    """Return the closest month that has an item in range, when ``month`` has none (§5.1).

    Args:
        data: the snapshot whose entities are looked at.
        month: the selected month, ``YYYY-MM``.

    Returns:
        The nearest start month after ``month`` or end month before it (the later
        one on a tie); None when there are no entities or one is in range in ``month``.
    """
    entities = data.entities
    if not entities or any(e.is_in_range(month) for e in entities):
        return None
    later = [e.start_month for e in entities if e.start_month > month]
    earlier = [e.end_month for e in entities if e.end_month and e.end_month < month]
    after = min(later) if later else None
    before = max(earlier) if earlier else None
    if after is None or before is None:
        return after or before
    return after if _month_distance(after, month) <= _month_distance(before, month) else before


def _kinds_from(data: BudgetData) -> Mapping[int, str]:
    """Return entity id -> kind for every entity in ``data``."""
    return {e.id: e.kind for e in data.entities}


def attach_kinds(data: BudgetData, entity: Entity) -> Entity:
    """Return ``entity`` with the kinds of its Pay from / Deposit to accounts in ``extra``.

    Args:
        data: the snapshot the accounts are looked up in.
        entity: the entity; it is not changed.

    Returns:
        A copy whose ``extra`` also holds ``pay_from_kind`` / ``deposit_to_kind`` (None
        when the account is unknown), or ``entity`` itself when both are already there
        or unset. Kinds already in ``extra`` are kept.
    """
    need_pay = entity.pay_from is not None and "pay_from_kind" not in entity.extra
    need_dep = entity.deposit_to is not None and "deposit_to_kind" not in entity.extra
    if not (need_pay or need_dep):
        return entity
    kinds = _kinds_from(data)
    extra = dict(entity.extra)
    if need_pay and entity.pay_from is not None:
        extra["pay_from_kind"] = kinds.get(entity.pay_from)
    if need_dep and entity.deposit_to is not None:
        extra["deposit_to_kind"] = kinds.get(entity.deposit_to)
    return dataclasses.replace(entity, extra=extra)


def section_key(entity: Entity) -> str | None:
    """Return the Month tab section ``entity`` belongs in (§5.1).

    Args:
        entity: the entity, with ``pay_from_kind`` in ``extra``.

    Returns:
        A key of SECTIONS, or None for an unknown kind.
    """
    kind = entity.kind
    if kind == "expense":
        return "charged_to_cards" if is_card_charge(entity) else "spent_from_checking"
    return {"checking": "checking", "card": "credit_cards", "loan": "loans", "income": "income"}.get(kind)


def _name_of(data: BudgetData, entity_id: int | None) -> str:
    """Return the name of entity ``entity_id`` in ``data``; "" when unset or unknown."""
    found = entity_by_id(data, entity_id) if entity_id is not None else None
    return found.name if found is not None else ""


def _stored_amount(data: BudgetData, entity_id: int, month: str) -> int | None:
    """Return the amount history row in effect for ``entity_id`` in ``month`` (None: none / Auto)."""
    return amount_in_effect(data.amounts.get(entity_id, ()), month)


def card_charges_total(data: BudgetData, card_id: int, month: str) -> int:
    """Return the card's Auto payment for ``month``: its card charges shown that month.

    Args:
        data: the snapshot.
        card_id: the credit card's entity id.
        month: the month, ``YYYY-MM``.

    Returns:
        Cents: the sum of the amounts in effect of every expense shown in ``month``
        whose Pay from is the card (a charge with no amount counts as 0).
    """
    return sum(
        _stored_amount(data, e.id, month) or 0
        for e in data.entities
        if e.kind == "expense" and e.pay_from == card_id and e.is_shown(month)
    )


def amount_for(data: BudgetData, ent: Entity, month: str) -> int | None:
    """Return the amount ``ent`` shows in ``month`` before any payment cap.

    Args:
        data: the snapshot.
        ent: the entity.
        month: the month, ``YYYY-MM``.

    Returns:
        Checking: its balance on day 1 of ``month``, carried forward. Card: the set
        payment, or the card charges total when on Auto. Others: the amount in effect.
        None when nothing is set.
    """
    if ent.kind == "checking":
        return balance_at(data, ent, month)
    stored = _stored_amount(data, ent.id, month)
    if ent.kind == "card" and stored is None:
        return card_charges_total(data, ent.id, month)
    return stored


def _balance_detail(ent: Entity, carried: bool) -> str:
    """Return a checking row's Detail: where its balance comes from."""
    if not ent.balance_as_of:
        return ""
    return f"carried from {ent.balance_as_of}" if carried else f"as of {ent.balance_as_of}"


def type_label(data: BudgetData, ent: Entity) -> str:
    """Return the name of ``ent``'s entity type.

    Args:
        data: the snapshot holding the types.
        ent: the entity.

    Returns:
        The type's name. Raises ValidationError("Unknown type.") when it is not in ``data``.
    """
    found = next((t for t in data.types if t.id == ent.type_id), None)
    if found is None:
        raise ValidationError("Unknown type.")
    return found.name


def _type_name(data: BudgetData, ent: Entity) -> str:
    """Return the name of ``ent``'s type, or "" when the type is unknown (the Type column)."""
    found = next((t for t in data.types if t.id == ent.type_id), None)
    return found.name if found is not None else ""


def month_entry(data: BudgetData, entity_id: int, month: str) -> MonthEntry | None:
    """Return the entity's status and this-month note for ``month``, or None when none is stored."""
    return data.month_entries.get((entity_id, month))


def status_text(data: BudgetData, ent: Entity, month: str, amount: int | None) -> str:
    """Return the Status cell for ``ent`` in ``month`` (§5.3).

    Args:
        data: the snapshot holding the month entries.
        ent: the entity, with ``pay_from_kind`` in ``extra``.
        month: the month, ``YYYY-MM``.
        amount: the amount the row shows (after any payment cap).

    Returns:
        "On card" for a card charge, "" for a non-bill, "—" for a $0 bill, else
        "✓ Paid" when marked paid and "● Due" otherwise.
    """
    if is_card_charge(ent):
        return STATUS_ON_CARD
    if not is_bill(ent):
        return ""
    if amount == 0:
        return STATUS_ZERO
    entry = month_entry(data, ent.id, month)
    if entry is None or entry.paid in (None, 0):
        return STATUS_DUE
    return STATUS_PAID


def _notes_glyph(data: BudgetData, ent: Entity, month: str) -> str:
    """Return the Notes cell: ● when an Always or this-month note is set, else ○ (§5.2a)."""
    entry = month_entry(data, ent.id, month)
    return "●" if ent.notes or (entry is not None and entry.note) else "○"


def _pay_day_detail(
    data: BudgetData,
    ent: Entity,
    rolled: Mapping[int, int],
    capped: Mapping[int, int],
    amount: int | None,
    set_amount: int | None,
    auto: int | None,
) -> tuple[int | None, str, str]:
    """Return a row's (Day, Pay from / to label, Detail) by kind.

    Args:
        data: the snapshot (account names).
        ent: the entity.
        rolled: account balances carried forward to day 1 of the month.
        capped: debt id -> what its payment really comes to, when that differs.
        amount: the row's amount after the cap.
        set_amount: the amount before the cap.
        auto: the card's Auto figure (cards only).
    """
    if ent.kind == "checking":
        return None, "", _balance_detail(ent, ent.id in rolled)
    if ent.kind == "income":
        return ent.deposit_day, _name_of(data, ent.deposit_to), ent.category or ""
    pay = _name_of(data, ent.pay_from)
    if ent.kind == "expense":
        return ent.due_day, pay, ent.category or ""
    if ent.kind == "card":
        detail = f"auto {format_money(auto or 0)}"
        if ent.id in capped:
            detail += f" · owes {format_money(amount or 0)} of {format_money(set_amount or 0)}"
        return ent.due_day, pay, detail
    bal = rolled.get(ent.id, ent.balance)
    detail = format_money(bal) if bal is not None else ""
    if ent.id in capped:
        detail += f" · last payment {format_money(amount or 0)}"
    return ent.due_day, pay, detail


def _overlaps(data: BudgetData, ent: Entity, same_name: tuple[Entity, ...]) -> tuple[str, ...]:
    """Return the other shown rows with ``ent``'s trimmed, casefolded name, as labels (§4.0c)."""
    return tuple(
        f"{o.name} ({type_label(data, o)}, from {o.start_month})" for o in same_name if o.id != ent.id
    )


def _row(
    data: BudgetData,
    ent: Entity,
    section: str,
    month: str,
    rolled: Mapping[int, int],
    capped: Mapping[int, int],
    same_name: tuple[Entity, ...],
) -> MonthRow:
    """Return ``ent``'s Month tab row for ``month``.

    Args:
        data: the snapshot.
        ent: the entity, shown in ``month``.
        section: its section key.
        month: the month, ``YYYY-MM``.
        rolled: account balances carried forward to day 1 of ``month``.
        capped: debt id -> what its payment really comes to, when that differs.
        same_name: every shown entity with the same trimmed, casefolded name (``ent`` too).
    """
    set_amount = rolled.get(ent.id, ent.balance) if ent.kind == "checking" else amount_for(data, ent, month)
    amount = capped.get(ent.id, set_amount)  # can't pay more than the card or loan owes
    auto = card_charges_total(data, ent.id, month) if ent.kind == "card" else None
    day, pay, detail = _pay_day_detail(data, ent, rolled, capped, amount, set_amount, auto)
    overlap_with = _overlaps(data, ent, same_name)
    return MonthRow(
        entity=ent,
        section=section,
        amount_cents=amount,
        auto_cents=auto,
        status=status_text(data, ent, month, amount),
        detail=detail,
        pay_label=pay,
        day=day,
        notes_glyph=_notes_glyph(data, ent, month),
        overlap=bool(overlap_with),
        overlap_with=overlap_with,
        type_name=_type_name(data, ent),
    )


def _sort_key(row: MonthRow, month: str) -> tuple[int | str, ...]:
    """Return a row's place in its section: checking by name; others by day (clamped to the month), then name."""
    if row.section == "checking":
        return (row.entity.name.casefold(), row.entity.id)
    year, mon = int(month[:4]), int(month[5:7])
    day = clamp_day(year, mon, row.day) if row.day is not None else 99
    return (day, row.entity.name.casefold(), row.entity.id)


def _totals(rows: Mapping[str, tuple[MonthRow, ...]]) -> MonthTotals:
    """Return the totals line for the month's rows (§5.1).

    Args:
        rows: section key -> its rows.

    Returns:
        The totals; a $0 bill ("—") counts in no figure.
    """
    sections = {key: sum(r.amount_cents or 0 for r in rows[key]) for key in SECTIONS}
    bills = [r for key in BILL_SECTIONS for r in rows[key] if r.status != STATUS_ZERO]
    expenses = sum(r.amount_cents or 0 for r in bills)
    paid = sum(r.amount_cents or 0 for r in bills if r.status == STATUS_PAID)
    due = sum(r.amount_cents or 0 for r in bills if r.status == STATUS_DUE)
    income = sections["income"]
    return MonthTotals(
        income=income,
        expenses=expenses,
        paid=paid,
        due=due,
        left_over=income - expenses,
        checking=sections["checking"],
        end_checking=sections["checking"] + income - expenses,  # if everything is paid as shown
        sections=MappingProxyType(sections),
    )


def build_month(data: BudgetData, month: str) -> MonthView:
    """Return the Month tab for ``month``: its rows by section and its totals (§5.1).

    Args:
        data: the snapshot to show.
        month: the selected month, ``YYYY-MM``.

    Returns:
        A frozen MonthView. ``data`` is not changed.
    """
    rolled = rolled_balances(data, month)  # account balances carried forward to this month
    capped = payments_made(data, month)  # loan/card payments bigger than what's owed
    shown = tuple(attach_kinds(data, e) for e in data.entities if e.is_shown(month))
    by_name: dict[str, tuple[Entity, ...]] = {}
    for e in shown:
        folded = e.name.strip().casefold()
        by_name[folded] = by_name.get(folded, ()) + (e,)
    built: dict[str, list[MonthRow]] = {key: [] for key in SECTIONS}
    for ent in shown:
        section = section_key(ent)
        if section is not None:
            same = by_name[ent.name.strip().casefold()]
            built[section].append(_row(data, ent, section, month, rolled, capped, same))
    rows = {key: tuple(sorted(built[key], key=lambda r: _sort_key(r, month))) for key in SECTIONS}
    return MonthView(rows=MappingProxyType(rows), totals=_totals(rows))


# -- Group by Account (§5.1) -------------------------------------------------

NO_ACCOUNT_KEY = "none"
NO_ACCOUNT_TITLE = "No account"
_ACCOUNT_RANK = {"checking": 0, "card": 1, "loan": 2}


@dataclass(frozen=True, slots=True)
class AccountGroup:
    """One account's rows in the Group by Account view (§5.1, glossary: Account group).

    key: "account:<id>", or "none" for rows with no known account.
    title: the account's name ("No account" for the "none" group).
    account_kind: the account's kind, or None.
    rows: the group's rows; a checking account's own row comes first.
    money_in / money_out: cents deposited to / paid from the account this month
        (income in; bills and card charges out; $0 rows add nothing).
    start_balance / end_balance: for a checking account whose own row is in ``rows``,
        its balance on day 1 and start + in − out (if everything is paid as shown);
        None otherwise (other accounts, or a Type filter that hides the account's row).
    """

    key: str
    title: str
    account_kind: str | None
    rows: tuple[MonthRow, ...]
    money_in: int
    money_out: int
    start_balance: int | None
    end_balance: int | None

    @property
    def net(self) -> int:
        """Money in − money out, in cents (the group row's Amount)."""
        return self.money_in - self.money_out


def account_of(row: MonthRow) -> int | None:
    """Return the id of the account ``row`` belongs to in the Group by Account view.

    Args:
        row: a Month tab row.

    Returns:
        A checking account's own id; an income's Deposit to; any other row's Pay from
        (None when unset).
    """
    ent = row.entity
    if ent.kind == "checking":
        return ent.id
    if ent.kind == "income":
        return ent.deposit_to
    return ent.pay_from


def signed_amount(row: MonthRow) -> int | None:
    """Return the row's amount as money in (+) or out (−) of its account.

    Args:
        row: a Month tab row.

    Returns:
        Income: +amount. A checking account's own row: its balance, unsigned (None
        when unset). Everything else: −amount. None when the row has no amount.
    """
    if row.amount_cents is None:
        return None
    if row.entity.kind in ("income", "checking"):
        return row.amount_cents
    return -row.amount_cents


def _group_rank(data: BudgetData, account_id: int | None) -> tuple[int, str, int]:
    """Return where an account's group goes: checking, cards, loans, others, then No account."""
    found = entity_by_id(data, account_id) if account_id is not None else None
    if found is None or account_id is None:
        return (9, "", 0)
    return (_ACCOUNT_RANK.get(found.kind, 3), found.name.casefold(), account_id)


def _account_group(data: BudgetData, account_id: int | None, rows: tuple[MonthRow, ...]) -> AccountGroup:
    """Return the AccountGroup of ``account_id`` holding ``rows``."""
    found = entity_by_id(data, account_id) if account_id is not None else None
    own = [r for r in rows if r.entity.kind == "checking"]
    others = [r for r in rows if r.entity.kind != "checking"]
    money_in = sum(r.amount_cents or 0 for r in others if r.entity.kind == "income")
    money_out = sum(r.amount_cents or 0 for r in others if r.entity.kind != "income" and r.status != STATUS_ZERO)
    start = own[0].amount_cents if own else None
    if found is None:
        return AccountGroup(NO_ACCOUNT_KEY, NO_ACCOUNT_TITLE, None, tuple(own + others),
                            money_in, money_out, None, None)
    checking = found.kind == "checking"
    return AccountGroup(
        key=f"account:{found.id}",
        title=found.name,
        account_kind=found.kind,
        rows=tuple(own + others),
        money_in=money_in,
        money_out=money_out,
        start_balance=(start or 0) if checking and own else None,
        end_balance=(start or 0) + money_in - money_out if checking and own else None,
    )


def account_groups(data: BudgetData, rows: tuple[MonthRow, ...]) -> tuple[AccountGroup, ...]:
    """Return ``rows`` grouped by the account they move money in or out of (§5.1).

    Args:
        data: the snapshot the accounts are looked up in.
        rows: the rows to group (every row of a MonthView, or the ones a Type filter keeps).

    Returns:
        One group per account that has a row, in order: checking accounts, cards,
        loans, other accounts (each by name, then id), then "No account" for rows
        whose account is unset or not in ``data``. Each entity is in exactly one group,
        and rows keep the order they came in (a checking account's own row first).
    """
    by_account: dict[int | None, tuple[MonthRow, ...]] = {}
    for row in rows:
        account = account_of(row)
        if account is not None and entity_by_id(data, account) is None:
            account = None
        by_account[account] = by_account.get(account, ()) + (row,)
    order = sorted(by_account, key=lambda a: _group_rank(data, a))
    return tuple(_account_group(data, a, by_account[a]) for a in order)


def all_rows(view: MonthView) -> tuple[MonthRow, ...]:
    """Return every row of ``view``, section by section in display order."""
    return tuple(r for key in SECTIONS for r in view.rows[key])


def type_names(rows: tuple[MonthRow, ...]) -> tuple[str, ...]:
    """Return the Type names that ``rows`` use, sorted case-insensitively (the Type filter's choices)."""
    return tuple(sorted({r.type_name for r in rows if r.type_name}, key=str.casefold))


def with_type(rows: tuple[MonthRow, ...], type_name: str | None) -> tuple[MonthRow, ...]:
    """Return the rows of type ``type_name``; every row when it is None or ""."""
    if not type_name:
        return rows
    return tuple(r for r in rows if r.type_name == type_name)

