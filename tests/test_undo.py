import os
import tempfile
import unittest

from budgetbuddy.db import create_new_db
from budgetbuddy.model import Store
from budgetbuddy.undo import UNDO_LIMIT, UndoStack


class UndoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["XDG_DATA_HOME"] = self.tmp.name
        os.environ["XDG_CONFIG_HOME"] = self.tmp.name
        os.environ["XDG_STATE_HOME"] = self.tmp.name
        self.conn = create_new_db()
        self.store = Store(self.conn)
        self.chk_type = next(t.id for t in self.store.types() if t.kind == "checking")
        self.exp_type = next(
            t.id for t in self.store.types() if t.kind == "expense" and t.frequency == "monthly"
        )

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def _checking(self):
        return self.store.add_entity(
            {"type_id": self.chk_type, "name": "Main Bank", "start_month": "2026-01",
             "balance": "100", "balance_as_of": "2026-01"}
        )

    def test_action_restores_add(self):
        undo = UndoStack()
        with undo.action(self.conn):
            self._checking()
        self.assertEqual(len(self.store.entities()), 1)
        self.assertTrue(undo.undo())
        self.assertEqual(self.store.entities(), [])

    def test_delete_restores_everything(self):
        chk = self._checking()
        exp = self.store.add_entity(
            {"type_id": self.exp_type, "name": "Rent", "start_month": "2026-01",
             "amount": "900", "due_day": "1", "pay_from": chk.id, "rule_text": "RENT"}
        )
        self.conn.execute(
            "INSERT INTO month_entries (entity_id, month, paid, note) VALUES (?, '2026-02', 1, 'conf 12')",
            (exp.id,),
        )
        self.conn.commit()
        undo = UndoStack()
        with undo.action(self.conn):
            self.store.delete_entity(exp.id)
        undo.undo()
        back = self.store.entity(exp.id)
        self.assertEqual(back.name, "Rent")
        self.assertEqual(self.store.amount_in_effect(exp.id, "2026-03"), 90000)
        row = self.conn.execute("SELECT note FROM month_entries WHERE entity_id=?", (exp.id,)).fetchone()
        self.assertEqual(row[0], "conf 12")
        rule = self.conn.execute("SELECT description_contains FROM rules WHERE entity_id=?", (exp.id,)).fetchone()
        self.assertEqual(rule[0], "RENT")

    def test_no_change_pushes_nothing(self):
        undo = UndoStack()
        with undo.action(self.conn):
            pass
        self.assertFalse(undo.can_undo())

    def test_exception_rolls_back_and_pushes_nothing(self):
        undo = UndoStack()
        with self.assertRaises(RuntimeError):
            with undo.action(self.conn):
                self._checking()
                raise RuntimeError("boom")
        self.assertEqual(self.store.entities(), [])
        self.assertFalse(undo.can_undo())

    def test_limit(self):
        undo = UndoStack()
        for _ in range(UNDO_LIMIT + 5):
            undo.push(lambda: None)
        count = 0
        while undo.undo():
            count += 1
        self.assertEqual(count, UNDO_LIMIT)


if __name__ == "__main__":
    unittest.main()
