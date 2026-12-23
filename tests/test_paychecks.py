import os
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path

from budgetbuddy.db import create_new_db
from budgetbuddy.errors import ValidationError
from budgetbuddy.model import Store
from budgetbuddy.monthview import build_month
from budgetbuddy.paychecks import (
    apply_plan,
    base_name,
    can_calculate,
    days_by_month,
    defaults,
    describe,
    segments,
)
from budgetbuddy.projection import simulate
from budgetbuddy.snapshot import load


class DaysTests(unittest.TestCase):
    def test_every_15_days_crosses_months(self):
        days = days_by_month(date(2027, 1, 1), "2027-03")
        self.assertEqual(days, {"2027-01": (1, 16, 31), "2027-02": (15,), "2027-03": (2, 17)})
        self.assertEqual(sum(map(len, days_by_month(date(2027, 1, 1), "2027-12").values())), 25)
        self.assertEqual(days_by_month(date(2027, 1, 1), "2027-01", every=14)["2027-01"], (1, 15, 29))
        with self.assertRaises(ValidationError):
            days_by_month(date(2027, 1, 1), "2026-12")


class RowsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for key in ("DATA", "CONFIG", "STATE"):
            os.environ[f"XDG_{key}_HOME"] = str(Path(self.tmp.name) / key)
        self.conn = create_new_db()
        self.addCleanup(self.conn.close)
        self.store = Store(self.conn)
        self.tid = {t.name: t.id for t in self.store.types()}
        self.checking = self.store.add_entity(
            {"type_id": self.tid["Checking Account"], "name": "Checking", "start_month": "2026-06",
             "balance": "100", "balance_as_of": "2026-06"}
        )
        self.pay = self.store.add_entity(
            {"type_id": self.tid["Monthly Income"], "name": "Paycheck", "start_month": "2026-06",
             "amount": "1000", "deposit_day": 1, "deposit_to": self.checking.id, "category": "Salary"}
        )

    def plan(self, **kw):
        return replace(defaults(self.store, self.store.entity(self.pay.id), "2027-01"), **kw)

    def rows(self, month):
        data = build_month(load(self.store), month)
        return [(r.entity.name, r.day, r.amount_cents) for r in data.rows["income"]]

    def test_rows_follow_the_paychecks_month_by_month(self):
        p = self.plan()
        self.assertEqual((p.first, p.amount, p.every, p.final), (date(2027, 1, 1), 100000, 15, "2027-12"))
        apply_plan(self.store, p)
        self.assertEqual(self.rows("2027-01"),
                         [("Paycheck", 1, 100000), ("Paycheck 2", 16, 100000), ("Paycheck 3", 31, 100000)])
        self.assertEqual(self.rows("2027-02"), [("Paycheck", 15, 100000)])
        self.assertEqual(self.rows("2027-03"), [("Paycheck", 2, 100000), ("Paycheck 2", 17, 100000)])
        self.assertEqual(self.rows("2026-12"), [("Paycheck", 1, 100000)])  # before: untouched
        # After the final month the rows carry on with its days (Dec 12, 27).
        self.assertEqual(self.rows("2028-03"), [("Paycheck", 12, 100000), ("Paycheck 2", 27, 100000)])
        segs = segments(self.store, "Paycheck")
        self.assertEqual(segs[0].id, self.pay.id)
        self.assertEqual(segs[0].end_month, "2026-12")
        self.assertIsNone(segs[-1].end_month)
        self.assertTrue(all(s.category == "Salary" and s.deposit_to == self.checking.id for s in segs))
        self.assertEqual(self.store.overlaps_for(segs[-1].id), [])

    def test_retrigger_rebuilds_from_first_month_and_keeps_notes(self):
        apply_plan(self.store, self.plan())
        p2 = next(s for s in segments(self.store, "Paycheck 2") if s.is_in_range("2027-03"))
        self.store.save_notes(p2.id, "2027-03", "late", "")
        again = defaults(self.store, self.store.entity(p2.id), "2027-03")
        self.assertEqual(again.base, "Paycheck")
        self.assertEqual((again.first, again.final), (date(2027, 3, 2), "2028-02"))
        self.assertIn("rebuilt from 2027-03", describe(self.store, again))
        apply_plan(self.store, replace(again, amount=110000, final="2027-12"))
        self.assertEqual(self.rows("2027-02"), [("Paycheck", 15, 100000)])  # kept
        self.assertEqual(self.rows("2027-03"), [("Paycheck", 2, 110000), ("Paycheck 2", 17, 110000)])
        p2 = next(s for s in segments(self.store, "Paycheck 2") if s.is_in_range("2027-03"))
        note = self.conn.execute("SELECT note FROM month_entries WHERE entity_id = ? AND month = '2027-03'",
                                 (p2.id,)).fetchone()
        self.assertEqual(note[0], "late")

    def test_fewer_slots_end_old_extra_rows(self):
        apply_plan(self.store, self.plan())
        apply_plan(self.store, self.plan(first=date(2027, 1, 10), every=30))  # one a month
        self.assertEqual(self.rows("2027-01"), [("Paycheck", 10, 100000)])
        self.assertEqual(self.rows("2027-07"), [("Paycheck", 9, 100000)])

    def test_projection_deposits_each_paycheck(self):
        apply_plan(self.store, self.plan())
        jan = next(m for m in simulate(load(self.store), "2027-01", 2).months if m.month == "2027-01")
        self.assertEqual(jan.income, 300000)

    def test_bad_input_changes_nothing(self):
        before = [(e.id, e.end_month) for e in self.store.entities()]
        for kw in ({"amount": 0}, {"every": 0}, {"final": "2026-01"}):
            with self.assertRaises(ValidationError):
                apply_plan(self.store, self.plan(**kw))
        self.conn.execute("UPDATE entities SET end_month = '2027-01' WHERE id = ?", (self.checking.id,))
        self.conn.commit()
        with self.assertRaises(ValidationError):  # Checking ends: later rows can't deposit to it
            apply_plan(self.store, self.plan())
        self.assertEqual([(e.id, e.end_month) for e in self.store.entities()],
                         [(i, "2027-01" if i == self.checking.id else end) for i, end in before])

    def test_base_name_and_can_calculate(self):
        two = self.store.add_entity(
            {"type_id": self.tid["Monthly Income"], "name": "Paycheck 2", "start_month": "2026-06",
             "amount": "1000", "deposit_day": 15, "deposit_to": self.checking.id}
        )
        self.assertEqual(base_name(self.store, self.store.entity(two.id)), "Paycheck")
        self.assertTrue(can_calculate(self.store.entity(self.pay.id)))
        self.assertFalse(can_calculate(self.store.entity(self.checking.id)))
        bonus = self.store.add_entity(
            {"type_id": self.tid["Yearly Income"], "name": "Bonus", "start_month": "2027-01", "amount": "5",
             "deposit_day": 1, "deposit_month": 3, "deposit_to": self.checking.id}
        )
        self.assertFalse(can_calculate(self.store.entity(bonus.id)))


if __name__ == "__main__":
    unittest.main()
