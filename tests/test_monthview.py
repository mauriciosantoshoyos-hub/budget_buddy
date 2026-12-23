import os
import tempfile
import unittest
from pathlib import Path

from budgetbuddy.db import create_new_db
from budgetbuddy.model import Store
from budgetbuddy.monthview import attach_kinds, build_month, section_key
from budgetbuddy.snapshot import load


class MonthViewTests(unittest.TestCase):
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

    def test_sections_and_totals(self):
        checking = self.store.add_entity(
            {
                "type_id": self._type("Checking Account").id,
                "name": "Main",
                "start_month": "2026-01",
                "balance": 50000,
                "balance_as_of": "2026-01",
            }
        )
        card = self.store.add_entity(
            {
                "type_id": self._type("Credit Card").id,
                "name": "Visa",
                "start_month": "2026-01",
                "balance": 10000,
                "balance_as_of": "2026-01",
                "apr": "12",
                "due_day": 15,
                "pay_from": checking.id,
            }
        )
        rent = self.store.add_entity(
            {
                "type_id": self._type("Monthly Expense").id,
                "name": "Rent",
                "start_month": "2026-01",
                "amount": 90000,
                "due_day": 1,
                "pay_from": checking.id,
            }
        )
        spotify = self.store.add_entity(
            {
                "type_id": self._type("Monthly Expense").id,
                "name": "Spotify",
                "start_month": "2026-01",
                "amount": 1200,
                "due_day": 5,
                "pay_from": card.id,
            }
        )
        self.store.add_entity(
            {
                "type_id": self._type("Monthly Income").id,
                "name": "Pay",
                "start_month": "2026-01",
                "amount": 200000,
                "deposit_day": 1,
                "deposit_to": checking.id,
            }
        )
        data = build_month(load(self.store), "2026-01")
        self.assertEqual(section_key(attach_kinds(load(self.store), rent)), "spent_from_checking")
        self.assertEqual(section_key(attach_kinds(load(self.store), spotify)), "charged_to_cards")
        self.assertEqual(data.totals.income, 200000)
        self.assertEqual(data.totals.expenses, 91200)
        self.assertEqual(data.totals.due, 91200)
        self.assertEqual(data.totals.sections["charged_to_cards"], 1200)
        self.assertEqual(data.totals.left_over, 108800)
        visa_row = data.rows["credit_cards"][0]
        self.assertEqual(visa_row.amount_cents, 1200)

    def test_zero_bill_not_in_paid_due(self):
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
                "name": "Free",
                "start_month": "2026-01",
                "amount": 0,
                "due_day": 1,
                "pay_from": checking.id,
            }
        )
        data = build_month(load(self.store), "2026-01")
        self.assertEqual(data.rows["spent_from_checking"][0].status, "—")
        self.assertEqual(data.totals.due, 0)
        self.assertEqual(data.totals.expenses, 0)

    def test_fork(self):
        checking = self.store.add_entity(
            {
                "type_id": self._type("Checking Account").id,
                "name": "Main",
                "start_month": "2026-01",
                "balance": 1,
                "balance_as_of": "2026-01",
            }
        )
        rent = self.store.add_entity(
            {
                "type_id": self._type("Monthly Expense").id,
                "name": "Rent",
                "start_month": "2026-01",
                "amount": 90000,
                "due_day": 1,
                "pay_from": checking.id,
            }
        )
        copy = self.store.fork_entity(
            rent.id,
            "2026-03",
            {
                "type_id": rent.type_id,
                "name": "Rent",
                "start_month": "2026-03",
                "amount": 95000,
                "due_day": 2,
                "pay_from": checking.id,
            },
        )
        old = self.store.entity(rent.id)
        self.assertEqual(old.end_month, "2026-02")
        self.assertEqual(copy.start_month, "2026-03")
        self.assertEqual(self.store.amount_in_effect(rent.id, "2026-01"), 90000)
        self.assertEqual(self.store.amount_in_effect(copy.id, "2026-03"), 95000)
