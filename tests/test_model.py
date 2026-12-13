import os
import tempfile
import unittest
from pathlib import Path

from budgetbuddy.db import create_new_db
from budgetbuddy.errors import ValidationError
from budgetbuddy.model import Store
from budgetbuddy.undo import UndoStack


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["XDG_DATA_HOME"] = str(Path(self.tmp.name) / "data")
        os.environ["XDG_CONFIG_HOME"] = str(Path(self.tmp.name) / "config")
        os.environ["XDG_STATE_HOME"] = str(Path(self.tmp.name) / "state")
        self.conn = create_new_db()
        self.store = Store(self.conn)

    def tearDown(self):
        self.conn.close()

    def _type(self, name):
        return next(t for t in self.store.types() if t.name == name)

    def test_default_types(self):
        names = [t.name for t in self.store.types()]
        self.assertEqual(
            names,
            [
                "Checking Account",
                "Loan",
                "Credit Card",
                "Monthly Expense",
                "Yearly Expense",
                "Monthly Income",
                "Yearly Income",
            ],
        )

    def test_type_name_unique_casefold(self):
        with self.assertRaises(ValidationError):
            self.store.add_type("checking account", "checking", None)

    def test_frequency_on_card_refused(self):
        with self.assertRaises(ValidationError):
            self.store.add_type("Visa", "card", "monthly")

    def test_expense_needs_frequency(self):
        with self.assertRaises(ValidationError):
            self.store.add_type("Fun", "expense", None)

    def test_cannot_remove_last_kind(self):
        tid = self._type("Loan").id
        with self.assertRaises(ValidationError):
            self.store.delete_type(tid)

    def test_rename_type(self):
        tid = self._type("Loan").id
        updated = self.store.update_type(tid, name="Car Loan")
        self.assertEqual(updated.name, "Car Loan")

    def test_add_checking_and_expense(self):
        checking = self.store.add_entity(
            {
                "type_id": self._type("Checking Account").id,
                "name": "Main",
                "start_month": "2026-01",
                "balance": "100.00",
                "balance_as_of": "2026-01",
            }
        )
        exp = self.store.add_entity(
            {
                "type_id": self._type("Monthly Expense").id,
                "name": "Rent",
                "start_month": "2026-01",
                "amount": "900.00",
                "due_day": 1,
                "pay_from": checking.id,
            }
        )
        self.assertEqual(self.store.amount_in_effect(exp.id, "2026-01"), 90000)
        self.assertEqual(self.store.amount_in_effect(exp.id, "2026-06"), 90000)

    def test_amount_history_keeps_past(self):
        checking = self.store.add_entity(
            {
                "type_id": self._type("Checking Account").id,
                "name": "Main",
                "start_month": "2026-01",
                "balance": 10000,
                "balance_as_of": "2026-01",
            }
        )
        exp = self.store.add_entity(
            {
                "type_id": self._type("Monthly Expense").id,
                "name": "Rent",
                "start_month": "2026-01",
                "amount": 90000,
                "due_day": 1,
                "pay_from": checking.id,
            }
        )
        self.store.update_entity(
            exp.id,
            {
                "type_id": exp.type_id,
                "name": "Rent",
                "start_month": "2026-01",
                "amount": 95000,
                "due_day": 1,
                "pay_from": checking.id,
            },
            selected_month="2026-03",
        )
        self.assertEqual(self.store.amount_in_effect(exp.id, "2026-01"), 90000)
        self.assertEqual(self.store.amount_in_effect(exp.id, "2026-02"), 90000)
        self.assertEqual(self.store.amount_in_effect(exp.id, "2026-03"), 95000)

    def test_unchanged_amount_writes_no_row(self):
        checking = self.store.add_entity(
            {
                "type_id": self._type("Checking Account").id,
                "name": "Main",
                "start_month": "2026-01",
                "balance": 1,
                "balance_as_of": "2026-01",
            }
        )
        exp = self.store.add_entity(
            {
                "type_id": self._type("Monthly Expense").id,
                "name": "Rent",
                "start_month": "2026-01",
                "amount": 100,
                "due_day": 1,
                "pay_from": checking.id,
            }
        )
        self.store.update_entity(
            exp.id,
            {
                "type_id": exp.type_id,
                "name": "Rent",
                "start_month": "2026-01",
                "amount": 100,
                "due_day": 1,
                "pay_from": checking.id,
            },
            selected_month="2026-03",
        )
        n = self.conn.execute(
            "SELECT COUNT(*) FROM amount_history WHERE entity_id = ?", (exp.id,)
        ).fetchone()[0]
        self.assertEqual(n, 1)

    def test_cannot_delete_checking_with_dependent(self):
        checking = self.store.add_entity(
            {
                "type_id": self._type("Checking Account").id,
                "name": "Main",
                "start_month": "2026-01",
                "balance": 1,
                "balance_as_of": "2026-01",
            }
        )
        self.store.add_entity(
            {
                "type_id": self._type("Monthly Expense").id,
                "name": "Rent",
                "start_month": "2026-01",
                "amount": 100,
                "due_day": 1,
                "pay_from": checking.id,
            }
        )
        with self.assertRaises(ValidationError):
            self.store.delete_entity(checking.id)

    def test_shown_yearly(self):
        checking = self.store.add_entity(
            {
                "type_id": self._type("Checking Account").id,
                "name": "Main",
                "start_month": "2026-01",
                "balance": 1,
                "balance_as_of": "2026-01",
            }
        )
        ins = self.store.add_entity(
            {
                "type_id": self._type("Yearly Expense").id,
                "name": "Insurance",
                "start_month": "2026-01",
                "amount": 20000,
                "due_day": 15,
                "due_month": 6,
                "pay_from": checking.id,
            }
        )
        self.assertFalse(ins.is_shown("2026-05"))
        self.assertTrue(ins.is_shown("2026-06"))

    def test_end_month(self):
        checking = self.store.add_entity(
            {
                "type_id": self._type("Checking Account").id,
                "name": "Main",
                "start_month": "2026-01",
                "end_month": "2026-03",
                "balance": 1,
                "balance_as_of": "2026-01",
            }
        )
        self.assertTrue(checking.is_in_range("2026-03"))
        self.assertFalse(checking.is_in_range("2026-04"))

    def test_whitespace_name_refused(self):
        with self.assertRaises(ValidationError):
            self.store.add_entity(
                {
                    "type_id": self._type("Checking Account").id,
                    "name": "   ",
                    "start_month": "2026-01",
                    "balance": 1,
                    "balance_as_of": "2026-01",
                }
            )

    def test_undo_delete(self):
        checking = self.store.add_entity(
            {
                "type_id": self._type("Checking Account").id,
                "name": "Main",
                "start_month": "2026-01",
                "balance": 1,
                "balance_as_of": "2026-01",
            }
        )
        snap = self.store.snapshot_entity(checking.id)
        stack = UndoStack()
        eid = checking.id
        self.store.delete_entity(eid)
        stack.push(lambda: self.store.restore_snapshot(snap))
        self.assertEqual(len(self.store.entities()), 0)
        stack.undo()
        self.assertEqual(self.store.entity(eid).name, "Main")

    def test_settings_limits(self):
        with self.assertRaises(ValidationError):
            self.store.update_settings(match_window_days=32)
        self.store.update_settings(match_window_days=0, stale_months=1)
        self.assertEqual(self.store.settings()["match_window_days"], 0)
