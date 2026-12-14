import os
import tempfile
import unittest
from pathlib import Path

from budgetbuddy.db import create_new_db
from budgetbuddy.model import Store


class ForkAndEditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for var, sub in (("XDG_DATA_HOME", "d"), ("XDG_CONFIG_HOME", "c"), ("XDG_STATE_HOME", "s")):
            os.environ[var] = str(Path(self.tmp.name) / sub)
        self.conn = create_new_db()
        self.addCleanup(self.conn.close)
        self.store = Store(self.conn)
        t = {x.name: x.id for x in self.store.types()}
        self.t = t
        self.chk = self.store.add_entity(
            {"type_id": t["Checking Account"], "name": "Main Bank", "start_month": "2026-01",
             "balance": "1000", "balance_as_of": "2026-01"}
        )
        self.card = self.store.add_entity(
            {"type_id": t["Credit Card"], "name": "Amex", "start_month": "2026-01",
             "balance": "0", "balance_as_of": "2026-01", "apr": "20", "due_day": "5",
             "pay_from": self.chk.id}
        )
        self.rent = self.store.add_entity(
            {"type_id": t["Monthly Expense"], "name": "Rent", "start_month": "2026-01",
             "amount": "900", "due_day": "1", "pay_from": self.chk.id, "notes": "landlord",
             "rule_text": "RENT", "gnucash_account": "abc"}
        )
        self.store.set_amount(self.rent.id, "2026-05", 95000)
        for month, paid in (("2026-02", 1), ("2026-04", 0)):
            self.conn.execute(
                "INSERT INTO month_entries (entity_id, month, paid, note) VALUES (?, ?, ?, ?)",
                (self.rent.id, month, paid, f"n{month}"),
            )
        self.conn.execute(
            "INSERT INTO ignored (finding_type, entity_id, month) VALUES ('missing', ?, '2026-04')",
            (self.rent.id,),
        )
        self.conn.execute(
            "INSERT INTO ignored (finding_type, entity_id, month) VALUES ('missing', ?, '2026-02')",
            (self.rent.id,),
        )
        self.conn.commit()

    def test_partial_update_keeps_notes_link_and_rule(self):
        self.store.update_entity(self.rent.id, {"name": "Rent!"}, selected_month="2026-03")
        ent = self.store.entity(self.rent.id)
        self.assertEqual(ent.name, "Rent!")
        self.assertEqual(ent.notes, "landlord")
        self.assertEqual(ent.gnucash_account, "abc")
        rule = self.conn.execute("SELECT description_contains FROM rules WHERE entity_id=?", (self.rent.id,)).fetchone()
        self.assertEqual(rule[0], "RENT")

    def test_fork_needed(self):
        s = self.store
        self.assertTrue(s.fork_needed(self.rent.id, {"due_day": "3"}, "2026-04"))
        self.assertFalse(s.fork_needed(self.rent.id, {"due_day": "1"}, "2026-04"))
        self.assertFalse(s.fork_needed(self.rent.id, {"name": "X"}, "2026-04"))
        self.assertTrue(s.fork_needed(self.rent.id, {"pay_from": self.card.id}, "2026-04"))
        self.assertFalse(s.fork_needed(self.rent.id, {"due_day": "3"}, "2026-01"))
        self.assertFalse(s.fork_needed(self.rent.id, {"due_day": "3", "start_month": "2026-04"}, "2026-04"))
        self.assertFalse(s.fork_needed(self.rent.id, {"due_day": "3", "end_month": "2026-03"}, "2026-04"))
        self.assertFalse(s.fork_needed(self.card.id, {"due_day": "9"}, "2026-04"))

    def test_fork_moves_amounts_entries_ignores(self):
        copy = self.store.fork_entity(
            self.rent.id, "2026-04", {"due_day": "3", "pay_from": self.card.id, "name": "Rent 2"}
        )
        old = self.store.entity(self.rent.id)
        self.assertEqual(old.end_month, "2026-03")
        self.assertEqual(old.due_day, 1)
        self.assertEqual(old.pay_from, self.chk.id)
        self.assertEqual(old.name, "Rent 2")  # non-forking field applies to both
        self.assertEqual(copy.start_month, "2026-04")
        self.assertEqual(copy.due_day, 3)
        self.assertEqual(copy.notes, "landlord")
        self.assertEqual(copy.gnucash_account, "abc")
        self.assertEqual(self.store.amount_in_effect(copy.id, "2026-04"), 90000)
        self.assertEqual(self.store.amount_in_effect(copy.id, "2026-05"), 95000)
        self.assertEqual(self.store.amount_in_effect(self.rent.id, "2026-03"), 90000)
        rows = self.conn.execute("SELECT entity_id, month, paid FROM month_entries ORDER BY month").fetchall()
        self.assertEqual([tuple(r) for r in rows], [(self.rent.id, "2026-02", 1), (copy.id, "2026-04", None)])
        ign = self.conn.execute("SELECT entity_id, month FROM ignored ORDER BY month").fetchall()
        self.assertEqual([tuple(r) for r in ign], [(self.rent.id, "2026-02"), (copy.id, "2026-04")])
        rule = self.conn.execute("SELECT description_contains FROM rules WHERE entity_id=?", (copy.id,)).fetchone()
        self.assertEqual(rule[0], "RENT")

    def test_fork_with_edited_amount(self):
        copy = self.store.fork_entity(self.rent.id, "2026-05", {"due_day": "2", "amount": "1000"})
        self.assertEqual(self.store.amount_in_effect(copy.id, "2026-05"), 100000)
        self.assertEqual(self.store.amount_in_effect(self.rent.id, "2026-04"), 90000)

    def test_in_place_pay_from_to_card_clears_status(self):
        self.store.update_entity(self.rent.id, {"pay_from": self.card.id}, selected_month="2026-01")
        paid = [r[0] for r in self.conn.execute("SELECT paid FROM month_entries WHERE entity_id=?", (self.rent.id,))]
        self.assertEqual(paid, [None, None])
        self.store.update_entity(self.rent.id, {"pay_from": self.chk.id}, selected_month="2026-01")
        paid = [r[0] for r in self.conn.execute("SELECT paid FROM month_entries WHERE entity_id=?", (self.rent.id,))]
        self.assertEqual(paid, [0, 0])


if __name__ == "__main__":
    unittest.main()
