"""Book account picker choices for the Edit dialog (§5.2). No Tk."""

from __future__ import annotations

from budgetbuddy.gnucash import default_currency
from budgetbuddy.model import Store

NONE_LABEL = "None"

_TYPES = {
    "checking": {"BANK"},
    "loan": {"CREDIT", "LIABILITY"},
    "card": {"CREDIT", "LIABILITY"},
    "expense": {"EXPENSE"},
    "income": {"INCOME"},
}


def book_currency(book) -> str | None:
    """The book's currency (§6.1), the same one ``Book.is_foreign`` uses.

    book: the open book (or a stand-in with ``accounts()``).
    Returns the root account's commodity, or the shared fallback when the root has none.
    """
    if getattr(book, "currency", None):
        return book.currency
    root = book.account(book.root_guid) if getattr(book, "root_guid", None) else None
    return default_currency(book.accounts(), root)


def ineligible_reason(book, guid: str, kind: str, currency: str | None = None) -> str | None:
    acc = book.account(guid)
    if acc is None:
        return "not in book"
    if acc.account_type not in _TYPES[kind]:
        return "not eligible"
    if acc.hidden or acc.placeholder:
        return "not eligible"
    cur = currency if currency is not None else book_currency(book)
    if cur and acc.commodity_guid and acc.commodity_guid != cur:
        return "not eligible"
    return None


def picker_choices(
    store: Store, book, kind: str, current: str | None, entity_id: int | None
) -> list[tuple[str | None, str]]:
    """``[(guid or None, label), ...]``: "None", the current link, then eligible accounts."""
    out: list[tuple[str | None, str]] = [(None, NONE_LABEL)]
    if book is None:
        if current:
            out.append((current, current))
        return out
    currency = book_currency(book)
    taken: set[str] = set()
    if kind in ("checking", "loan", "card"):
        for ent in store.entities():
            if ent.id != entity_id and ent.kind in ("checking", "loan", "card") and ent.gnucash_account:
                taken.add(ent.gnucash_account)
    if current:
        reason = ineligible_reason(book, current, kind, currency)
        acc = book.account(current)
        if acc is None:
            out.append((current, f"{current} (not in book)"))
        elif reason:
            out.append((current, f"{acc.path} ({reason})"))
        else:
            out.append((current, acc.path))
    rows = []
    for acc in book.accounts():
        if acc.guid in taken or acc.guid == current:
            continue
        if ineligible_reason(book, acc.guid, kind, currency) is None:
            rows.append((acc.guid, acc.path))
    rows.sort(key=lambda r: r[1].casefold())
    out.extend(rows)
    return out
