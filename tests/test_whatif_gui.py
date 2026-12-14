import contextlib
import os
import unittest

from tests.test_gui import _has_display


@unittest.skipUnless(_has_display(), "no display")
class WhatIfGuiTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        import tkinter as tk
        from pathlib import Path

        from budgetbuddy.db import InstanceLock, create_new_db
        from budgetbuddy.model import Store
        from budgetbuddy.prefs import default_prefs
        from budgetbuddy.ui.main import MainWindow

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for k in ("DATA", "CONFIG", "STATE"):
            os.environ[f"XDG_{k}_HOME"] = str(Path(self.tmp.name) / k.lower())
        self.conn = create_new_db()
        store = Store(self.conn)
        t = {x.name: x.id for x in store.types()}
        self.chk = store.add_entity({"type_id": t["Checking Account"], "name": "Main", "start_month": "2026-01",
                                     "balance": 100000, "balance_as_of": "2026-01"})
        self.bill = store.add_entity({"type_id": t["Monthly Expense"], "name": "Rent", "start_month": "2026-01",
                                      "amount": 50000, "due_day": 1, "pay_from": self.chk.id})
        self.lock = InstanceLock()
        self.lock.acquire()
        self.root = tk.Tk()
        prefs = default_prefs()
        prefs["last_viewed_month"] = "2026-01"
        self.win = MainWindow(self.root, self.conn, prefs, self.lock)
        self.root.update_idletasks()

    def tearDown(self):
        from tkinter import TclError

        with contextlib.suppress(TclError):
            self.win.close()
        with contextlib.suppress(TclError):
            self.root.destroy()

    def open(self):
        from budgetbuddy.ui.whatif_dialog import whatif_dialog

        dlg = whatif_dialog(self.win, "2026-02", 3, modal=False)
        self.root.update_idletasks()
        return dlg

    def edit(self, dlg, iid, text):
        dlg.tree.selection_set(iid)
        dlg.tree.event_generate("<<TreeviewSelect>>")
        self.root.update()
        dlg.var.set(text)
        return dlg.commit()

    def test_invalid_value_is_refused_and_preview_unchanged(self):
        dlg = self.open()
        self.assertFalse(self.edit(dlg, f"{self.bill.id}:amount", "-5"))
        self.assertIn("negative", dlg.err.cget("text"))
        self.assertEqual(dlg.edits, {})
        dlg.win.destroy()

    def test_preview_then_apply_is_one_undo_step(self):
        dlg = self.open()
        self.assertTrue(self.edit(dlg, f"{self.bill.id}:amount", "100"))
        self.assertEqual(self.win.store.amount_in_effect(self.bill.id, "2026-02"), 50000)  # scratch only
        self.assertIn("*", dlg.tree.item(f"{self.bill.id}:amount", "values")[1])
        dlg.apply()
        self.assertEqual(self.win.store.amount_in_effect(self.bill.id, "2026-02"), 10000)
        self.assertEqual(self.win.store.amount_in_effect(self.bill.id, "2026-01"), 50000)
        self.assertTrue(self.win.undo.undo())
        self.assertEqual(self.win.store.amount_in_effect(self.bill.id, "2026-02"), 50000)

    def test_cancel_discards(self):
        dlg = self.open()
        self.edit(dlg, f"{self.chk.id}:balance", "5")
        dlg.win.destroy()
        self.assertEqual(self.win.store.entity(self.chk.id).balance, 100000)

    def test_projection_start_resets_with_selected_month(self):
        pane = self.win.proj_pane
        pane.start_var.set("2026-04")
        pane._on_start()
        self.assertEqual(pane.sim.start, "2026-04")
        self.win.selected_month = "2026-03"
        pane.refresh()
        self.assertEqual(pane.start, "2026-03")
        self.assertEqual(len(pane.payoff_tree.get_children()), 0)


if __name__ == "__main__":
    unittest.main()
