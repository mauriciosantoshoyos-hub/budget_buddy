import os
import tempfile
import unittest
from pathlib import Path

from budgetbuddy.db import create_new_db
from budgetbuddy.model import Store
from budgetbuddy.projection import simulate


class ProjectionTests(unittest.TestCase):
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

    def test_income_before_bill_avoids_false_overdraft(self):
        checking = self.store.add_entity(
            {
                "type_id": self._type("Checking Account").id,
                "name": "Main",
                "start_month": "2026-01",
                "balance": 0,
                "balance_as_of": "2026-01",
            }
        )
        self.store.add_entity(
            {
                "type_id": self._type("Monthly Income").id,
                "name": "Pay",
                "start_month": "2026-01",
                "amount": 10000,
                "deposit_day": 1,
                "deposit_to": checking.id,
            }
        )
        self.store.add_entity(
            {
                "type_id": self._type("Monthly Expense").id,
                "name": "Bill",
                "start_month": "2026-01",
                "amount": 10000,
                "due_day": 1,
                "pay_from": checking.id,
            }
        )
        sim = simulate(self.store, "2026-01", 1)
        self.assertFalse(any(w.kind == "overdraft" for w in sim.warnings))
        last = sim.points[-1]
        self.assertEqual(last.checking[checking.id], 0)

    def test_loan_interest_12_percent(self):
        checking = self.store.add_entity(
            {
                "type_id": self._type("Checking Account").id,
                "name": "Main",
                "start_month": "2026-01",
                "balance": 100000,
                "balance_as_of": "2026-01",
            }
        )
        loan = self.store.add_entity(
            {
                "type_id": self._type("Loan").id,
                "name": "Car",
                "start_month": "2026-01",
                "balance": 100000,
                "balance_as_of": "2026-01",
                "apr": "12",
                "due_day": 1,
                "pay_from": checking.id,
                "amount": 0,
            }
        )
        sim = simulate(self.store, "2026-01", 1)
        day1 = next(p for p in sim.points if p.day == 1)
        self.assertEqual(day1.debts[loan.id], 101000)

    def test_horizon_length(self):
        self.store.add_entity(
            {
                "type_id": self._type("Checking Account").id,
                "name": "Main",
                "start_month": "2026-01",
                "balance": 1,
                "balance_as_of": "2026-01",
            }
        )
        sim = simulate(self.store, "2026-01", 3)
        months = {p.month for p in sim.points}
        self.assertEqual(months, {"2026-01", "2026-02", "2026-03"})
