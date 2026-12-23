"""JSON import validation against types rules and stored invariants."""

from __future__ import annotations

import sqlite3
from typing import Any

from budgetbuddy import SCHEMA_VERSION
from budgetbuddy.db import (
    load_app_data_into,
    migrate,
    schema_version,
)
from budgetbuddy.errors import BudgetError, ValidationError
from budgetbuddy.model import ACCOUNT_KINDS, KINDS, Store, entity_fields
from budgetbuddy.money import MONEY_MAX
from budgetbuddy.months import parse_month
from budgetbuddy.monthview import attach_kinds, is_bill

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
    store = Store(conn)
    types = store.types()
    if not types:
        raise ValidationError("Export has no types.")
    seen_names = set()
    kind_freq: dict[tuple[str, str | None], int] = {}
    by_id = {}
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
    guids = set()
    for ent in store.entities():
        t = by_id.get(ent.type_id)
        if t is None:
            raise ValidationError("Unknown type.")
        _validate_entity_row(store, ent, t)
        if t.kind in ACCOUNT_KINDS and ent.gnucash_account:
            if ent.gnucash_account in guids:
                raise ValidationError("Another account already uses that book account.")
            guids.add(ent.gnucash_account)
        if t.kind != "checking":
            row = conn.execute(
                """SELECT COUNT(*) FROM amount_history
                   WHERE entity_id = ? AND effective_month <= ?""",
                (ent.id, ent.start_month),
            ).fetchone()
            if row[0] < 1:
                raise ValidationError("Every amount needs a history row at start month.")
            nulls = conn.execute(
                """SELECT amount FROM amount_history WHERE entity_id = ?""",
                (ent.id,),
            ).fetchall()
            for (amount,) in nulls:
                if amount is None and t.kind != "card":
                    raise ValidationError("Only cards may have a blank payment.")
                if amount is not None and not _valid_amount(amount):
                    raise ValidationError(f"{ent.name}: an amount is not valid.")
        else:
            extra = conn.execute(
                "SELECT 1 FROM amount_history WHERE entity_id = ? LIMIT 1",
                (ent.id,),
            ).fetchone()
            if extra:
                raise ValidationError("Checking entities have no amount history.")
        entries = conn.execute(
            "SELECT paid FROM month_entries WHERE entity_id = ?",
            (ent.id,),
        ).fetchall()
        # Card charges (expenses paid from a card) are not bills (§8).
        bill = is_bill(attach_kinds(store, ent))
        for (paid,) in entries:
            if not bill:
                if paid is not None:
                    raise ValidationError("Non-bills cannot have Paid/Due.")
            elif paid not in (0, 1):
                raise ValidationError("Bills must be Due or Paid.")
    _validate_months(conn)
    _validate_ignored(conn)


def _validate_entity_row(store: Store, ent: Any, type_row: Any) -> None:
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


def _validate_months(conn: sqlite3.Connection) -> None:
    """Refuse an amount or month entry whose month isn't a valid ``YYYY-MM``.

    conn: the in-memory import database.
    """
    for table, col in (("amount_history", "effective_month"), ("month_entries", "month")):
        for (month,) in conn.execute(f"SELECT {col} FROM {table}"):
            try:
                parse_month(month)
            except ValidationError as exc:
                raise ValidationError(f"{table}.{col}: {exc}") from exc


def _validate_ignored(conn: sqlite3.Connection) -> None:
    """Refuse ignored rows that don't fit their finding type's scope (§8).

    conn: the in-memory import database.
    """
    seen: set[tuple[Any, ...]] = set()
    rows = conn.execute(
        "SELECT finding_type, entity_id, description, book_account, month FROM ignored"
    ).fetchall()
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
    migrated = validated_dump(data)
    load_app_data_into(conn, migrated)
    conn.commit()


def validated_dump(data: dict[str, Any]) -> dict[str, Any]:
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
    from budgetbuddy.db import _apply_schema

    _apply_schema(conn)
    conn.commit()


def empty_dump() -> dict:
    """App data of a brand-new database (used by Reset all data)."""
    from budgetbuddy.db import dump_app_data

    memory = sqlite3.connect(":memory:")
    memory.row_factory = sqlite3.Row
    try:
        create_new_db_on(memory)
        return dump_app_data(memory)
    finally:
        memory.close()
