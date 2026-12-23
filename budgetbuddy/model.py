"""Kinds, types, entities, amount history, validation."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Any

from budgetbuddy.errors import ValidationError
from budgetbuddy.money import parse_apr, parse_money, parse_pct
from budgetbuddy.months import in_range, parse_month

KINDS = ("checking", "loan", "card", "expense", "income")
ACCOUNT_KINDS = ("checking", "loan", "card")
FREQUENCIES = ("monthly", "yearly")
FINDING_SCOPES = {
    "untracked_description": ("description",),
    "untracked_book_account": ("book_account",),
    "missing": ("entity_id", "month"),
    "amount_drift": ("entity_id", "month"),
    "balance_drift": ("entity_id", "month"),
    "stale": ("entity_id", "month"),
    "link_broken": ("entity_id", "book_account"),
}


def _trim_name(name: str) -> str:
    if name is None:
        raise ValidationError("Name cannot be blank.")
    trimmed = str(name).strip()
    if not trimmed:
        raise ValidationError("Name cannot be blank.")
    return trimmed


def _day(value: Any, label: str) -> int:
    try:
        day = int(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{label} must be 1–31.") from exc
    if day < 1 or day > 31:
        raise ValidationError(f"{label} must be 1–31.")
    return day


def _month_num(value: Any, label: str) -> int:
    try:
        month = int(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{label} must be 1–12.") from exc
    if month < 1 or month > 12:
        raise ValidationError(f"{label} must be 1–12.")
    return month


@dataclass
class EntityType:
    id: int
    name: str
    kind: str
    frequency: str | None


@dataclass(frozen=True)
class Entity:
    id: int
    type_id: int
    name: str
    start_month: str
    end_month: str | None = None
    notes: str | None = None
    gnucash_account: str | None = None
    balance: int | None = None
    balance_as_of: str | None = None
    apr: str | None = None
    card_limit: int | None = None
    due_day: int | None = None
    due_month: int | None = None
    deposit_day: int | None = None
    deposit_month: int | None = None
    pay_from: int | None = None
    deposit_to: int | None = None
    category: str | None = None
    target_month: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def kind(self) -> str:
        return str(self.extra.get("kind", ""))

    @property
    def frequency(self) -> str | None:
        return self.extra.get("frequency")

    def is_in_range(self, month: str) -> bool:
        return in_range(month, self.start_month, self.end_month)

    def is_shown(self, month: str) -> bool:
        if not self.is_in_range(month):
            return False
        freq = self.frequency
        kind = self.kind
        if kind in ACCOUNT_KINDS or freq == "monthly" or freq is None:
            return True
        if freq == "yearly":
            mm = int(month[5:7])
            if kind == "expense":
                return self.due_month == mm
            if kind == "income":
                return self.deposit_month == mm
        return False


def row_to_type(row: sqlite3.Row) -> EntityType:
    return EntityType(
        id=row["id"],
        name=row["name"],
        kind=row["kind"],
        frequency=row["frequency"],
    )


def row_to_entity(row: sqlite3.Row) -> Entity:
    keys = row.keys()
    extra = {}
    if "kind" in keys:
        extra["kind"] = row["kind"]
    if "frequency" in keys:
        extra["frequency"] = row["frequency"]
    return Entity(
        id=row["id"],
        type_id=row["type_id"],
        name=row["name"],
        start_month=row["start_month"],
        end_month=row["end_month"],
        notes=row["notes"],
        gnucash_account=row["gnucash_account"],
        balance=row["balance"],
        balance_as_of=row["balance_as_of"],
        apr=row["apr"],
        card_limit=row["card_limit"],
        due_day=row["due_day"],
        due_month=row["due_month"],
        deposit_day=row["deposit_day"],
        deposit_month=row["deposit_month"],
        pay_from=row["pay_from"],
        deposit_to=row["deposit_to"],
        category=row["category"],
        target_month=row["target_month"],
        extra=extra,
    )


class Store:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def types(self) -> list[EntityType]:
        rows = self.conn.execute(
            "SELECT * FROM entity_types ORDER BY id"
        ).fetchall()
        return [row_to_type(r) for r in rows]

    def type_by_id(self, type_id: int) -> EntityType:
        row = self.conn.execute(
            "SELECT * FROM entity_types WHERE id = ?", (type_id,)
        ).fetchone()
        if row is None:
            raise ValidationError("Unknown type.")
        return row_to_type(row)

    def type_in_use(self, type_id: int) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM entities WHERE type_id = ? LIMIT 1", (type_id,)
        ).fetchone()
        return row is not None

    def count_kind_freq(self, kind: str, frequency: str | None) -> int:
        if frequency is None:
            row = self.conn.execute(
                "SELECT COUNT(*) FROM entity_types WHERE kind = ? AND frequency IS NULL",
                (kind,),
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT COUNT(*) FROM entity_types WHERE kind = ? AND frequency = ?",
                (kind, frequency),
            ).fetchone()
        return int(row[0])

    def add_type(self, name: str, kind: str, frequency: str | None) -> EntityType:
        name = _trim_name(name)
        if kind not in KINDS:
            raise ValidationError("Unknown kind.")
        if kind in ("expense", "income"):
            if frequency not in FREQUENCIES:
                raise ValidationError("Expense and income types need a frequency.")
        else:
            if frequency is not None:
                raise ValidationError("This kind cannot have a frequency.")
        self._unique_type_name(name)
        cur = self.conn.execute(
            "INSERT INTO entity_types (name, kind, frequency) VALUES (?, ?, ?)",
            (name, kind, frequency),
        )
        self.conn.commit()
        type_id = cur.lastrowid
        if type_id is None:
            raise ValidationError("Could not save type.")
        return self.type_by_id(type_id)

    def _unique_type_name(self, name: str, *, exclude_id: int | None = None) -> None:
        # SQLite NOCASE is ASCII-only; the spec requires Unicode casefold.
        folded = name.casefold()
        rows = self.conn.execute("SELECT id, name FROM entity_types").fetchall()
        if any(row["id"] != exclude_id and row["name"].casefold() == folded for row in rows):
            raise ValidationError("A type with that name already exists.")

    def update_type(
        self,
        type_id: int,
        *,
        name: str | None = None,
        kind: str | None = None,
        frequency: str | None | object = ...,
    ) -> EntityType:
        current = self.type_by_id(type_id)
        new_name = _trim_name(name) if name is not None else current.name
        new_kind = kind if kind is not None else current.kind
        if frequency is ...:
            new_freq = current.frequency
        else:
            new_freq = frequency  # type: ignore[assignment]
        if new_kind not in KINDS:
            raise ValidationError("Unknown kind.")
        if new_kind in ("expense", "income"):
            if new_freq not in FREQUENCIES:
                raise ValidationError("Expense and income types need a frequency.")
        else:
            if new_freq is not None:
                raise ValidationError("This kind cannot have a frequency.")
        self._unique_type_name(new_name, exclude_id=type_id)
        used = self.type_in_use(type_id)
        last = self.count_kind_freq(current.kind, current.frequency) <= 1
        kind_changed = new_kind != current.kind or new_freq != current.frequency
        if kind_changed and used:
            raise ValidationError("Kind and frequency are locked because the type is in use.")
        if kind_changed and last:
            raise ValidationError("Can't change the last type of this kind.")
        self.conn.execute(
            "UPDATE entity_types SET name = ?, kind = ?, frequency = ? WHERE id = ?",
            (new_name, new_kind, new_freq, type_id),
        )
        self.conn.commit()
        return self.type_by_id(type_id)

    def delete_type(self, type_id: int) -> None:
        current = self.type_by_id(type_id)
        if self.type_in_use(type_id):
            raise ValidationError("Can't remove a type that is in use.")
        if self.count_kind_freq(current.kind, current.frequency) <= 1:
            raise ValidationError("Can't remove the last type of this kind.")
        self.conn.execute("DELETE FROM entity_types WHERE id = ?", (type_id,))
        self.conn.commit()

    def entities(self) -> list[Entity]:
        rows = self.conn.execute(
            """SELECT e.*, t.kind, t.frequency
               FROM entities e JOIN entity_types t ON t.id = e.type_id
               ORDER BY e.id"""
        ).fetchall()
        return [row_to_entity(r) for r in rows]

    def entity(self, entity_id: int) -> Entity:
        row = self.conn.execute(
            """SELECT e.*, t.kind, t.frequency
               FROM entities e JOIN entity_types t ON t.id = e.type_id
               WHERE e.id = ?""",
            (entity_id,),
        ).fetchone()
        if row is None:
            raise ValidationError("Unknown entity.")
        return row_to_entity(row)

    def dependents(self, account_id: int) -> list[Entity]:
        rows = self.conn.execute(
            """SELECT e.*, t.kind, t.frequency
               FROM entities e JOIN entity_types t ON t.id = e.type_id
               WHERE e.pay_from = ? OR e.deposit_to = ?
               ORDER BY e.id""",
            (account_id, account_id),
        ).fetchall()
        return [row_to_entity(r) for r in rows]

    def amount_in_effect(self, entity_id: int, month: str) -> int | None:
        parse_month(month, bounded=False)
        row = self.conn.execute(
            """SELECT amount FROM amount_history
               WHERE entity_id = ? AND effective_month <= ?
               ORDER BY effective_month DESC LIMIT 1""",
            (entity_id, month),
        ).fetchone()
        if row is None:
            return None
        return row["amount"]

    def set_amount(
        self, entity_id: int, month: str, amount: int | None, *, always_write: bool = False
    ) -> None:
        parse_month(month)
        current = self.amount_in_effect(entity_id, month)
        if not always_write and current == amount:
            return
        self.conn.execute(
            """INSERT INTO amount_history (entity_id, effective_month, amount)
               VALUES (?, ?, ?)
               ON CONFLICT(entity_id, effective_month) DO UPDATE SET amount = excluded.amount""",
            (entity_id, month, amount),
        )

    def categories(self) -> list[str]:
        rows = self.conn.execute(
            """SELECT DISTINCT category FROM entities
               WHERE category IS NOT NULL AND category != ''
               ORDER BY category COLLATE NOCASE"""
        ).fetchall()
        return [r[0] for r in rows]

    def settings(self) -> dict[str, Any]:
        row = self.conn.execute("SELECT * FROM settings WHERE id = 1").fetchone()
        return dict(row)

    def update_settings(self, **fields: Any) -> None:
        current = self.settings()
        gnucash_book = fields.get("gnucash_book", current["gnucash_book"])
        match_window_days = fields.get("match_window_days", current["match_window_days"])
        tolerance_pct = fields.get("tolerance_pct", current["tolerance_pct"])
        tolerance_abs = fields.get("tolerance_abs", current["tolerance_abs"])
        stale_months = fields.get("stale_months", current["stale_months"])
        try:
            days = int(match_window_days)
        except (TypeError, ValueError) as exc:
            raise ValidationError("Match window must be 0–31 days.") from exc
        if days < 0 or days > 31:
            raise ValidationError("Match window must be 0–31 days.")
        try:
            stale = int(stale_months)
        except (TypeError, ValueError) as exc:
            raise ValidationError("Stale months must be 1–24.") from exc
        if stale < 1 or stale > 24:
            raise ValidationError("Stale months must be 1–24.")
        if isinstance(tolerance_pct, str):
            pct = parse_pct(tolerance_pct)
        else:
            pct = parse_pct(str(tolerance_pct))
        if isinstance(tolerance_abs, str):
            abs_cents = parse_money(tolerance_abs, allow_negative=False)
        else:
            abs_cents = int(tolerance_abs)
        if abs_cents is None or abs_cents < 0:
            raise ValidationError("Tolerance must be at least $0.")
        self.conn.execute(
            """UPDATE settings SET gnucash_book = ?, match_window_days = ?,
               tolerance_pct = ?, tolerance_abs = ?, stale_months = ? WHERE id = 1""",
            (gnucash_book or "", days, pct, abs_cents, stale),
        )
        self.conn.commit()

    def validate_entity_fields(self, fields: dict[str, Any], *, type_row: EntityType) -> dict[str, Any]:
        kind = type_row.kind
        freq = type_row.frequency
        name = _trim_name(fields["name"])
        start = parse_month(fields["start_month"])
        end = fields.get("end_month")
        end = parse_month(end) if end else None
        if end is not None and end < start:
            raise ValidationError("End month cannot be before start month.")
        out: dict[str, Any] = {
            "type_id": type_row.id,
            "name": name,
            "start_month": start,
            "end_month": end,
            "notes": fields.get("notes") or None,
            "gnucash_account": (fields.get("gnucash_account") or None),
            "category": (str(fields["category"]).strip() if fields.get("category") else None),
            "balance": None,
            "balance_as_of": None,
            "apr": None,
            "card_limit": None,
            "due_day": None,
            "due_month": None,
            "deposit_day": None,
            "deposit_month": None,
            "pay_from": None,
            "deposit_to": None,
            "target_month": None,
        }
        if kind in ACCOUNT_KINDS:
            if fields.get("balance") is None or fields.get("balance") == "":
                raise ValidationError("Balance is required.")
            if isinstance(fields.get("balance"), int):
                out["balance"] = fields["balance"]
            else:
                out["balance"] = parse_money(str(fields["balance"]), allow_negative=True)
            if not fields.get("balance_as_of"):
                raise ValidationError("Balance as of is required.")
            out["balance_as_of"] = parse_month(fields["balance_as_of"])
        if kind in ("loan", "card"):
            if fields.get("apr") in (None, ""):
                raise ValidationError("APR is required.")
            out["apr"] = parse_apr(str(fields["apr"]))
            out["due_day"] = _day(fields.get("due_day"), "Due day")
            pay_from = fields.get("pay_from")
            if not pay_from:
                raise ValidationError("Pay from is required.")
            out["pay_from"] = int(pay_from)
            self._require_kind(out["pay_from"], ("checking",), "Pay from", at=start)
            target = fields.get("target_month")
            if target:
                out["target_month"] = parse_month(target)
                if out["target_month"] < out["balance_as_of"]:
                    raise ValidationError("Target month cannot be before balance as of.")
        if kind == "card":
            limit = fields.get("card_limit")
            if limit not in (None, ""):
                if isinstance(limit, int):
                    cents = limit
                else:
                    cents = parse_money(str(limit), allow_negative=False)
                if cents <= 0:
                    raise ValidationError("Limit must be greater than $0.")
                out["card_limit"] = cents
        if kind == "expense":
            out["due_day"] = _day(fields.get("due_day"), "Due day")
            pay_from = fields.get("pay_from")
            if not pay_from:
                raise ValidationError("Pay from is required.")
            out["pay_from"] = int(pay_from)
            self._require_kind(out["pay_from"], ("checking", "card"), "Pay from", at=start)
            if freq == "yearly":
                out["due_month"] = _month_num(fields.get("due_month"), "Due month")
        if kind == "income":
            out["deposit_day"] = _day(fields.get("deposit_day"), "Deposit day")
            deposit_to = fields.get("deposit_to")
            if not deposit_to:
                raise ValidationError("Deposit to is required.")
            out["deposit_to"] = int(deposit_to)
            self._require_kind(out["deposit_to"], ("checking",), "Deposit to", at=start)
            if freq == "yearly":
                out["deposit_month"] = _month_num(fields.get("deposit_month"), "Deposit month")
        guid = out["gnucash_account"]
        if guid:
            clash = self.conn.execute(
                """SELECT e.id FROM entities e
                   JOIN entity_types t ON t.id = e.type_id
                   WHERE e.gnucash_account = ? AND t.kind IN ('checking','loan','card')""",
                (guid,),
            ).fetchone()
            exclude = fields.get("id")
            if clash is not None and clash[0] != exclude and kind in ACCOUNT_KINDS:
                raise ValidationError("Another account already uses that book account.")
        return out

    def _require_kind(
        self, entity_id: int, kinds: tuple[str, ...], label: str, *, at: str
    ) -> Entity:
        other = self.entity(entity_id)
        if other.kind not in kinds:
            raise ValidationError(f"{label} must be a {' or '.join(kinds)} entity.")
        if not other.is_in_range(at):
            raise ValidationError(f"{label} is not in range in {at}.")
        return other

    def add_entity(self, fields: dict[str, Any]) -> Entity:
        type_row = self.type_by_id(int(fields["type_id"]))
        # Validate everything (fields, amount, rule) before the first write,
        # so a refused save leaves nothing behind for a later commit.
        cleaned = self.validate_entity_fields(fields, type_row=type_row)
        has_amount = type_row.kind in ("expense", "income", "loan", "card")
        cents = _first_amount(type_row.kind, fields.get("amount")) if has_amount else None
        rule = _rule_change(fields, type_row.kind, cleaned.get("gnucash_account"))
        try:
            cols = list(cleaned.keys())
            cur = self.conn.execute(
                f"INSERT INTO entities ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                [cleaned[c] for c in cols],
            )
            entity_id = cur.lastrowid
            if entity_id is None:
                raise ValidationError("Could not save entity.")
            if has_amount:
                self.set_amount(entity_id, cleaned["start_month"], cents, always_write=True)
            self._write_rule(entity_id, rule)
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        return self.entity(entity_id)

    def update_entity(self, entity_id: int, fields: dict[str, Any], *, selected_month: str) -> Entity:
        existing = self.entity(entity_id)
        # Fields the caller didn't pass keep their stored values (a partial
        # save must never wipe notes, the book link or the match rule).
        fields = {**entity_fields(existing), **fields}
        fields["id"] = entity_id
        type_id = int(fields.get("type_id", existing.type_id))
        type_row = self.type_by_id(type_id)
        if type_row.kind != existing.kind:
            raise ValidationError("Type can only change within the same kind.")
        # Validate everything before the first write (see add_entity).
        parse_month(selected_month)
        cleaned = self.validate_entity_fields(fields, type_row=type_row)
        self._check_dependents(existing, cleaned)
        amount_edit = (
            _amount_edit(existing.kind, fields)
            if existing.kind in ("expense", "income", "loan", "card") and "amount" in fields
            else _NO_AMOUNT_EDIT
        )
        rule = _rule_change(fields, type_row.kind, cleaned.get("gnucash_account"))
        try:
            self._write_update(entity_id, existing, cleaned, amount_edit, rule, selected_month)
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        return self.entity(entity_id)

    def _write_update(
        self,
        entity_id: int,
        existing: Entity,
        cleaned: dict[str, Any],
        amount_edit: Any,
        rule: Any,
        selected_month: str,
    ) -> None:
        """The writes of an already-validated update_entity (no commit)."""
        assignments = ", ".join(f"{c} = ?" for c in cleaned)
        self.conn.execute(
            f"UPDATE entities SET {assignments} WHERE id = ?",
            [cleaned[c] for c in cleaned] + [entity_id],
        )
        new_start = cleaned["start_month"]
        if new_start < existing.start_month and existing.kind != "checking":
            earliest = self.conn.execute(
                """SELECT effective_month FROM amount_history
                   WHERE entity_id = ? ORDER BY effective_month LIMIT 1""",
                (entity_id,),
            ).fetchone()
            if earliest is not None and earliest[0] > new_start:
                self.conn.execute(
                    """UPDATE amount_history SET effective_month = ?
                       WHERE entity_id = ? AND effective_month = ?""",
                    (new_start, entity_id, earliest[0]),
                )
        if amount_edit is not _NO_AMOUNT_EDIT:
            self.set_amount(entity_id, selected_month, amount_edit)
        self._write_rule(entity_id, rule)
        if existing.kind == "expense":
            self._bill_status_follows_pay_from(entity_id, existing.pay_from, cleaned["pay_from"])

    def _bill_status_follows_pay_from(
        self, entity_id: int, old_pay: int | None, new_pay: int | None, *, from_month: str | None = None
    ) -> None:
        """§4.0c: a bill that becomes a card charge loses its status; the reverse becomes Due."""
        old_card = _kind_of_id(self, old_pay) == "card"
        new_card = _kind_of_id(self, new_pay) == "card"
        if old_card == new_card:
            return
        where = "entity_id = ?" + (" AND month >= ?" if from_month else "")
        args: tuple[Any, ...] = (entity_id, from_month) if from_month else (entity_id,)
        if new_card:
            self.conn.execute(f"UPDATE month_entries SET paid = NULL WHERE {where}", args)
        else:
            self.conn.execute(
                f"UPDATE month_entries SET paid = 0 WHERE paid IS NULL AND {where}", args
            )

    def _check_dependents(self, existing: Entity, cleaned: dict[str, Any]) -> None:
        if existing.kind not in ("checking", "card"):
            return
        deps = self.dependents(existing.id)
        if not deps:
            return
        new_start = cleaned["start_month"]
        new_end = cleaned["end_month"]
        if new_start > existing.start_month:
            early = [d for d in deps if d.start_month < new_start]
            if early:
                names = ", ".join(d.name for d in early)
                raise ValidationError(
                    f"Can't move start month: dependents start earlier ({names})."
                )
        if new_end is not None:
            blocked = [d for d in deps if d.start_month > new_end]
            if blocked:
                names = ", ".join(d.name for d in blocked)
                raise ValidationError(
                    f"Can't end before dependents start ({names})."
                )

    def delete_entity(self, entity_id: int) -> None:
        existing = self.entity(entity_id)
        if existing.kind in ("checking", "card"):
            deps = self.dependents(entity_id)
            if deps:
                names = ", ".join(d.name for d in deps)
                raise ValidationError(
                    f"Can't delete while other entities use it ({names}). Deactivate instead."
                )
        self.conn.execute("DELETE FROM entities WHERE id = ?", (entity_id,))
        self.conn.commit()

    def save_notes(self, entity_id: int, month: str, this_month: str, always: str) -> None:
        """Save both Notes fields (§5.2a) in one transaction.

        A new month entry for a bill starts as Due (card charges: no status),
        so writing a note never changes Paid/Due.
        """
        from budgetbuddy.monthview import attach_kinds, is_bill, is_card_charge
        from budgetbuddy.snapshot import load

        ent = attach_kinds(load(self), self.entity(entity_id))
        this_month = this_month.rstrip()
        always = always.rstrip()
        row = self.conn.execute(
            "SELECT paid FROM month_entries WHERE entity_id = ? AND month = ?", (entity_id, month)
        ).fetchone()
        if row is not None:
            self.conn.execute(
                "UPDATE month_entries SET note = ? WHERE entity_id = ? AND month = ?",
                (this_month or None, entity_id, month),
            )
        elif this_month:
            paid = 0 if is_bill(ent) and not is_card_charge(ent) else None
            self.conn.execute(
                "INSERT INTO month_entries (entity_id, month, paid, note) VALUES (?, ?, ?, ?)",
                (entity_id, month, paid, this_month),
            )
        self.conn.execute("UPDATE entities SET notes = ? WHERE id = ?", (always or None, entity_id))
        self.conn.commit()

    def toggle_paid(self, entity_id: int, month: str) -> bool:
        """Flip Paid/Due for a bill in ``month`` (§5.3). Returns False if not toggleable."""
        from budgetbuddy.monthview import (
            amount_for,
            attach_kinds,
            is_bill,
            is_card_charge,
        )
        from budgetbuddy.snapshot import load

        data = load(self)
        ent = attach_kinds(data, self.entity(entity_id))
        if is_card_charge(ent) or not is_bill(ent) or not ent.is_in_range(month):
            return False
        if not amount_for(data, ent, month):
            return False
        row = self.conn.execute(
            "SELECT paid FROM month_entries WHERE entity_id = ? AND month = ?", (entity_id, month)
        ).fetchone()
        new = 0 if row is not None and row["paid"] == 1 else 1
        self.conn.execute(
            """INSERT INTO month_entries (entity_id, month, paid, note) VALUES (?, ?, ?, NULL)
               ON CONFLICT(entity_id, month) DO UPDATE SET paid = excluded.paid""",
            (entity_id, month, new),
        )
        self.conn.commit()
        return True

    def fork_entity(self, entity_id: int, selected_month: str, fields: dict[str, Any]) -> Entity:
        """Past-months "From <month> on" (§4.0c). One transaction; caller records undo.

        The old entity ends the month before ``selected_month``; a copy starts
        at ``selected_month`` with the edited fields. Non-forking fields apply
        to both; amounts, month entries and month-scoped ignores from the
        selected month on move to the copy.
        """
        from budgetbuddy.months import month_before

        existing = self.entity(entity_id)
        if existing.kind not in ("expense", "income"):
            raise ValidationError("Only expenses and income can fork.")
        if existing.start_month >= selected_month:
            return self.update_entity(entity_id, fields, selected_month=selected_month)
        base = entity_fields(existing)
        new = {**base, **fields}
        old_type = self.type_by_id(existing.type_id)
        new_type = self.type_by_id(int(new.get("type_id") or existing.type_id))
        if new_type.kind != existing.kind:
            raise ValidationError("Type can only change within the same kind.")

        # Old entity: keeps its forking fields, takes the non-forking ones.
        old = dict(base)
        for key in ("name", "notes", "category", "gnucash_account", "deposit_to"):
            if key in fields:
                old[key] = fields[key]
        # A type change that keeps the frequency doesn't fork (§4.0c: only
        # monthly <-> yearly does), so it applies everywhere, old entity too.
        if new_type.frequency == old_type.frequency:
            old["type_id"] = new_type.id
            old_type = new_type
        if (
            "pay_from" in fields
            and _kind_of_id(self, existing.pay_from) == "checking"
            and _kind_of_id(self, _int_or_none(fields["pay_from"])) == "checking"
        ):
            old["pay_from"] = fields["pay_from"]
        req_start = fields.get("start_month")
        if req_start and str(req_start) < selected_month:
            old["start_month"] = req_start
        old["end_month"] = month_before(selected_month)
        old["id"] = entity_id
        old_clean = self.validate_entity_fields(old, type_row=old_type)

        copy = dict(new)
        copy["start_month"] = selected_month
        copy["end_month"] = fields.get("end_month", existing.end_month)
        copy.pop("id", None)
        copy_clean = self.validate_entity_fields(copy, type_row=new_type)

        in_effect = self.amount_in_effect(entity_id, selected_month)
        edited = fields.get("amount")
        if edited in (None, ""):
            edited_cents = None
        elif isinstance(edited, int):
            edited_cents = edited
        else:
            edited_cents = parse_money(str(edited), allow_negative=False)

        try:
            assignments = ", ".join(f"{c} = ?" for c in old_clean)
            self.conn.execute(
                f"UPDATE entities SET {assignments} WHERE id = ?",
                [old_clean[c] for c in old_clean] + [entity_id],
            )
            if old_clean["start_month"] < existing.start_month:
                self._move_first_amount_back(entity_id, old_clean["start_month"])
            cols = list(copy_clean.keys())
            cur = self.conn.execute(
                f"INSERT INTO entities ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                [copy_clean[c] for c in cols],
            )
            copy_id = int(cur.lastrowid or 0)
            # Amounts: rows at/after the selected month move; otherwise copy
            # the amount in effect there. An edited amount wins at that month.
            self.conn.execute(
                """UPDATE amount_history SET entity_id = ?
                   WHERE entity_id = ? AND effective_month >= ?""",
                (copy_id, entity_id, selected_month),
            )
            has_row = self.conn.execute(
                "SELECT 1 FROM amount_history WHERE entity_id = ? AND effective_month = ?",
                (copy_id, selected_month),
            ).fetchone()
            if not has_row:
                self.set_amount(copy_id, selected_month, in_effect, always_write=True)
            if edited_cents is not None:
                self.set_amount(copy_id, selected_month, edited_cents, always_write=True)
            # Match rule: the save's rule if given, else the old one copied.
            self._save_rule(entity_id, fields, existing.kind, old_clean.get("gnucash_account"))
            rule = self.conn.execute(
                "SELECT description_contains, tolerance_pct, tolerance_abs FROM rules WHERE entity_id = ?",
                (entity_id,),
            ).fetchone()
            if rule is not None:
                self.conn.execute(
                    """INSERT INTO rules (entity_id, description_contains, tolerance_pct, tolerance_abs)
                       VALUES (?, ?, ?, ?)""",
                    (copy_id, rule[0], rule[1], rule[2]),
                )
            self.conn.execute(
                "UPDATE month_entries SET entity_id = ? WHERE entity_id = ? AND month >= ?",
                (copy_id, entity_id, selected_month),
            )
            if existing.kind == "expense":
                self._bill_status_follows_pay_from(copy_id, existing.pay_from, copy_clean["pay_from"])
            self.conn.execute(
                """UPDATE ignored SET entity_id = ?
                   WHERE entity_id = ? AND month >= ?
                     AND finding_type IN ('missing', 'amount_drift', 'stale')""",
                (copy_id, entity_id, selected_month),
            )
            self.conn.execute(
                """INSERT INTO ignored (finding_type, entity_id, description, book_account, month)
                   SELECT finding_type, ?, description, book_account, month FROM ignored
                   WHERE entity_id = ? AND finding_type = 'link_broken'""",
                (copy_id, entity_id),
            )
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        return self.entity(copy_id)

    def _move_first_amount_back(self, entity_id: int, new_start: str) -> None:
        earliest = self.conn.execute(
            """SELECT effective_month FROM amount_history
               WHERE entity_id = ? ORDER BY effective_month LIMIT 1""",
            (entity_id,),
        ).fetchone()
        if earliest is not None and earliest[0] > new_start:
            self.conn.execute(
                """UPDATE amount_history SET effective_month = ?
                   WHERE entity_id = ? AND effective_month = ?""",
                (new_start, entity_id, earliest[0]),
            )

    def fork_needed(self, entity_id: int, fields: dict[str, Any], selected_month: str) -> bool:
        """Should saving ``fields`` ask the past-months question (§4.0c)?"""
        existing = self.entity(entity_id)
        if existing.kind not in ("expense", "income"):
            return False
        if existing.start_month >= selected_month:
            return False
        new_start = fields.get("start_month") or existing.start_month
        if str(new_start) >= selected_month:
            return False
        new_end = fields.get("end_month", existing.end_month)
        if new_end and str(new_end) < selected_month:
            return False

        def changed(key: str) -> bool:
            if key not in fields:
                return False
            return _int_or_none(fields[key]) != getattr(existing, key)

        if existing.kind == "expense":
            if "pay_from" in fields:
                old_k = _kind_of_id(self, existing.pay_from)
                new_id = _int_or_none(fields["pay_from"])
                new_k = _kind_of_id(self, new_id)
                if new_id != existing.pay_from and "card" in (old_k, new_k):
                    return True
            if changed("due_day") or changed("due_month"):
                return True
        else:
            if changed("deposit_day") or changed("deposit_month"):
                return True
        if "type_id" in fields and fields["type_id"] not in (None, ""):
            new_type = self.type_by_id(int(fields["type_id"]))
            if new_type.frequency != existing.frequency:
                return True
        return False

    def snapshot_entity(self, entity_id: int) -> dict[str, Any]:
        ent = dict(
            self.conn.execute("SELECT * FROM entities WHERE id = ?", (entity_id,)).fetchone()
        )
        amounts = [
            dict(r)
            for r in self.conn.execute(
                "SELECT * FROM amount_history WHERE entity_id = ?", (entity_id,)
            )
        ]
        entries = [
            dict(r)
            for r in self.conn.execute(
                "SELECT * FROM month_entries WHERE entity_id = ?", (entity_id,)
            )
        ]
        rule = self.conn.execute(
            "SELECT * FROM rules WHERE entity_id = ?", (entity_id,)
        ).fetchone()
        ignored = [
            dict(r)
            for r in self.conn.execute(
                "SELECT rowid as rowid, * FROM ignored WHERE entity_id = ?",
                (entity_id,),
            )
        ]
        return {
            "entity": ent,
            "amount_history": amounts,
            "month_entries": entries,
            "rule": dict(rule) if rule else None,
            "ignored": ignored,
        }

    def restore_snapshot(self, snap: dict[str, Any]) -> None:
        ent = snap["entity"]
        cols = list(ent.keys())
        self.conn.execute("DELETE FROM entities WHERE id = ?", (ent["id"],))
        self.conn.execute(
            f"INSERT INTO entities ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
            [ent[c] for c in cols],
        )
        self.conn.execute("DELETE FROM amount_history WHERE entity_id = ?", (ent["id"],))
        for row in snap["amount_history"]:
            self.conn.execute(
                "INSERT INTO amount_history (entity_id, effective_month, amount) VALUES (?, ?, ?)",
                (row["entity_id"], row["effective_month"], row["amount"]),
            )
        self.conn.execute("DELETE FROM month_entries WHERE entity_id = ?", (ent["id"],))
        for row in snap["month_entries"]:
            self.conn.execute(
                "INSERT INTO month_entries (entity_id, month, paid, note) VALUES (?, ?, ?, ?)",
                (row["entity_id"], row["month"], row["paid"], row["note"]),
            )
        self.conn.execute("DELETE FROM rules WHERE entity_id = ?", (ent["id"],))
        if snap["rule"]:
            r = snap["rule"]
            self.conn.execute(
                """INSERT INTO rules (entity_id, description_contains, tolerance_pct, tolerance_abs)
                   VALUES (?, ?, ?, ?)""",
                (
                    r["entity_id"],
                    r["description_contains"],
                    r["tolerance_pct"],
                    r["tolerance_abs"],
                ),
            )
        self.conn.commit()

    def _save_rule(
        self,
        entity_id: int,
        fields: dict[str, Any],
        kind: str,
        gnucash_account: str | None,
    ) -> None:
        self._write_rule(entity_id, _rule_change(fields, kind, gnucash_account))

    def _write_rule(self, entity_id: int, change: Any) -> None:
        """Apply a change from ``_rule_change`` to ``entity_id``'s rule (no commit).

        entity_id: the entity whose rule changes.
        change: None (leave the rule), _DELETE_RULE, or a
            (description_contains, tolerance_pct, tolerance_abs) tuple to store.
        """
        if change is None:
            return
        if change is _DELETE_RULE:
            self.conn.execute("DELETE FROM rules WHERE entity_id = ?", (entity_id,))
            return
        self.conn.execute(
            """INSERT INTO rules (entity_id, description_contains, tolerance_pct, tolerance_abs)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(entity_id) DO UPDATE SET
                 description_contains = excluded.description_contains,
                 tolerance_pct = excluded.tolerance_pct,
                 tolerance_abs = excluded.tolerance_abs""",
            (entity_id, *change),
        )

    def overlaps_for(self, entity_id: int) -> list[Entity]:
        """Entities with the same trimmed, casefolded name that are **shown** in
        at least one month together with ``entity_id`` (§4.0c)."""
        me = self.entity(entity_id)
        folded = me.name.strip().casefold()
        return [
            other
            for other in self.entities()
            if other.id != me.id and other.name.strip().casefold() == folded and shown_together(me, other)
        ]


def shown_together(a: Entity, b: Entity) -> bool:
    """True if ``a`` and ``b`` are both shown in some common month.

    Showing is periodic by month-of-year once in range, so twelve consecutive
    months of the common range (or all of it, if shorter) decide it exactly.
    """
    from budgetbuddy.months import add_months

    start = max(a.start_month, b.start_month)
    end = min(a.end_month or "2999-12", b.end_month or "2999-12")
    month = start
    for _ in range(12):
        if month > end:
            return False
        if a.is_shown(month) and b.is_shown(month):
            return True
        if month >= "2999-12":
            return False
        month = add_months(month, 1)
    return False


def overlap_warning(store: Store, entity_id: int) -> str | None:
    """The save-time same-name overlap warning (§4.0c), or None."""
    others = store.overlaps_for(entity_id)
    if not others:
        return None
    me = store.entity(entity_id)
    names = ", ".join(f"{o.name} ({o.start_month}–{o.end_month or 'open'})" for o in others)
    return f"{me.name} is shown in the same months as {names}. Both rows are marked ⚠."


ENTITY_FIELD_NAMES = (
    "type_id", "name", "start_month", "end_month", "notes", "gnucash_account",
    "balance", "balance_as_of", "apr", "card_limit", "due_day", "due_month",
    "deposit_day", "deposit_month", "pay_from", "deposit_to", "category", "target_month",
)


def entity_fields(ent: Entity) -> dict[str, Any]:
    """Every stored field of ``ent`` as a fields dict for add/update/fork."""
    return {key: getattr(ent, key) for key in ENTITY_FIELD_NAMES}


_DELETE_RULE = object()  # _rule_change result: remove the entity's rule
_NO_AMOUNT_EDIT = object()  # _amount_edit result: leave amount history alone


def _cents(amount: Any) -> int:
    """Whole cents ≥ $0 from an entered amount (already-int values pass through)."""
    if isinstance(amount, int) and not isinstance(amount, bool):
        if amount < 0:
            raise ValidationError("Amount cannot be negative.")
        return amount
    cents = parse_money(str(amount), allow_negative=False)
    if cents is None:
        raise ValidationError("Enter an amount.")
    return cents


def _first_amount(kind: str, amount: Any) -> int | None:
    """The first amount_history value for a new entity (§4.0c).

    kind: the entity's kind (expense, income, loan or card).
    amount: the entered amount or payment; blank only allowed for a card.
    Returns cents, or None for a card on Auto; raises ValidationError.
    """
    if amount in (None, ""):
        if kind == "card":
            return None
        raise ValidationError("Payment is required." if kind == "loan" else "Amount is required.")
    return _cents(amount)


def _amount_edit(kind: str, fields: dict[str, Any]) -> Any:
    """The amount_history value an Edit save writes at the selected month.

    kind: the entity's kind (expense, income, loan or card).
    fields: the save's fields ("amount", and "reset_to_auto" for a card).
    Returns cents, None (card back to Auto), or _NO_AMOUNT_EDIT when a card's
    blank payment means "unchanged"; raises ValidationError.
    """
    amount = fields.get("amount")
    if kind == "card" and amount in (None, ""):
        return None if fields.get("reset_to_auto") else _NO_AMOUNT_EDIT
    if amount in (None, ""):
        raise ValidationError("Amount is required.")
    return _cents(amount)


def _rule_change(fields: dict[str, Any], kind: str, gnucash_account: str | None) -> Any:
    """Validate a save's match-rule fields (§4.0d Settings, §6.3).

    fields: the save's fields ("rule_text", "tolerance_pct_override",
        "tolerance_abs_override").
    kind: the entity's kind.
    gnucash_account: the entity's book link after the save.
    Returns None (no rule fields: leave the rule), _DELETE_RULE, or the
    (description_contains, tolerance_pct, tolerance_abs) tuple to store.
    """
    text = fields.get("rule_text")
    if text is None and "tolerance_pct_override" not in fields and "tolerance_abs_override" not in fields:
        return None
    if kind == "checking" and (
        (text or "").strip()
        or fields.get("tolerance_pct_override") not in (None, "")
        or fields.get("tolerance_abs_override") not in (None, "")
    ):
        raise ValidationError("Checking entities can't have a match rule.")
    trimmed = (text or "").strip()
    pct_raw = fields.get("tolerance_pct_override")
    abs_raw = fields.get("tolerance_abs_override")
    pct = None if pct_raw in (None, "") else parse_pct(str(pct_raw))
    abs_cents = None
    if abs_raw not in (None, ""):
        if isinstance(abs_raw, int):
            abs_cents = abs_raw
        else:
            abs_cents = parse_money(str(abs_raw), allow_negative=False)
    if not trimmed and pct is None and abs_cents is None:
        return _DELETE_RULE
    if not trimmed and (pct is not None or abs_cents is not None) and not gnucash_account:
        raise ValidationError("Set match text or remove the tolerance override first.")
    if not trimmed and not gnucash_account:
        raise ValidationError("Match text cannot be blank.")
    return (trimmed if trimmed else "", pct, abs_cents)


def _int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _kind_of_id(store: Store, entity_id: int | None) -> str | None:
    if entity_id is None:
        return None
    row = store.conn.execute(
        """SELECT t.kind FROM entities e JOIN entity_types t ON t.id = e.type_id
           WHERE e.id = ?""",
        (entity_id,),
    ).fetchone()
    return row[0] if row else None
