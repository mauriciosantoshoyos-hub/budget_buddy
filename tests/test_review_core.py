"""Regression tests for the core-slice review fixes (db, import, prefs, money,
months, model, start-up)."""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

from budgetbuddy.db import (
    backup_path,
    backup_to,
    connect,
    create_new_db,
    dump_app_data,
    load_app_data_into,
    migrate,
    newest_good_backup,
    open_app_db,
    parse_export,
)
from budgetbuddy.errors import BudgetError, DatabaseDamagedError, ValidationError
from budgetbuddy.importdata import validated_dump
from budgetbuddy.model import Store
from budgetbuddy.money import parse_apr, parse_pct
from budgetbuddy.months import parse_month
from budgetbuddy.paths import data_dir, db_path
from budgetbuddy.prefs import (
    DEFAULT_HORIZON,
    DEFAULT_TEXT_SIZE,
    clamp_text_size,
    load_prefs,
)


def _xdg(test: unittest.TestCase) -> Path:
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    for k in ("DATA", "CONFIG", "STATE"):
        os.environ[f"XDG_{k}_HOME"] = str(Path(tmp.name) / k.lower())
    return Path(tmp.name)


class _StoreCase(unittest.TestCase):
    def setUp(self):
        _xdg(self)
        self.conn = create_new_db()
        self.addCleanup(self.conn.close)
        self.store = Store(self.conn)
        self.t = {x.name: x.id for x in self.store.types()}
        self.chk = self.store.add_entity(
            {"type_id": self.t["Checking Account"], "name": "Main Bank", "start_month": "2026-01",
             "balance": "1000", "balance_as_of": "2026-01"}
        )

    def _card(self):
        return self.store.add_entity(
            {"type_id": self.t["Credit Card"], "name": "Amex", "start_month": "2026-01",
             "balance": "0", "balance_as_of": "2026-01", "apr": "20", "due_day": "5",
             "pay_from": self.chk.id}
        )

    def _expense(self, pay_from, **extra):
        return self.store.add_entity(
            {"type_id": self.t["Monthly Expense"], "name": "Rent", "start_month": "2026-01",
             "amount": "900", "due_day": "1", "pay_from": pay_from, **extra}
        )


class LoadOrderTests(_StoreCase):
    def test_entity_pointing_at_higher_id_account_imports(self):
        # Expense id 2 paid from a checking account added later (id 3).
        rent = self._expense(self.chk.id)
        later = self.store.add_entity(
            {"type_id": self.t["Checking Account"], "name": "Later", "start_month": "2026-01",
             "balance": "5", "balance_as_of": "2026-01"}
        )
        self.conn.execute("UPDATE entities SET pay_from = ? WHERE id = ?", (later.id, rent.id))
        self.conn.commit()
        data = dump_app_data(self.conn)
        out = validated_dump(data)
        load_app_data_into(self.conn, out)
        self.conn.commit()
        self.assertEqual(self.store.entity(rent.id).pay_from, later.id)

    def test_dangling_reference_refused(self):
        data = dump_app_data(self.conn)
        data["entities"].append({**data["entities"][0], "id": 50, "name": "X"})
        data["amount_history"].append({"entity_id": 999, "effective_month": "2026-01", "amount": 1})
        with self.assertRaises(ValidationError):
            validated_dump(data)


class ImportValidationTests(_StoreCase):
    def test_card_charge_note_imports_and_paid_zero_refused(self):
        card = self._card()
        charge = self._expense(card.id)
        self.store.save_notes(charge.id, "2026-02", "a note", "")
        data = dump_app_data(self.conn)
        self.assertIsNone(data["month_entries"][0]["paid"])
        validated_dump(data)  # valid export loads
        data["month_entries"][0]["paid"] = 0
        with self.assertRaises(ValidationError):
            validated_dump(data)

    def _with_entity(self, **changes):
        rent = self._expense(self.chk.id)
        data = dump_app_data(self.conn)
        row = next(e for e in data["entities"] if e["id"] == rent.id)
        row.update(changes)
        return data

    def test_end_before_start_refused(self):
        with self.assertRaises(ValidationError):
            validated_dump(self._with_entity(end_month="2025-12"))

    def test_expense_without_pay_from_refused(self):
        with self.assertRaises(ValidationError):
            validated_dump(self._with_entity(pay_from=None))

    def test_pay_from_wrong_kind_refused(self):
        rent_id = self._expense(self.chk.id).id
        data = dump_app_data(self.conn)
        row = next(e for e in data["entities"] if e["id"] == rent_id)
        row["pay_from"] = rent_id  # an expense, not checking or card
        with self.assertRaises(ValidationError):
            validated_dump(data)

    def test_deposit_to_on_expense_refused(self):
        with self.assertRaises(ValidationError):
            validated_dump(self._with_entity(deposit_to=self.chk.id))

    def test_bad_month_entry_and_effective_month_refused(self):
        rent = self._expense(self.chk.id)
        data = dump_app_data(self.conn)
        data["month_entries"].append({"entity_id": rent.id, "month": "2026-13", "paid": 0, "note": None})
        with self.assertRaises(ValidationError):
            validated_dump(data)
        data = dump_app_data(self.conn)
        data["amount_history"].append({"entity_id": rent.id, "effective_month": "26-01", "amount": 5})
        with self.assertRaises(ValidationError):
            validated_dump(data)

    def test_ignored_rows_checked(self):
        rent = self._expense(self.chk.id)
        base = dump_app_data(self.conn)
        good = {"finding_type": "missing", "entity_id": rent.id, "description": None,
                "book_account": None, "month": "2026-02"}
        validated_dump({**base, "ignored": [good]})
        bad_rows = [
            {**good, "finding_type": "nope"},
            {**good, "book_account": "abc"},
            {**good, "month": "2026-2"},
            {"finding_type": "untracked", "entity_id": None, "description": "Rent ",
             "book_account": None, "month": None},
        ]
        for bad in bad_rows:
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                validated_dump({**base, "ignored": [bad]})
        with self.assertRaises(ValidationError):
            validated_dump({**base, "ignored": [good, dict(good)]})

    def test_malformed_export_gives_validation_error(self):
        base = dump_app_data(self.conn)
        no_settings = {k: v for k, v in base.items() if k != "settings"}
        cases = [
            no_settings,
            {**base, "settings": {"gnucash_book": ""}},
            {**base, "entities": ["not a row"]},
            {**base, "entities": {"a": 1}},
            {**base, "rules": [{"entity_id) VALUES (1); --": 1}]},
            {**base, "schema_version": "1"},
            [],
        ]
        for data in cases:
            with self.subTest(data=str(data)[:60]), self.assertRaises(ValidationError):
                validated_dump(data)

    def test_parse_export_bad_schema_version(self):
        with self.assertRaises(ValidationError):
            parse_export(json.dumps({"schema_version": None, "settings": {}}))


class EmptyDatabaseTests(unittest.TestCase):
    def setUp(self):
        _xdg(self)
        data_dir().mkdir(parents=True, exist_ok=True)

    def _good_backup(self):
        conn = create_new_db()
        Store(conn).add_type("FromBackup", "expense", "monthly")
        backup_to(conn, backup_path(1))
        conn.close()

    def test_tableless_database_not_rotated(self):
        self._good_backup()
        before = backup_path(1).read_bytes()
        db_path().unlink()
        conn = sqlite3.connect(db_path())
        conn.execute("CREATE TABLE other (x)")
        conn.commit()
        conn.close()
        with self.assertRaises(DatabaseDamagedError):
            open_app_db()
        self.assertEqual(backup_path(1).read_bytes(), before)
        self.assertFalse(backup_path(2).exists())

    def test_empty_backup_is_not_good(self):
        backup_path(1).parent.mkdir(parents=True, exist_ok=True)
        sqlite3.connect(backup_path(1)).close()  # zero-length
        conn = sqlite3.connect(backup_path(2))
        conn.execute("CREATE TABLE other (x)")
        conn.commit()
        conn.close()
        backup_path(3).write_bytes(b"not a database at all, just text" * 10)
        self.assertIsNone(newest_good_backup())

    def test_zero_length_file_is_first_run(self):
        db_path().touch()
        conn = open_app_db()
        self.addCleanup(conn.close)
        self.assertEqual(len(Store(conn).types()), 7)

    def test_absent_file_is_first_run(self):
        conn = open_app_db()
        self.addCleanup(conn.close)
        self.assertEqual(len(Store(conn).types()), 7)

    def test_migrate_refuses_schema_zero(self):
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        with self.assertRaises(BudgetError):
            migrate(conn)

    def test_readonly_connect_with_uri_characters_in_path(self):
        # "?" can't be in a Windows file name; "#" and "%" are URI syntax everywhere.
        target = data_dir() / ("we#ird 100%.db" if sys.platform == "win32" else "we#ird?100%.db")
        create_new_db(target).close()
        conn = connect(target, readonly=True)
        self.addCleanup(conn.close)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM entity_types").fetchone()[0], 7)


class StartupRestoreTests(unittest.TestCase):
    def setUp(self):
        _xdg(self)
        data_dir().mkdir(parents=True, exist_ok=True)
        conn = create_new_db()
        Store(conn).add_type("FromBackup", "expense", "monthly")
        backup_to(conn, backup_path(1))
        conn.close()
        self.backup_before = backup_path(1).read_bytes()
        db_path().write_bytes(b"garbage, not sqlite" * 100)

    def test_failing_database_offers_restore_and_overwrites(self):
        from budgetbuddy.__main__ import open_database

        asked = []
        conn = open_database(
            lambda: self.fail("wrong offer"), lambda m: self.fail(m),
            lambda m: asked.append(m) or True,
        )
        self.addCleanup(conn.close)
        self.assertEqual(len(asked), 1)
        self.assertIn("FromBackup", [t.name for t in Store(conn).types()])
        # Never rotated: the good backup is unchanged and nothing shifted.
        self.assertEqual(backup_path(1).read_bytes(), self.backup_before)
        self.assertFalse(backup_path(2).exists())

    def test_declined_restore_exits_without_writing(self):
        from budgetbuddy.__main__ import open_database

        before = db_path().read_bytes()
        with self.assertRaises(DatabaseDamagedError):
            open_database(lambda: True, lambda m: None, lambda m: False)
        self.assertEqual(db_path().read_bytes(), before)
        self.assertFalse(backup_path(2).exists())


class PrefsTests(unittest.TestCase):
    def test_non_finite_text_size_gets_default(self):
        for value in (float("inf"), float("nan"), "1e400", "nan", "-inf"):
            with self.subTest(value=value):
                self.assertEqual(clamp_text_size(value), DEFAULT_TEXT_SIZE)

    def test_infinity_in_file_and_float_horizon(self):
        tmp = _xdg(self)
        path = tmp / "prefs.json"
        path.write_text('{"text_size": Infinity, "horizon": 12.0}', encoding="utf-8")
        prefs = load_prefs(path)
        self.assertEqual(prefs["text_size"], DEFAULT_TEXT_SIZE)
        self.assertIs(type(prefs["horizon"]), int)
        path.write_text('{"horizon": 6.0}', encoding="utf-8")
        self.assertEqual(load_prefs(path)["horizon"], DEFAULT_HORIZON)
        path.write_text('{"horizon": 6}', encoding="utf-8")
        self.assertEqual(load_prefs(path)["horizon"], 6)


class PercentTests(unittest.TestCase):
    def test_non_finite_and_exponent_refused(self):
        for text in ("nan", "snan", "inf", "Infinity", "1e1", "-0", "+5", "1_0"):
            with self.subTest(text=text):
                with self.assertRaises(ValidationError):
                    parse_apr(text)
                with self.assertRaises(ValidationError):
                    parse_pct(text)

    def test_plain_values_still_parse(self):
        self.assertEqual(parse_apr("5.250%"), "5.250")
        self.assertEqual(parse_apr("10"), "10")
        self.assertEqual(parse_pct(" 7.5 "), "7.5")
        self.assertEqual(parse_pct(".5"), "0.5")


class MonthTests(unittest.TestCase):
    def test_non_ascii_digits_refused(self):
        with self.assertRaises(ValidationError):
            parse_month("٢٠٢٦-٠١")  # Arabic-Indic digits
        self.assertEqual(parse_month("2026-01"), "2026-01")


class AtomicEntitySaveTests(_StoreCase):
    def test_add_with_bad_amount_writes_nothing(self):
        count = self.conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
        with self.assertRaises(ValidationError):
            self._expense(self.chk.id, amount="abc")
        with self.assertRaises(ValidationError):
            self._expense(self.chk.id, rule_text="", tolerance_pct_override="5")
        self.conn.commit()  # a caller that commits must not keep a half entity
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0], count)

    def test_update_with_bad_amount_writes_nothing(self):
        rent = self._expense(self.chk.id)
        with self.assertRaises(ValidationError):
            self.store.update_entity(
                rent.id, {"name": "Changed", "amount": "-5"}, selected_month="2026-03"
            )
        self.conn.commit()
        self.assertEqual(self.store.entity(rent.id).name, "Rent")


class ForkTypeTests(_StoreCase):
    def test_same_frequency_type_change_applies_to_old_entity(self):
        other = self.store.add_type("Utilities", "expense", "monthly")
        card = self._card()
        rent = self._expense(self.chk.id)
        # pay_from to a card forks; the type change keeps monthly, so it doesn't.
        copy = self.store.fork_entity(
            rent.id, "2026-04", {"pay_from": card.id, "type_id": other.id}
        )
        self.assertEqual(self.store.entity(rent.id).type_id, other.id)
        self.assertEqual(copy.type_id, other.id)
        self.assertEqual(self.store.entity(rent.id).pay_from, self.chk.id)


if __name__ == "__main__":
    unittest.main()
