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
from budgetbuddy.model import ACCOUNT_KINDS, KINDS, Store
from budgetbuddy.months import parse_month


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
        parse_month(ent.start_month)
        if ent.end_month:
            parse_month(ent.end_month)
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
        bill = t.kind in ("loan", "card") or t.kind == "expense"
        for (paid,) in entries:
            if not bill:
                if paid is not None:
                    raise ValidationError("Non-bills cannot have Paid/Due.")
            elif paid not in (0, 1):
                raise ValidationError("Bills must be Due or Paid.")


def load_validated_export(conn: sqlite3.Connection, data: dict[str, Any]) -> None:
    migrated = validated_dump(data)
    load_app_data_into(conn, migrated)
    conn.commit()


def validated_dump(data: dict[str, Any]) -> dict[str, Any]:
    from budgetbuddy.db import dump_app_data

    if int(data["schema_version"]) > SCHEMA_VERSION:
        raise BudgetError("This export is from a newer BudgetBuddy.")
    memory = sqlite3.connect(":memory:")
    memory.row_factory = sqlite3.Row
    memory.execute("PRAGMA foreign_keys = ON")
    try:
        create_new_db_on(memory)
        try:
            load_app_data_into(memory, data)
        except sqlite3.Error as exc:
            raise ValidationError(str(exc)) from exc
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
