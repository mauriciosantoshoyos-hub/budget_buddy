"""Model behaviour behind the Month tab and Edit dialog (synthetic data only)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

from budgetbuddy.bookpick import picker_choices
from budgetbuddy.db import create_new_db
from budgetbuddy.gnucash import Book
from budgetbuddy.model import Store
from budgetbuddy.undo import UndoStack

sys.path.insert(0, str(Path(__file__).parent))
from test_wizard import _make_book  # noqa: E402


class EditFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        old = {k: os.environ.get(k) for k in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME")}

        def restore():
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

        self.addCleanup(restore)
        for var, sub in (("XDG_DATA_HOME", "d"), ("XDG_CONFIG_HOME", "c"), ("XDG_STATE_HOME", "s")):
            os.environ[var] = str(Path(self.tmp.name) / sub)
        self.conn = create_new_db()
        self.addCleanup(self.conn.close)
        self.store = Store(self.conn)
        t = {x.name: x.id for x in self.store.types()}
        self.chk = self.store.add_entity(
            {"type_id": t["Checking Account"], "name": "Main Bank", "start_month": "2026-01",
             "balance": "1000", "balance_as_of": "2026-01", "gnucash_account": "bank"}
        )
        self.card = self.store.add_entity(
            {"type_id": t["Credit Card"], "name": "Amex", "start_month": "2026-01",
             "balance": "0", "balance_as_of": "2026-01", "apr": "20", "due_day": "5",
             "pay_from": self.chk.id}
        )
        self.rent = self.store.add_entity(
            {"type_id": t["Monthly Expense"], "name": "Rent", "start_month": "2026-01",
             "amount": "900", "due_day": "1", "pay_from": self.chk.id}
        )

    def _entry(self, eid, month):
        return self.conn.execute(
            "SELECT paid, note FROM month_entries WHERE entity_id = ? AND month = ?", (eid, month)
        ).fetchone()

    def test_notes_keep_status_and_save_both(self):
        self.store.save_notes(self.rent.id, "2026-03", "conf #12  ", "landlord\n")
        row = self._entry(self.rent.id, "2026-03")
        self.assertEqual((row["paid"], row["note"]), (0, "conf #12"))
        self.assertEqual(self.store.entity(self.rent.id).notes, "landlord")
        self.store.toggle_paid(self.rent.id, "2026-03")
        self.store.save_notes(self.rent.id, "2026-03", "", "")
        row = self._entry(self.rent.id, "2026-03")
        self.assertEqual((row["paid"], row["note"]), (1, None))
        self.assertIsNone(self.store.entity(self.rent.id).notes)

    def test_toggle_paid_flips_and_rejects_non_bills(self):
        self.assertTrue(self.store.toggle_paid(self.rent.id, "2026-02"))
        self.assertEqual(self._entry(self.rent.id, "2026-02")["paid"], 1)
        self.assertTrue(self.store.toggle_paid(self.rent.id, "2026-02"))
        self.assertEqual(self._entry(self.rent.id, "2026-02")["paid"], 0)
        self.assertFalse(self.store.toggle_paid(self.chk.id, "2026-02"))
        self.assertFalse(self.store.toggle_paid(self.rent.id, "2025-12"))

    def test_card_payment_blank_resets_to_auto(self):
        self.store.update_entity(self.card.id, {"amount": "250"}, selected_month="2026-03")
        self.assertEqual(self.store.amount_in_effect(self.card.id, "2026-04"), 25000)
        self.store.update_entity(self.card.id, {"amount": None, "reset_to_auto": True}, selected_month="2026-05")
        self.assertIsNone(self.store.amount_in_effect(self.card.id, "2026-05"))
        self.assertEqual(self.store.amount_in_effect(self.card.id, "2026-04"), 25000)

    def test_undo_action_restores_exactly(self):
        undo = UndoStack()
        with undo.action(self.conn):
            self.store.toggle_paid(self.rent.id, "2026-02")
            self.store.save_notes(self.rent.id, "2026-02", "x", "y")
        with undo.action(self.conn):
            pass  # no change: no step
        self.assertTrue(undo.undo())
        self.assertIsNone(self._entry(self.rent.id, "2026-02"))
        self.assertIsNone(self.store.entity(self.rent.id).notes)
        self.assertFalse(undo.undo())

    def test_picker_choices(self):
        path = Path(self.tmp.name) / "book.gnucash"
        _make_book(path)
        book = Book(path)
        self.addCleanup(book.close)
        # Checking 'bank' is taken by Main Bank, so a new checking entity can't pick it.
        guids = [g for g, _ in picker_choices(self.store, book, "checking", None, None)]
        self.assertEqual(guids, [None])
        # Main Bank itself sees its current link.
        labels = dict(picker_choices(self.store, book, "checking", "bank", self.chk.id))
        self.assertIn("bank", labels)
        # Expense: only EXPENSE accounts; ineligible current link is labelled.
        ch = picker_choices(self.store, book, "expense", "cc", self.rent.id)
        self.assertEqual(ch[0], (None, "None"))
        self.assertTrue(ch[1][1].endswith("(not eligible)"))
        self.assertIn("exp", [g for g, _ in ch])
        ch = picker_choices(self.store, book, "expense", "gone", self.rent.id)
        self.assertEqual(ch[1], ("gone", "gone (not in book)"))


if __name__ == "__main__":
    unittest.main()
