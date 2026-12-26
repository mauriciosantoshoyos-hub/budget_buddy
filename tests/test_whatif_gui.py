"""What-if dialog and Projections tab (Qt, offscreen) (§7)."""

from __future__ import annotations

import unittest

from tests.qt_support import QtCase


class WhatIfGuiTests(QtCase):
    def setUp(self):
        super().setUp()
        t = {x.name: x.id for x in self.store.types()}
        self.chk = self.store.add_entity({"type_id": t["Checking Account"], "name": "Main", "start_month": "2026-01",
                                          "balance": 100000, "balance_as_of": "2026-01"})
        self.bill = self.store.add_entity({"type_id": t["Monthly Expense"], "name": "Rent", "start_month": "2026-01",
                                           "amount": 50000, "due_day": 1, "pay_from": self.chk.id})
        self.win = self.open()

    def dialog(self):
        from budgetbuddy.ui.whatif_dialog import whatif_dialog

        dlg = whatif_dialog(self.win, "2026-02", 3, modal=False)
        self.addCleanup(dlg.close)
        return dlg

    def edit(self, dlg, key, text):
        dlg.choose(key)
        dlg.entry.setText(text)
        return dlg.commit()

    def test_invalid_value_is_refused_and_preview_unchanged(self):
        dlg = self.dialog()
        self.assertFalse(self.edit(dlg, f"{self.bill.id}:amount", "-5"))
        self.assertIn("negative", dlg.err.text())
        self.assertEqual(dlg.edits, {})

    def test_preview_then_apply_is_one_undo_step(self):
        dlg = self.dialog()
        self.assertTrue(self.edit(dlg, f"{self.bill.id}:amount", "100"))
        self.assertEqual(self.store.amount_in_effect(self.bill.id, "2026-02"), 50000)  # scratch only
        self.assertIn("*", dlg.item_of(f"{self.bill.id}:amount").text(1))
        self.assertTrue(dlg.chart_checking.series)
        dlg.apply()
        self.assertEqual(self.store.amount_in_effect(self.bill.id, "2026-02"), 10000)
        self.assertEqual(self.store.amount_in_effect(self.bill.id, "2026-01"), 50000)
        self.assertTrue(self.win.undo.undo())
        self.assertEqual(self.store.amount_in_effect(self.bill.id, "2026-02"), 50000)

    def test_cancel_discards(self):
        dlg = self.dialog()
        self.edit(dlg, f"{self.chk.id}:balance", "5")
        dlg.reject()
        self.assertEqual(self.store.entity(self.chk.id).balance, 100000)

    def test_baseline_is_dashed_and_same_color(self):
        dlg = self.dialog()
        self.edit(dlg, f"{self.bill.id}:amount", "100")
        lines = {s.name: s for s in dlg.chart_checking.series}
        self.assertFalse(lines["Main What-if"].dashed)
        self.assertTrue(lines["Main Baseline"].dashed)
        self.assertEqual(lines["Main What-if"].color_index, lines["Main Baseline"].color_index)

    def test_projection_start_resets_with_selected_month(self):
        page = self.win.proj_page
        page.set_start("2026-04")
        self.assertEqual(page.sim.start, "2026-04")
        self.win.selected_month = "2026-03"
        page.refresh()
        self.assertEqual(page.start, "2026-03")
        self.assertEqual(page.payoff_tree.topLevelItemCount(), 0)

    def test_projections_tab_shows_charts_tables_and_stats(self):
        page = self.win.proj_page
        self.assertEqual(page.month_tree.topLevelItemCount(), 12)
        self.assertEqual([s.name for s in page.chart_checking.series], ["Main"])
        self.assertTrue(page.stat_cards["income"].value.text())
        self.assertIn("below $0", page.warn.item(0).text())  # $1,000 less $500 a month
        page.horizon_box.setCurrentIndex(0)
        page._on_horizon(3)
        self.assertEqual(page.month_tree.topLevelItemCount(), 3)
        self.assertEqual(self.win.prefs["horizon"], 3)

    def test_below_zero_months_are_red_and_warned(self):
        page = self.win.proj_page
        third = page.month_tree.topLevelItem(2)  # 2026-03: checking dips below $0
        self.assertEqual(third.foreground(1).color().name(), self.theme.palette.warn)
        self.assertNotEqual(page.month_tree.topLevelItem(0).foreground(1).color().name(), self.theme.palette.warn)
        self.store.update_entity(self.chk.id, {"balance": "100000"}, selected_month="2026-01")
        self.win.refresh_all()
        self.assertEqual(page.warn.item(0).text(), "✓  No warnings.")


if __name__ == "__main__":
    unittest.main()
