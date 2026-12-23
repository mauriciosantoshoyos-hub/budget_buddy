"""JSON import validation against types rules and stored invariants.

:func:`validated_dump` takes the parsed export and returns the migrated app
data, or refuses it; it never touches the user's database or a file, and the
export passed in is not changed. It loads the export into a private in-memory
database first, because the schema's column and foreign-key rules and the
migrations of older exports are SQL. The rules this module adds are the pure
``check_*`` functions; :func:`validate_loaded` only reads rows for them.
Writing the result into the real database is the caller's (shell) step.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any

from budgetbuddy import SCHEMA_VERSION
from budgetbuddy.db import (
    load_app_data_into,
    migrate,
    schema_version,
)
from budgetbuddy.errors import BudgetError, ValidationError
from budgetbuddy.model import (
    ACCOUNT_KINDS,
    KINDS,
    Entity,
    EntityType,
    Store,
    entity_fields,
)
from budgetbuddy.money import MONEY_MAX
from budgetbuddy.months import parse_month
from budgetbuddy.monthview import attach_kinds, is_bill
from budgetbuddy.snapshot import load

# Which ignored columns each finding type sets (§8, §6.4); Untracked sets
# either the description or the book account.
IGNORE_SCOPES: dict[str, tuple[frozenset[str], ...]] = {
    "untracked": (frozenset({"description"}), frozenset({"book_account"})),
    "missing": (frozenset({"entity_id", "month"}),),
    "amount_drift": (frozenset({"entity_id", "month"}),),
    "balance_drift": (frozenset({"entity_id", "month"}),),
    "stale": (frozenset({"entity_id", "month"}),),
    "link_broken": (frozenset({"entity_id", "book_account"}),),
}
IGNORE_COLUMNS = ("entity_id", "description", "book_account", "month")
DATA_TABLES = ("entity_types", "entities", "amount_history", "rules", "month_entries", "ignored")
SETTINGS_KEYS = ("match_window_days", "tolerance_pct", "tolerance_abs", "stale_months")
AMOUNT_MAX_CENTS = int(MONEY_MAX * 100)


def validate_loaded(conn: sqlite3.Connection) -> None:
    """Refuse loaded export data that breaks a stored invariant (shell).

    Args:
        conn: the private in-memory database the export was loaded into.

    Raises:
        ValidationError: the first rule broken, checked in a fixed order
            (types, then each entity in id order, then months, then ignored rows).

    The rules themselves are the pure ``check_*`` functions; this only reads
    the rows for them. Entity fields go through ``Store.validate_entity_fields``,
    which looks up linked accounts in ``conn``.
    """
    store = Store(conn)
    by_id = check_types(tuple(store.types()))
    guids: set[str] = set()
    snap = load(store)
    for ent in store.entities():
        t = by_id.get(ent.type_id)
        if t is None:
            raise ValidationError("Unknown type.")
        _validate_entity_row(store, ent, t)
        if t.kind in ACCOUNT_KINDS and ent.gnucash_account:
            if ent.gnucash_account in guids:
                raise ValidationError("Another account already uses that book account.")
            guids.add(ent.gnucash_account)
        history = tuple(
            (r[0], r[1])
            for r in conn.execute("SELECT effective_month, amount FROM amount_history WHERE entity_id = ?", (ent.id,))
        )
        check_amounts(ent.name, t.kind, ent.start_month, history)
        paid = tuple(r[0] for r in conn.execute("SELECT paid FROM month_entries WHERE entity_id = ?", (ent.id,)))
        # Card charges (expenses paid from a card) are not bills (§8).
        check_entries(is_bill(attach_kinds(snap, ent)), paid)
    check_months(
        tuple(
            (table, col, r[0])
            for table, col in (("amount_history", "effective_month"), ("month_entries", "month"))
            for r in conn.execute(f"SELECT {col} FROM {table}")
        )
    )
    check_ignored(
        tuple(
            dict(r)
            for r in conn.execute("SELECT finding_type, entity_id, description, book_account, month FROM ignored")
        )
    )


def check_types(types: Sequence[EntityType]) -> Mapping[int, EntityType]:
    """Refuse a type list the Types dialog couldn't have made (pure).

    Args:
        types: every type of the export, in id order.

    Returns:
        Type id -> type.

    Raises:
        ValidationError: no types, a duplicate name (case ignored), an unknown
            kind, a wrong frequency, or a kind / frequency with no type left.
    """
    if not types:
        raise ValidationError("Export has no types.")
    seen_names: set[str] = set()
    kind_freq: dict[tuple[str, str | None], int] = {}
    by_id: dict[int, EntityType] = {}
    for t in types:
        key = t.name.casefold()
        if key in seen_names:
            raise ValidationError("A type with that name already exists.")
        seen_names.add(key)
        if t.kind not in KINDS:
            raise ValidationError("Unknown kind.")
        if t.kind in ("expense", "income") and t.frequency not in ("monthly", "yearly"):
            raise ValidationError("Expense and income types need a frequency.")
        if t.kind not in ("expense", "income") and t.frequency is not None:
            raise ValidationError("This kind cannot have a frequency.")
        kind_freq[(t.kind, t.frequency)] = kind_freq.get((t.kind, t.frequency), 0) + 1
        by_id[t.id] = t
    for kind in KINDS:
        freqs = ("monthly", "yearly") if kind in ("expense", "income") else (None,)
        for freq in freqs:
            if kind_freq.get((kind, freq), 0) < 1:
                raise ValidationError("Can't remove the last type of this kind.")
    return MappingProxyType(by_id)


def check_amounts(name: str, kind: str, start_month: str, history: Sequence[tuple[str, Any]]) -> None:
    """Refuse an entity's amount history that breaks §4.0d (pure).

    Args:
        name: the entity's name, for the message.
        kind: its kind; checking has no amounts, only cards may have a blank one.
        start_month: its start month; an amount must be in effect by then.
        history: its ``amount_history`` rows as (effective month, amount).

    Raises:
        ValidationError: naming the first rule broken.
    """
    if kind == "checking":
        if history:
            raise ValidationError("Checking entities have no amount history.")
        return
    if not any(month <= start_month for month, _amount in history):
        raise ValidationError("Every amount needs a history row at start month.")
    for _month, amount in history:
        if amount is None and kind != "card":
            raise ValidationError("Only cards may have a blank payment.")
        if amount is not None and not _valid_amount(amount):
            raise ValidationError(f"{name}: an amount is not valid.")


def check_entries(bill: bool, paid: Sequence[Any]) -> None:
    """Refuse Paid/Due values that don't fit the entity (pure).

    Args:
        bill: whether the entity is a bill (has a Paid / Due status).
        paid: the ``paid`` value of each of its month entries.

    Raises:
        ValidationError: a non-bill has a status, or a bill's status isn't 0 or 1.
    """
    for value in paid:
        if not bill:
            if value is not None:
                raise ValidationError("Non-bills cannot have Paid/Due.")
        elif value not in (0, 1):
            raise ValidationError("Bills must be Due or Paid.")


def _validate_entity_row(store: Store, ent: Entity, type_row: EntityType) -> None:
    """Refuse a stored entity that the Edit dialog would refuse (§4.0d).

    store: the in-memory import database.
    ent: the loaded entity.
    type_row: its type.
    Raises ValidationError naming the entity.
    """
    try:
        cleaned = store.validate_entity_fields(
            {**entity_fields(ent), "id": ent.id}, type_row=type_row
        )
    except ValidationError as exc:
        raise ValidationError(f"{ent.name}: {exc}") from exc
    # A link this kind doesn't use would still make it a dependent.
    for key in ("pay_from", "deposit_to"):
        if getattr(ent, key) is not None and cleaned[key] is None:
            raise ValidationError(f"{ent.name}: {key} does not apply to this kind.")


def _valid_amount(amount: Any) -> bool:
    """True if ``amount`` is whole cents from $0 to the money maximum.

    amount: a stored ``amount_history.amount`` (not NULL).
    """
    return type(amount) is int and 0 <= amount <= AMOUNT_MAX_CENTS


def check_months(rows: Sequence[tuple[str, str, Any]]) -> None:
    """Refuse an amount or month entry whose month isn't a valid ``YYYY-MM`` (pure).

    Args:
        rows: (table, column, stored month) for every amount and month entry.

    Raises:
        ValidationError: naming the table and column of the first bad month.
    """
    for table, col, month in rows:
        try:
            parse_month(month)
        except ValidationError as exc:
            raise ValidationError(f"{table}.{col}: {exc}") from exc


def check_ignored(rows: Sequence[Mapping[str, Any]]) -> None:
    """Refuse ignored rows that don't fit their finding type's scope (§8) (pure).

    Args:
        rows: every ``ignored`` row (finding_type plus the IGNORE_COLUMNS), in stored order.

    Raises:
        ValidationError: an unknown finding type, wrong columns set, a bad
            description, book account or month, or a duplicate row.
    """
    seen: set[tuple[Any, ...]] = set()
    for row in rows:
        ftype = row["finding_type"]
        scopes = IGNORE_SCOPES.get(ftype)
        if scopes is None:
            raise ValidationError(f"Ignored row has an unknown finding type ({ftype}).")
        set_cols = frozenset(c for c in IGNORE_COLUMNS if row[c] is not None)
        if set_cols not in scopes:
            raise ValidationError(f"Ignored {ftype} row sets the wrong columns.")
        desc = row["description"]
        if desc is not None and (
            not isinstance(desc, str) or not desc or desc != desc.strip().casefold()
        ):
            raise ValidationError("Ignored description must be non-empty, trimmed and casefolded.")
        book = row["book_account"]
        if book is not None and (not isinstance(book, str) or not book):
            raise ValidationError("Ignored book account cannot be blank.")
        if row["month"] is not None:
            try:
                parse_month(row["month"])
            except ValidationError as exc:
                raise ValidationError(f"ignored.month: {exc}") from exc
        key = (ftype, *(row[c] for c in IGNORE_COLUMNS))
        if key in seen:
            raise ValidationError(f"Duplicate ignored {ftype} row.")
        seen.add(key)


def _check_shape(data: Any, columns: dict[str, frozenset[str]]) -> None:
    """Refuse an export whose structure isn't an app export, before loading.

    data: the parsed JSON.
    columns: each data table's column names, from the schema.
    Raises ValidationError (never KeyError / TypeError) so the import dialog
    can show it.
    """
    if not isinstance(data, dict):
        raise ValidationError("Not a BudgetBuddy export.")
    version = data.get("schema_version")
    if type(version) is not int or version < 1:
        raise ValidationError("Not a BudgetBuddy export (bad schema_version).")
    settings = data.get("settings")
    if not isinstance(settings, dict):
        raise ValidationError("Export settings are missing.")
    missing = [k for k in SETTINGS_KEYS if k not in settings]
    if missing:
        raise ValidationError(f"Export settings are missing {', '.join(missing)}.")
    for table in DATA_TABLES:
        rows = data.get(table, [])
        if not isinstance(rows, list):
            raise ValidationError(f"Export {table} must be a list.")
        for row in rows:
            if not isinstance(row, dict):
                raise ValidationError(f"Export {table} has a row that isn't an object.")
            unknown = set(row) - columns[table]
            if unknown:
                raise ValidationError(
                    f"Export {table} has unknown columns: {', '.join(sorted(map(str, unknown)))}."
                )


def _table_columns(conn: sqlite3.Connection) -> dict[str, frozenset[str]]:
    """Each data table's column names in ``conn``'s schema."""
    return {
        table: frozenset(r[1] for r in conn.execute(f"PRAGMA table_info({table})"))
        for table in DATA_TABLES
    }


def load_validated_export(conn: sqlite3.Connection, data: dict[str, Any]) -> None:
    """Validate ``data`` and replace everything in ``conn`` with it (shell).

    Args:
        conn: the database to replace.
        data: the parsed export.
    """
    migrated = validated_dump(data)
    load_app_data_into(conn, migrated)
    conn.commit()


def validated_dump(data: dict[str, Any]) -> dict[str, Any]:
    """Return the export as current-schema app data, or refuse it.

    Args:
        data: the parsed export JSON; it is not changed.

    Returns:
        A new dict in ``dump_app_data`` form, migrated to this version's schema.

    Raises:
        ValidationError: the export isn't valid app data.
        BudgetError: the export is from a newer version.
    """
    from budgetbuddy.db import dump_app_data

    memory = sqlite3.connect(":memory:")
    memory.row_factory = sqlite3.Row
    memory.execute("PRAGMA foreign_keys = ON")
    try:
        create_new_db_on(memory)
        _check_shape(data, _table_columns(memory))
        if data["schema_version"] > SCHEMA_VERSION:
            raise BudgetError("This export is from a newer BudgetBuddy.")
        try:
            load_app_data_into(memory, data)
            # Foreign keys are deferred while loading; check them now so a
            # dangling reference is refused here, not at the real commit.
            broken = memory.execute("PRAGMA foreign_key_check").fetchall()
        except sqlite3.Error as exc:
            raise ValidationError(str(exc)) from exc
        if broken:
            table = broken[0][0]
            raise ValidationError(f"Export {table} has a reference that doesn't resolve.")
        if schema_version(memory) < SCHEMA_VERSION:
            migrate(memory)
        validate_loaded(memory)
        return dump_app_data(memory)
    finally:
        memory.close()


def create_new_db_on(conn: sqlite3.Connection) -> None:
    """Give the empty database ``conn`` this version's schema and default rows."""
    from budgetbuddy.db import _apply_schema

    _apply_schema(conn)
    conn.commit()


def empty_dump() -> dict[str, Any]:
    """App data of a brand-new database (used by Reset all data)."""
    from budgetbuddy.db import dump_app_data

    memory = sqlite3.connect(":memory:")
    memory.row_factory = sqlite3.Row
    try:
        create_new_db_on(memory)
        return dump_app_data(memory)
    finally:
        memory.close()
