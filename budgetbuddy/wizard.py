"""Create checking / card / loan entities from a GnuCash book (wizard step 1)."""

from __future__ import annotations

from budgetbuddy.errors import ValidationError
from budgetbuddy.gnucash import Book, BookAccount
from budgetbuddy.model import ACCOUNT_KINDS, Entity, Store

GNUCASH_KIND = {"BANK": "checking", "CREDIT": "card", "LIABILITY": "loan"}


def lowest_type_id(store: Store, kind: str, frequency: str | None = None) -> int:
    types = [t for t in store.types() if t.kind == kind and t.frequency == frequency]
    if not types:
        raise ValidationError(f"No type of kind {kind}.")
    return min(types, key=lambda t: t.id).id


def linked_account_guids(store: Store) -> set[str]:
    return {
        e.gnucash_account
        for e in store.entities()
        if e.kind in ACCOUNT_KINDS and e.gnucash_account
    }


def account_summary(book: Book, guid: str, month: str) -> dict:
    """Step-1 row facts: day-1 balance (§6.0), whether the account was ever used,
    and how many transactions fall on day 1 of ``month`` (left out of that balance)."""
    y, m = month.split("-")
    day1 = f"{y}-{m}-01"
    used = book.conn.execute(
        "SELECT 1 FROM splits WHERE account_guid = ? AND quantity_num != 0 LIMIT 1", (guid,)
    ).fetchone() is not None
    on_day1 = book.conn.execute(
        """SELECT COUNT(DISTINCT t.guid) FROM splits s JOIN transactions t ON t.guid = s.tx_guid
           WHERE s.account_guid = ? AND s.quantity_num != 0 AND local_date(t.post_date) = ?""",
        (guid, day1),
    ).fetchone()[0]
    return {"balance": book.balance_on(guid, month), "used": used, "day1_count": int(on_day1)}


def debt_defaults(book: Book, guid: str, month: str) -> dict:
    """Pre-fill for a card / loan row in step 1 (§6.2), from the book.

    Uses the most recent debt payment (§6.1) into ``guid`` in the 12 months
    before ``month``: its day → due day, its BANK book split's account →
    pay-from, and (loans) its BANK amount → payment. Empty dict if none.
    """
    y, m = map(int, month.split("-"))
    lo_y, lo_m = (y - 1, m) if m > 0 else (y, m)
    low = f"{lo_y:04d}{lo_m:02d}01"
    high = f"{y:04d}{m:02d}01"
    acct = book.account(guid)
    if acct is None:
        return {}
    rows = book.conn.execute(
        """SELECT t.guid AS tx, local_date(t.post_date) AS post_date, s.quantity_num, s.quantity_denom, s.account_guid, s.guid AS split
           FROM transactions t JOIN splits s ON s.tx_guid = t.guid
           WHERE t.guid IN (SELECT tx_guid FROM splits WHERE account_guid = ? AND quantity_num > 0)
             AND replace(local_date(t.post_date), '-', '') >= ?
             AND replace(local_date(t.post_date), '-', '') < ?
           ORDER BY t.post_date DESC, t.guid""",
        (guid, low, high),
    ).fetchall()
    by_tx: dict[str, list] = {}
    for r in rows:
        by_tx.setdefault(r["tx"], []).append(r)
    for splits in by_tx.values():  # dict keeps post_date DESC order
        banks = [
            r for r in splits
            if r["quantity_num"] and (a := book.account(r["account_guid"])) is not None
            and a.account_type == "BANK" and not book.is_template(a.guid)
        ]
        if not banks:
            continue
        big = min(banks, key=lambda r: (-abs(book.quantity_cents(r["quantity_num"], r["quantity_denom"])), r["split"]))
        return {
            "due_day": int(str(splits[0]["post_date"])[8:10]),
            "pay_from_guid": big["account_guid"],
            "payment": abs(book.quantity_cents(big["quantity_num"], big["quantity_denom"])),
        }
    return {}


def import_book_accounts(
    store: Store, book: Book, month: str, guids: list[str], details: dict[str, dict] | None = None
) -> list[Entity]:
    """Create entities for the ticked book accounts (§6.2 step 1).

    ``details`` maps a card / loan GUID to ``apr``, ``due_day``, ``pay_from``
    (entity id) or ``pay_from_guid`` (a BANK book account, possibly ticked in
    this step) and, for loans, ``amount``. Anything missing is taken from
    :func:`debt_defaults`, then from the first checking account.
    """
    details = details or {}
    if not guids:
        return []
    by_guid = {a.guid: a for a in book.step1_accounts()}
    already = linked_account_guids(store)
    chosen: list[BookAccount] = []
    for guid in guids:
        acc = by_guid.get(guid)
        if acc is None:
            raise ValidationError("That book account cannot be imported.")
        if guid in already:
            continue
        chosen.append(acc)
    banks = [a for a in chosen if a.account_type == "BANK"]
    debts = [a for a in chosen if a.account_type in {"CREDIT", "LIABILITY"}]
    for acc in debts:  # refuse before writing anything
        if GNUCASH_KIND[acc.account_type] != "loan":
            continue
        given = details.get(acc.guid, {}).get("amount")
        if given in (None, "") and debt_defaults(book, acc.guid, month).get("payment") is None:
            raise ValidationError(f"{acc.name}: Payment is required.")
    created: list[Entity] = []
    pay_from = _account_id(store, month, None, ("checking",))
    for acc in banks:
        ent = store.add_entity(
            {
                "type_id": lowest_type_id(store, "checking"),
                "name": acc.name,
                "start_month": month,
                "gnucash_account": acc.guid,
                "balance": book.balance_on(acc.guid, month),
                "balance_as_of": month,
            }
        )
        created.append(ent)
        if pay_from is None:
            pay_from = ent.id
    if debts and pay_from is None:
        raise ValidationError("Tick a checking (BANK) account first; cards and loans need Pay from.")
    for acc in debts:
        kind = GNUCASH_KIND[acc.account_type]
        det = {**debt_defaults(book, acc.guid, month), **{k: v for k, v in details.get(acc.guid, {}).items() if v not in (None, "")}}
        pay = det.get("pay_from")
        if pay is None and det.get("pay_from_guid"):
            pay = _linked_account(store, month, det["pay_from_guid"], ("checking",))
        fields: dict = {
            "type_id": lowest_type_id(store, kind),
            "name": acc.name,
            "start_month": month,
            "gnucash_account": acc.guid,
            "balance": book.balance_on(acc.guid, month),
            "balance_as_of": month,
            "apr": det.get("apr", "0"),
            "due_day": det.get("due_day", 1),
            "pay_from": pay if pay is not None else pay_from,
        }
        if kind == "card":
            fields["amount"] = None
        else:
            fields["amount"] = det.get("amount", det.get("payment"))
            if fields["amount"] is None:  # no detected payment and none entered
                raise ValidationError(f"{acc.name}: Payment is required.")
        created.append(store.add_entity(fields))
    return created


def _account_id(store: Store, month: str, guid: str | None, kinds: tuple[str, ...]) -> int | None:
    if guid:
        for ent in store.entities():
            if ent.kind in kinds and ent.gnucash_account == guid and ent.is_in_range(month):
                return ent.id
    for ent in store.entities():
        if ent.kind in kinds and ent.is_in_range(month):
            return ent.id
    return None


def candidate_fields(store: Store, month: str, cand, *, strict: bool = False) -> dict:
    """Entity fields for a recurring candidate (§6.2 step 2, §6.4 Add as entity).

    ``pay_from`` / ``deposit_to`` is the entity linked to the source book
    account; when there is none, it's left blank for the user to pick
    (``strict`` raises instead, for the non-interactive import).
    """
    if cand.kind == "expense":
        pay = _linked_account(store, month, cand.source_guid, ("checking", "card"))
        if pay is None and strict:
            pay = _account_id(store, month, cand.source_guid, ("checking", "card"))
            if pay is None:
                raise ValidationError("Import a checking or card account first.")
        fields = {
            "type_id": lowest_type_id(store, "expense", cand.frequency),
            "name": cand.name or "Expense",
            "start_month": month,
            "gnucash_account": cand.counter_guid,
            "amount": cand.amount,
            "due_day": cand.day,
            "pay_from": pay,
        }
        if cand.frequency == "yearly":
            fields["due_month"] = cand.month_num
    else:
        dep = _linked_account(store, month, cand.source_guid, ("checking",))
        if dep is None and strict:
            dep = _account_id(store, month, cand.source_guid, ("checking",))
            if dep is None:
                raise ValidationError("Import a checking account first.")
        fields = {
            "type_id": lowest_type_id(store, "income", cand.frequency),
            "name": cand.name or "Income",
            "start_month": month,
            "gnucash_account": cand.counter_guid,
            "amount": cand.amount,
            "deposit_day": cand.day,
            "deposit_to": dep,
        }
        if cand.frequency == "yearly":
            fields["deposit_month"] = cand.month_num
    if cand.by_description:
        fields["rule_text"] = cand.name
    return fields


def _linked_account(store: Store, month: str, guid: str | None, kinds: tuple[str, ...]) -> int | None:
    if not guid:
        return None
    for ent in store.entities():
        if ent.kind in kinds and ent.gnucash_account == guid and ent.is_in_range(month):
            return ent.id
    return None


def import_recurring(store: Store, book: Book, month: str, candidates: list) -> list[Entity]:
    return [store.add_entity(candidate_fields(store, month, c, strict=True)) for c in candidates]
