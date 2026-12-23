import dataclasses
import os
import tempfile
import unittest
from pathlib import Path

from budgetbuddy import whatif
from budgetbuddy.db import create_new_db
from budgetbuddy.errors import ValidationError
from budgetbuddy.model import Store
from budgetbuddy.projection import simulate
from budgetbuddy.snapshot import load


class WhatIfTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for k in ("DATA", "CONFIG", "STATE"):
            os.environ[f"XDG_{k}_HOME"] = str(Path(self.tmp.name) / k.lower())
        self.conn = create_new_db()
        self.addCleanup(self.conn.close)
        self.store = Store(self.conn)
        self.chk = self.add("Checking Account", "Main", balance=100000, balance_as_of="2026-01")

    def add(self, type_name, name, start="2026-01", **f):
        t = next(t for t in self.store.types() if t.name == type_name)
        return self.store.add_entity({"type_id": t.id, "name": name, "start_month": start, **f})

    def bill(self, name="Rent", start="2026-01", amount=50000, **f):
        return self.add("Monthly Expense", name, start, amount=amount, due_day=1, pay_from=self.chk.id, **f)

    def row(self, rows, eid, field="amount"):
        return next(r for r in rows if r.entity_id == eid and r.field == field)

    def test_lists_yearly_items_and_accounts_shown_in_horizon(self):
        y = self.add("Yearly Expense", "Tax", amount=1000, due_day=1, due_month=6, pay_from=self.chk.id)
        gone = self.add("Checking Account", "Old", start="2025-01", end_month="2025-12", balance=0, balance_as_of="2025-01")
        later = self.add("Checking Account", "Later", start="2027-06", balance=0, balance_as_of="2027-06")
        card = self.add("Credit Card", "Visa", balance=500, balance_as_of="2026-01", apr="20", due_day=3, pay_from=self.chk.id)
        rows = whatif.rows(load(self.store), "2026-01", 12)
        ids = {(r.entity_id, r.field) for r in rows}
        self.assertIn((y.id, "amount"), ids)
        self.assertIn((card.id, "balance"), ids)
        self.assertIn((card.id, "amount"), ids)
        self.assertNotIn((gone.id, "balance"), ids)
        self.assertNotIn((later.id, "balance"), ids)

    def test_row_shows_amount_at_max_start_and_notes_later_row(self):
        b = self.bill(start="2026-03")
        self.store.set_amount(b.id, "2026-06", 70000)
        self.conn.commit()
        r = self.row(whatif.rows(load(self.store), "2026-01", 12), b.id)
        self.assertEqual((r.effective, r.value), ("2026-03", 50000))
        self.assertEqual(r.note, "a later change from 2026-06 still applies")

    def test_preview_equals_applied_result_and_later_row_wins(self):
        b = self.bill()
        self.store.set_amount(b.id, "2026-04", 70000)
        self.conn.commit()
        r = self.row(whatif.rows(load(self.store), "2026-02", 6), b.id)
        edits = {(b.id, "amount"): (r, 10000)}
        scratch, typed = whatif.scratch(load(self.store), edits)
        preview = simulate(scratch, "2026-02", 6, payoff=False, typed=typed)
        baseline = simulate(load(self.store), "2026-02", 6, payoff=False)
        self.assertNotEqual(preview.points[-1].checking, baseline.points[-1].checking)
        self.assertEqual(self.store.amount_in_effect(b.id, "2026-02"), 50000)  # nothing saved yet
        whatif.apply(self.store, edits)
        self.assertEqual(self.store.amount_in_effect(b.id, "2026-02"), 10000)
        self.assertEqual(self.store.amount_in_effect(b.id, "2026-04"), 70000)
        self.assertEqual(self.store.amount_in_effect(b.id, "2026-01"), 50000)
        after = simulate(load(self.store), "2026-02", 6, payoff=False)
        self.assertEqual(
            [(p.date, p.checking) for p in preview.points], [(p.date, p.checking) for p in after.points]
        )

    def test_balance_apply_sets_balance_as_of(self):
        c = self.add("Checking Account", "Late", start="2026-05", balance=0, balance_as_of="2026-05")
        r = self.row(whatif.rows(load(self.store), "2026-02", 6), c.id, "balance")
        whatif.apply(self.store, {(c.id, "balance"): (r, -2500)})
        e = self.store.entity(c.id)
        self.assertEqual((e.balance, e.balance_as_of), (-2500, "2026-05"))

    def test_cell_validation(self):
        b = self.bill()
        card = self.add("Credit Card", "Visa", balance=0, balance_as_of="2026-01", apr="20", due_day=3, pay_from=self.chk.id)
        rows = whatif.rows(load(self.store), "2026-01", 3)
        with self.assertRaisesRegex(ValidationError, "negative"):
            whatif.parse_cell(self.row(rows, b.id), "-5")
        with self.assertRaises(ValidationError):
            whatif.parse_cell(self.row(rows, b.id), "")
        self.assertIsNone(whatif.parse_cell(self.row(rows, card.id), ""))
        self.assertEqual(whatif.parse_cell(self.row(rows, self.chk.id, "balance"), "-$1,000.50"), -100050)

    def test_card_blank_means_auto_from_effective_month(self):
        card = self.add("Credit Card", "Visa", balance=0, balance_as_of="2026-01", apr="0", due_day=3,
                        pay_from=self.chk.id, amount=9999)
        r = self.row(whatif.rows(load(self.store), "2026-02", 3), card.id)
        whatif.apply(self.store, {(card.id, "amount"): (r, None)})
        self.assertIsNone(self.store.amount_in_effect(card.id, "2026-02"))
        self.assertEqual(self.store.amount_in_effect(card.id, "2026-01"), 9999)


    def test_apply_clears_passed_target_month_and_says_so(self):
        loan = self.add("Loan", "Car", balance=100000, balance_as_of="2026-01", apr="0", due_day=5,
                        pay_from=self.chk.id, amount=10000, target_month="2026-03")
        r = self.row(whatif.rows(load(self.store), "2026-05", 6), loan.id, "balance")
        told = whatif.apply(self.store, {(loan.id, "balance"): (r, 50000)})
        e = self.store.entity(loan.id)
        self.assertEqual((e.balance, e.balance_as_of, e.target_month), (50000, "2026-05", None))
        self.assertEqual(len(told), 1)
        self.assertIn("2026-03", told[0])

    def test_apply_failure_midway_leaves_database_unchanged(self):
        b = self.bill()
        r = self.row(whatif.rows(load(self.store), "2026-02", 3), b.id)
        bad = self.row(whatif.rows(load(self.store), "2026-02", 3), self.chk.id, "balance")
        bad = dataclasses.replace(bad, entity_id=999999)
        with self.assertRaises(ValidationError):
            whatif.apply(self.store, {(b.id, "amount"): (r, 1), (999999, "balance"): (bad, 5)})
        self.assertEqual(self.store.amount_in_effect(b.id, "2026-02"), 50000)

    def test_unchanged_amount_writes_no_row(self):
        b = self.bill()
        r = self.row(whatif.rows(load(self.store), "2026-02", 3), b.id)
        before = self.conn.execute("SELECT COUNT(*) FROM amount_history").fetchone()[0]
        whatif.apply(self.store, {(b.id, "amount"): (r, 50000)})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM amount_history").fetchone()[0], before)

if __name__ == "__main__":
    unittest.main()
