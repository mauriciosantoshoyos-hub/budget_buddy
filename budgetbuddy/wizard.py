"""Create entities from a GnuCash book: accounts (wizard step 1), then recurring items (step 2).

Pure: the facts, defaults and plans are computed from a
:class:`~budgetbuddy.snapshot.BudgetData` and a :class:`~budgetbuddy.gnucash.BookData`
and returned as new values. The shell functions :func:`import_book_accounts` and
:func:`import_recurring` load both, compute the plan and write it through
``Store.add_entity``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from budgetbuddy.detect import Candidate, detect_debt_payment, rule_text, shift_month
from budgetbuddy.errors import ValidationError
from budgetbuddy.gnucash import (
    DEBT_TYPES,
    Book,
    BookAccount,
    BookData,
    balance_on,
    is_template,
    load_book_data,
    split_cents,
    step1_accounts,
)
from budgetbuddy.model import ACCOUNT_KINDS, Entity, EntityType, Store
from budgetbuddy.snapshot import BudgetData, load

GNUCASH_KIND = {"BANK": "checking", "CREDIT": "card", "LIABILITY": "loan"}
WIZARD_MONTHS = 25  # step 2's yearly detection reaches back furthest: 25 months


@dataclass(frozen=True, slots=True)
class NewAccount:
    """Pay from that points at a checking entity this same import creates, by its BANK GUID."""

    guid: str


Fields = Mapping[str, Any]
"""Entity fields for ``Store.add_entity``."""


@dataclass(frozen=True, slots=True)
class BookImportPlan:
    """What step 1 writes, in order: the checking entities, then the cards and loans.

    banks: fields of each new checking entity.
    debts: fields of each new card / loan; ``pay_from`` is an entity id or a
        :class:`NewAccount` for a checking entity in ``banks``.
    """

    banks: tuple[Fields, ...] = ()
    debts: tuple[Fields, ...] = ()


def wizard_window(month: str) -> tuple[str, str]:
    """The months of book data the wizard reads for ``month``: ``(first, last)``, ``YYYY-MM``.

    Args:
        month: the selected month (the new entities' start month).

    Returns:
        The 25 months ending with ``month``: step 2's detection, step 1's loan
        detection and last card payment, and the day-1 balances all fit in it.
    """
    return shift_month(month, 1 - WIZARD_MONTHS), month


def load_wizard_book(book: Book, month: str) -> BookData:
    """Shell: the book snapshot the wizard's calculations need for ``month``."""
    return load_book_data(book, *wizard_window(month))


def lowest_type_id(types: Iterable[EntityType], kind: str, frequency: str | None = None) -> int:
    """The id of the oldest type of ``kind`` and ``frequency`` (new entities get it).

    Args:
        types: every entity type.
        kind: the wanted kind.
        frequency: the wanted frequency (None for account kinds).

    Returns:
        The lowest matching id; ``ValidationError`` when there is none.
    """
    ids = [t.id for t in types if t.kind == kind and t.frequency == frequency]
    if not ids:
        raise ValidationError(f"No type of kind {kind}.")
    return min(ids)


def linked_account_guids(entities: Iterable[Entity]) -> frozenset[str]:
    """Book accounts already linked to a checking / card / loan entity (step 1 can't import them again)."""
    return frozenset(e.gnucash_account for e in entities if e.kind in ACCOUNT_KINDS and e.gnucash_account)


def _balance(book: BookData, guid: str, month: str) -> int:
    cents = balance_on(book, guid, month)
    if cents is None:  # the shell loads wizard_window(month), which always covers it
        raise ValueError(f"book data does not cover {month}")
    return cents


def account_summary(book: BookData, guid: str, month: str) -> Mapping[str, Any]:
    """Step-1 row facts for book account ``guid``.

    Args:
        book: the book snapshot (covering ``month``).
        guid: the BANK / CREDIT / LIABILITY account.
        month: the selected month.

    Returns:
        ``balance``: the day-1 balance (§6.0); ``used``: whether the account
        has any non-zero split; ``day1_count``: how many transactions fall on
        day 1 of ``month`` (they are left out of that balance).
    """
    day1 = f"{month}-01"
    on_day1 = sum(
        1
        for tx in book.transactions
        if tx.post_date == day1 and any(s.account_guid == guid and s.quantity_num != 0 for s in tx.splits)
    )
    return MappingProxyType(
        {"balance": _balance(book, guid, month), "used": guid in book.active, "day1_count": on_day1}
    )


def debt_defaults(
    book: BookData, guid: str, month: str, *, kind: str | None = None, pct: str = "10", abs_cents: int = 500
) -> Mapping[str, Any]:
    """Pre-fill for a card / loan row in step 1 (§6.2), from the book.

    Args:
        book: the book snapshot (covering :func:`wizard_window` of ``month``).
        guid: the row's CREDIT / LIABILITY book account.
        month: the selected month.
        kind: the row's current kind; defaults to the one for the account's GnuCash type.
        pct, abs_cents: the Settings tolerance, for loan payment detection.

    Returns:
        ``due_day``, ``pay_from_guid`` (a BANK book account) and ``payment``, or
        an empty mapping if nothing is found. A loan uses step-1 loan detection
        (the recurring debt payment in the 12 months ending with ``month``); a
        card, which starts on Auto, just takes its last debt payment before
        ``month`` for due day and pay-from.
    """
    acct = book.chart.accounts.get(guid)
    if acct is None:
        return MappingProxyType({})
    if (kind or GNUCASH_KIND.get(acct.account_type)) == "loan":
        recent = detect_debt_payment(book, guid, month, pct, abs_cents)
        if recent is None:
            return MappingProxyType({})
        return MappingProxyType({"due_day": recent.day, "pay_from_guid": recent.counter_guid, "payment": recent.amount})
    return _last_payment(book, guid, month)


def _desc_key(value: str | None) -> tuple[int, str]:
    # Sort key for descending text order as the book's ORDER BY ... DESC had it: NULL last.
    return (0, "") if value is None else (1, value)


def _last_payment(book: BookData, guid: str, month: str) -> Mapping[str, Any]:
    """Due day, pay-from and amount of the latest debt payment into ``guid`` in the 12 months before ``month``."""
    low, high = shift_month(month, -12).replace("-", "") + "01", month.replace("-", "") + "01"
    chart = book.chart
    payments = [
        tx
        for tx in book.transactions
        if any(s.account_guid == guid and s.quantity_num > 0 for s in tx.splits)
        and tx.post_date is not None
        and low <= tx.post_date.replace("-", "") < high
    ]
    # Newest first, as stored: the posting stamp, then entry time, then GUID (all descending).
    payments.sort(key=lambda tx: (_desc_key(tx.stamp), _desc_key(tx.enter_date), tx.guid), reverse=True)
    for tx in payments:
        banks = [
            s
            for s in tx.splits
            if s.quantity_num
            and (a := chart.accounts.get(s.account_guid)) is not None
            and a.account_type == "BANK"
            and not is_template(chart, a.guid)
        ]
        if not banks:
            continue
        big = min(banks, key=lambda s: (-abs(split_cents(s)), s.guid))
        return MappingProxyType(
            {
                "due_day": int(str(tx.post_date)[8:10]),
                "pay_from_guid": big.account_guid,
                "payment": abs(split_cents(big)),
            }
        )
    return MappingProxyType({})


def _tolerance(data: BudgetData) -> dict[str, Any]:
    return {"pct": str(data.settings["tolerance_pct"]), "abs_cents": int(data.settings["tolerance_abs"])}


def _first_in_range(entities: Iterable[Entity], month: str, kinds: tuple[str, ...]) -> int | None:
    return next((e.id for e in entities if e.kind in kinds and e.is_in_range(month)), None)


def plan_book_import(
    data: BudgetData,
    book: BookData,
    month: str,
    guids: Sequence[str],
    details: Mapping[str, Mapping[str, Any]] | None = None,
) -> BookImportPlan:
    """The entities to create for the ticked book accounts (§6.2 step 1).

    Args:
        data: app data (existing entities, types, Settings tolerance).
        book: the book snapshot (covering :func:`wizard_window` of ``month``).
        month: the selected month: the new entities' start month and balance as-of.
        guids: the ticked book accounts; ones already linked are skipped.
        details: card / loan GUID -> ``apr``, ``due_day``, ``pay_from`` (entity
            id) or ``pay_from_guid`` (a BANK book account, possibly ticked in
            this step) and, for loans, ``amount``. Anything missing is taken
            from :func:`debt_defaults`, then from the first checking account.

    Returns:
        The plan. ``ValidationError`` for an account that can't be imported, a
        loan with no payment, or cards / loans with no checking account to pay from.
    """
    details = details or {}
    tolerance = _tolerance(data)
    if not guids:
        return BookImportPlan()
    by_guid = {a.guid: a for a in step1_accounts(book.chart)}
    already = linked_account_guids(data.entities)
    chosen: list[BookAccount] = []
    for guid in guids:
        acc = by_guid.get(guid)
        if acc is None:
            raise ValidationError("That book account cannot be imported.")
        if guid not in already:
            chosen.append(acc)
    banks = [a for a in chosen if a.account_type == "BANK"]
    debts = [a for a in chosen if a.account_type in DEBT_TYPES]
    for acc in debts:  # refuse before writing anything
        if GNUCASH_KIND[acc.account_type] != "loan":
            continue
        given = details.get(acc.guid, {}).get("amount")
        if given in (None, "") and debt_defaults(book, acc.guid, month, **tolerance).get("payment") is None:
            raise ValidationError(f"{acc.name}: Payment is required.")
    bank_fields = tuple(
        MappingProxyType(
            {
                "type_id": lowest_type_id(data.types, "checking"),
                "name": acc.name,
                "start_month": month,
                "gnucash_account": acc.guid,
                "balance": _balance(book, acc.guid, month),
                "balance_as_of": month,
            }
        )
        for acc in banks
    )
    existing = _first_in_range(data.entities, month, ("checking",))
    pay_from: int | NewAccount | None = existing if existing is not None else (
        NewAccount(banks[0].guid) if banks else None
    )
    if debts and pay_from is None:
        raise ValidationError("Tick a checking (BANK) account first; cards and loans need Pay from.")
    new_banks = {a.guid for a in banks}
    debt_fields = tuple(
        _debt_fields(data, book, month, acc, details.get(acc.guid, {}), pay_from, new_banks, tolerance)
        for acc in debts
    )
    return BookImportPlan(banks=bank_fields, debts=debt_fields)


def _debt_fields(
    data: BudgetData,
    book: BookData,
    month: str,
    acc: BookAccount,
    given: Mapping[str, Any],
    fallback: int | NewAccount | None,
    new_banks: set[str],
    tolerance: Mapping[str, Any],
) -> Fields:
    """Fields for one card / loan of :func:`plan_book_import` (entered details win over the book's)."""
    kind = GNUCASH_KIND[acc.account_type]
    det = {
        **debt_defaults(book, acc.guid, month, **tolerance),
        **{k: v for k, v in given.items() if v not in (None, "")},
    }
    pay: int | NewAccount | None = det.get("pay_from")
    if pay is None and det.get("pay_from_guid"):
        bank_guid = det["pay_from_guid"]
        pay = _linked_account(data.entities, month, bank_guid, ("checking",))
        if pay is None and bank_guid in new_banks:
            pay = NewAccount(bank_guid)  # ticked in this step: created just before the debts
    fields: dict[str, Any] = {
        "type_id": lowest_type_id(data.types, kind),
        "name": acc.name,
        "start_month": month,
        "gnucash_account": acc.guid,
        "balance": _balance(book, acc.guid, month),
        "balance_as_of": month,
        "apr": det.get("apr", "0"),
        "due_day": det.get("due_day", 1),
        "pay_from": pay if pay is not None else fallback,
    }
    if kind == "card":
        fields["amount"] = None
    else:
        fields["amount"] = det.get("amount", det.get("payment"))
        if fields["amount"] is None:  # no detected payment and none entered
            raise ValidationError(f"{acc.name}: Payment is required.")
    return MappingProxyType(fields)


def import_book_accounts(
    store: Store,
    book: Book,
    month: str,
    guids: Sequence[str],
    details: Mapping[str, Mapping[str, Any]] | None = None,
) -> list[Entity]:
    """Shell: create entities for the ticked book accounts (§6.2 step 1).

    Args:
        store: app data, written to.
        book: the open book.
        month: the selected month.
        guids, details: as for :func:`plan_book_import`.

    Returns:
        The created entities, checking ones first.
    """
    plan = plan_book_import(load(store), load_wizard_book(book, month), month, guids, details)
    created: list[Entity] = []
    new_ids: dict[str, int] = {}
    for fields in plan.banks:
        ent = store.add_entity(dict(fields))
        new_ids[str(fields["gnucash_account"])] = ent.id
        created.append(ent)
    for fields in plan.debts:
        pay = fields["pay_from"]
        created.append(store.add_entity({**fields, "pay_from": new_ids[pay.guid] if isinstance(pay, NewAccount) else pay}))
    return created


def account_choices(data: BudgetData, month: str, kind: str) -> tuple[Entity, ...]:
    """Entities a step-2 row may use as Pay from / Deposit to (§6.2).

    Args:
        data: app data (step-1 rows are already created, starting in ``month``).
        month: the selected month; only entities in range then are offered.
        kind: the candidate's kind; an expense may also be paid by a card.

    Returns:
        The allowed entities, in store order.
    """
    kinds = ("checking", "card") if kind == "expense" else ("checking",)
    return tuple(e for e in data.entities if e.kind in kinds and e.is_in_range(month))


def candidate_fields(
    data: BudgetData, month: str, cand: Candidate, *, account: int | None = None, strict: bool = False
) -> dict[str, Any]:
    """Entity fields for a recurring candidate (§6.2 step 2, §6.4 Add as entity).

    Args:
        data: app data.
        month: the selected month (the new entity's start month).
        cand: the detected candidate.
        account: the Pay from / Deposit to entity id the user picked, if any.
        strict: refuse (``ValidationError``) a row with no account, for the import.

    Returns:
        New fields for ``Store.add_entity``. ``pay_from`` / ``deposit_to`` is
        ``account`` if given (it must be an allowed choice), else the entity
        linked to the source book account, else blank for the user to pick —
        never a guess, which could book an expense on the wrong account.
    """
    allowed = {e.id for e in account_choices(data, month, cand.kind)}
    label = "Pay from" if cand.kind == "expense" else "Deposit to"
    if account is not None and account not in allowed:
        raise ValidationError(f"{cand.name}: that {label} account can't be used in {month}.")
    chosen = account if account is not None else linked_choice(data, month, cand)
    if chosen is None and strict:
        raise ValidationError(f"{cand.name}: pick {label}.")
    fields: dict[str, Any]
    if cand.kind == "expense":
        fields = {
            "type_id": lowest_type_id(data.types, "expense", cand.frequency),
            "name": cand.name or "Expense",
            "start_month": month,
            "gnucash_account": cand.counter_guid,
            "amount": cand.amount,
            "due_day": cand.day,
            "pay_from": chosen,
        }
        if cand.frequency == "yearly":
            fields["due_month"] = cand.month_num
    else:
        fields = {
            "type_id": lowest_type_id(data.types, "income", cand.frequency),
            "name": cand.name or "Income",
            "start_month": month,
            "gnucash_account": cand.counter_guid,
            "amount": cand.amount,
            "deposit_day": cand.day,
            "deposit_to": chosen,
        }
        if cand.frequency == "yearly":
            fields["deposit_month"] = cand.month_num
    if cand.by_description:
        # The stable part only: the full description carries this month's reference number.
        text = rule_text(cand.name)
        if text:
            fields["rule_text"] = text
    return fields


def linked_choice(data: BudgetData, month: str, cand: Candidate) -> int | None:
    """The default Pay from / Deposit to for ``cand``: the allowed entity linked to its source book account, or None."""
    kinds = ("checking", "card") if cand.kind == "expense" else ("checking",)
    return _linked_account(data.entities, month, cand.source_guid, kinds)


def _linked_account(entities: Iterable[Entity], month: str, guid: str | None, kinds: tuple[str, ...]) -> int | None:
    if not guid:
        return None
    return next(
        (e.id for e in entities if e.kind in kinds and e.gnucash_account == guid and e.is_in_range(month)), None
    )


def plan_recurring(
    data: BudgetData, month: str, candidates: Sequence[Candidate], accounts: Sequence[int | None] | None = None
) -> tuple[dict[str, Any], ...]:
    """Fields for each ticked step-2 candidate (§6.2); every row is checked here, before any write.

    Args:
        data: app data.
        month: the selected month.
        candidates: the ticked candidates.
        accounts: the Pay from / Deposit to picked for each candidate (same order), None = the linked one.

    Returns:
        The fields, in candidate order; ``ValidationError`` for a row with no usable account.
    """
    picks = accounts if accounts is not None else [None] * len(candidates)
    return tuple(
        candidate_fields(data, month, c, account=a, strict=True) for c, a in zip(candidates, picks, strict=True)
    )


def import_recurring(
    store: Store,
    book: Book | None,
    month: str,
    candidates: Sequence[Candidate],
    accounts: Sequence[int | None] | None = None,
) -> list[Entity]:
    """Shell: create the ticked step-2 candidates (§6.2).

    Args:
        store: app data, written to.
        book: the open book (unused; kept for the step-1 / step-2 call shape).
        month: the selected month.
        candidates, accounts: as for :func:`plan_recurring`.

    Returns:
        The created entities.
    """
    return [store.add_entity(fields) for fields in plan_recurring(load(store), month, candidates, accounts)]
