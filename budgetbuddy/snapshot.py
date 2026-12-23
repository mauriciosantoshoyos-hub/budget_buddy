"""Read-only snapshot of the database for the pure calculation core.

The shell calls :func:`load` once; every calculation (projections, the Month
tab's figures, audit, detection, plans) then works from the returned
:class:`BudgetData` and never touches the database itself. That keeps the
calculations pure: same snapshot in, same answer out (spec §1.1).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from budgetbuddy.model import Entity, EntityType, Store

AmountHistory = tuple[tuple[str, int | None], ...]
"""One entity's ``amount_history`` rows as (effective month, cents or None), oldest first."""


@dataclass(frozen=True, slots=True)
class Rule:
    """An entity's match rule (§6.1); blank parts are None."""

    description_contains: str | None
    tolerance_pct: str | None
    tolerance_abs: int | None


@dataclass(frozen=True, slots=True)
class MonthEntry:
    """An entity's status and this-month note for one month (``month_entries``)."""

    paid: int | None
    note: str | None


@dataclass(frozen=True, slots=True)
class Ignore:
    """One ``ignored`` row (§6.4); which fields are set follows the finding type's scope."""

    finding_type: str
    entity_id: int | None
    description: str | None
    book_account: str | None
    month: str | None


@dataclass(frozen=True, slots=True)
class BudgetData:
    """Everything the calculations read, frozen.

    entities: every entity, oldest id first, with ``pay_from_kind`` and
        ``deposit_to_kind`` already in ``extra``.
    types: every entity type, by id.
    amounts: entity id -> its amount history, oldest month first.
    month_entries: (entity id, month) -> status and this-month note.
    rules: entity id -> its match rule.
    ignored: every ignored finding.
    settings: the Settings row (book path, match window, tolerance, stale months).
    """

    entities: tuple[Entity, ...]
    types: tuple[EntityType, ...] = ()
    amounts: Mapping[int, AmountHistory] = dataclasses.field(default_factory=lambda: MappingProxyType({}))
    month_entries: Mapping[tuple[int, str], MonthEntry] = dataclasses.field(
        default_factory=lambda: MappingProxyType({})
    )
    rules: Mapping[int, Rule] = dataclasses.field(default_factory=lambda: MappingProxyType({}))
    ignored: tuple[Ignore, ...] = ()
    settings: Mapping[str, Any] = dataclasses.field(default_factory=lambda: MappingProxyType({}))


def with_kinds(entities: tuple[Entity, ...]) -> tuple[Entity, ...]:
    """Return copies of ``entities`` with the kinds of their accounts in ``extra``.

    Args:
        entities: all entities; ``pay_from`` / ``deposit_to`` are looked up among them.

    Returns:
        New entities whose ``extra`` also holds ``pay_from_kind`` and
        ``deposit_to_kind`` (None when unset or unknown). Inputs are not changed.
    """
    kinds = {e.id: e.kind for e in entities}

    def attach(e: Entity) -> Entity:
        extra = dict(e.extra)
        if e.pay_from is not None:
            extra["pay_from_kind"] = kinds.get(e.pay_from)
        if e.deposit_to is not None:
            extra["deposit_to_kind"] = kinds.get(e.deposit_to)
        return dataclasses.replace(e, extra=extra)

    return tuple(attach(e) for e in entities)


def amount_in_effect(history: AmountHistory, month: str) -> int | None:
    """Return the amount in effect in ``month`` (glossary: Amount in effect).

    Args:
        history: one entity's amount history, oldest month first.
        month: the month asked about, ``YYYY-MM``.

    Returns:
        The amount of the latest row with ``effective_month <= month``; None when
        there is no such row or that row is a card on Auto.
    """
    found: int | None = None
    for effective, amount in history:
        if effective > month:
            break
        found = amount
    return found


def entity_by_id(data: BudgetData, entity_id: int | None) -> Entity | None:
    """Return the entity with ``entity_id`` in ``data``, or None when there is none."""
    return next((e for e in data.entities if e.id == entity_id), None)


def with_edits(
    data: BudgetData,
    amounts: Mapping[int, tuple[str, int | None]],
    balances: Mapping[int, int],
) -> BudgetData:
    """Return a What-if scratch copy of ``data`` (§7): ``data`` itself is not changed.

    Args:
        amounts: entity id -> (effective month, cents or None for card Auto). The
            edit acts as an ``amount_history`` row at that month: it replaces a row
            at the same month and holds until the entity's next stored row.
        balances: account id -> balance in cents, replacing the entered balance.

    Returns:
        The edited copy.
    """
    def edited_history(eid: int, history: AmountHistory) -> AmountHistory:
        if eid not in amounts:
            return history
        month, cents = amounts[eid]
        rows = [r for r in history if r[0] != month] + [(month, cents)]
        return tuple(sorted(rows, key=lambda r: r[0]))

    ids = set(data.amounts) | set(amounts)
    new_amounts = {eid: edited_history(eid, data.amounts.get(eid, ())) for eid in ids}
    entities = tuple(
        dataclasses.replace(e, balance=balances[e.id]) if e.id in balances else e for e in data.entities
    )
    return dataclasses.replace(data, entities=entities, amounts=MappingProxyType(new_amounts))


def load(store: Store) -> BudgetData:
    """Read the whole database into a :class:`BudgetData` (shell side).

    Args:
        store: the open database.

    Returns:
        A frozen snapshot of every table the calculations use.
    """
    conn = store.conn
    history: dict[int, list[tuple[str, int | None]]] = {}
    for row in conn.execute("SELECT entity_id, effective_month, amount FROM amount_history ORDER BY effective_month"):
        history.setdefault(row[0], []).append((row[1], row[2]))
    entries = {
        (row[0], row[1]): MonthEntry(row[2], row[3])
        for row in conn.execute("SELECT entity_id, month, paid, note FROM month_entries")
    }
    rules = {
        row[0]: Rule(row[1], row[2], row[3])
        for row in conn.execute("SELECT entity_id, description_contains, tolerance_pct, tolerance_abs FROM rules")
    }
    ignored = tuple(
        Ignore(*row)
        for row in conn.execute("SELECT finding_type, entity_id, description, book_account, month FROM ignored")
    )
    return BudgetData(
        entities=with_kinds(tuple(store.entities())),
        types=tuple(store.types()),
        amounts=MappingProxyType({k: tuple(v) for k, v in history.items()}),
        month_entries=MappingProxyType(entries),
        rules=MappingProxyType(rules),
        ignored=ignored,
        settings=MappingProxyType(dict(store.settings())),
    )
