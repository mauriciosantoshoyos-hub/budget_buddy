"""Book account picker choices for the Edit dialog (§5.2). No Tk.

Pure: :func:`ineligible_reason` and :func:`choices` work from a frozen
:class:`~budgetbuddy.gnucash.BookChart`; :func:`picker_choices` is the thin
shell the dialog calls with the open store and book.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol

from budgetbuddy.gnucash import (
    DEBT_TYPES,
    BookAccount,
    BookChart,
    default_currency,
    real_accounts,
)
from budgetbuddy.model import ACCOUNT_KINDS, Entity, Store

NONE_LABEL = "None"

_TYPES = {
    "checking": {"BANK"},
    "loan": set(DEBT_TYPES),
    "card": set(DEBT_TYPES),
    "expense": {"EXPENSE"},
    "income": {"INCOME"},
}


class _HasAccounts(Protocol):
    """An open book or a stand-in: what :func:`book_currency` reads."""

    def accounts(self) -> list[BookAccount]: ...

    def account(self, guid: str) -> BookAccount | None: ...


class _HasChart(Protocol):
    chart: BookChart


def book_currency(book: _HasAccounts) -> str | None:
    """The book's currency (§6.1), the same one ``Book.is_foreign`` uses.

    Args:
        book: the open book (or a stand-in with ``accounts()`` / ``account()``).

    Returns:
        The root account's commodity, or the shared fallback when the root has none.
    """
    currency = getattr(book, "currency", None)
    if currency:
        return str(currency)
    root_guid = getattr(book, "root_guid", None)
    root = book.account(root_guid) if root_guid else None
    return default_currency(book.accounts(), root)


def ineligible_reason(chart: BookChart, guid: str, kind: str) -> str | None:
    """Why book account ``guid`` can't be linked to an entity of ``kind`` (§5.2), or None.

    Args:
        chart: the book's accounts and currency.
        guid: the linked or offered book account.
        kind: the entity's kind.

    Returns:
        "not in book", "not eligible" (wrong type, hidden, placeholder or
        foreign currency), or None when the link is fine.
    """
    acc = chart.accounts.get(guid)
    if acc is None:
        return "not in book"
    if acc.account_type not in _TYPES[kind]:
        return "not eligible"
    if acc.hidden or acc.placeholder:
        return "not eligible"
    cur = chart.currency
    if cur and acc.commodity_guid and acc.commodity_guid != cur:
        return "not eligible"
    return None


def choices(
    chart: BookChart | None,
    entities: Iterable[Entity],
    kind: str,
    current: str | None,
    entity_id: int | None,
) -> tuple[tuple[str | None, str], ...]:
    """The picker's rows: "None", the current link, then the eligible accounts by path.

    Args:
        chart: the book's accounts, or None when no book could be opened.
        entities: every entity, to leave out book accounts another account entity uses.
        kind: the edited entity's kind.
        current: the book account linked now, if any.
        entity_id: the edited entity (its own link isn't "taken"), None for a new one.

    Returns:
        ``(guid or None, label)`` rows; an ineligible or missing current link
        is shown with the reason.
    """
    out: list[tuple[str | None, str]] = [(None, NONE_LABEL)]
    if chart is None:
        if current:
            out.append((current, current))
        return tuple(out)
    taken: set[str] = set()
    if kind in ACCOUNT_KINDS:
        taken = {
            e.gnucash_account
            for e in entities
            if e.id != entity_id and e.kind in ACCOUNT_KINDS and e.gnucash_account
        }
    if current:
        reason = ineligible_reason(chart, current, kind)
        acc = chart.accounts.get(current)
        if acc is None:
            out.append((current, f"{current} (not in book)"))
        elif reason:
            out.append((current, f"{acc.path} ({reason})"))
        else:
            out.append((current, acc.path))
    rows = [
        (acc.guid, acc.path)
        for acc in real_accounts(chart)
        if acc.guid not in taken and acc.guid != current and ineligible_reason(chart, acc.guid, kind) is None
    ]
    rows.sort(key=lambda r: r[1].casefold())
    return (*out, *rows)


def picker_choices(
    store: Store, book: _HasChart | None, kind: str, current: str | None, entity_id: int | None
) -> list[tuple[str | None, str]]:
    """Shell: :func:`choices` for the open ``store`` and ``book`` (None = no book)."""
    chart = book.chart if book is not None else None
    return list(choices(chart, store.entities(), kind, current, entity_id))
