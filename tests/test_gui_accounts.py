"""Window tests of Group by Account, sorting, the Type filter, button colors and the month title (§5.1, §5.1a)."""

from __future__ import annotations

import unittest

from budgetbuddy.ui.logic import COLUMN_INDEX as COL
from tests.qt_support import QtCase, process, seed_basic


def seed_month(store):
    """seed_basic (Main Bank, Amex due 5, Rent day 1) plus Pay into Main Bank on 15 and Gas on Amex on 3."""
    chk, card, rent = seed_basic(store)
    t = {x.name: x.id for x in store.types()}
    pay = store.add_entity({"type_id": t["Monthly Income"], "name": "Pay", "start_month": "2026-01",
                            "amount": "2000", "deposit_day": "15", "deposit_to": chk.id})
    gas = store.add_entity({"type_id": t["Monthly Expense"], "name": "Gas", "start_month": "2026-01",
                            "amount": "60", "due_day": "3", "pay_from": card.id})
    return chk, card, rent, pay, gas


class GroupByAccountTests(QtCase):
    def tops(self):
        tree = self.win.month_page.tree
        return [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())]

    def kids(self, i, column=0):
        top = self.win.month_page.tree.topLevelItem(i)
        return [top.child(j).text(column) for j in range(top.childCount())]

    def sort_by(self, key, ascending=True):
        from PySide6.QtCore import Qt

        order = Qt.SortOrder.AscendingOrder if ascending else Qt.SortOrder.DescendingOrder
        self.win.month_page.tree.sortItems(COL[key], order)
        process(1)

    def test_default_is_by_account_in_date_order(self):
        from budgetbuddy.prefs import default_prefs

        seed_month(self.store)
        self.open(month_group=default_prefs()["month_group"])
        page = self.win.month_page
        self.assertTrue(page.group_buttons["account"].isChecked())
        self.assertEqual(self.tops(), ["Main Bank", "Amex"])
        # Main Bank's own balance row, then Rent (1), the Amex payment (5, $60 of Gas on Auto), Pay (15).
        self.assertEqual(self.kids(0), ["Main Bank", "Rent", "Amex", "Pay"])
        self.assertEqual(self.kids(0, COL["amount"]), ["$1,000.00", "−$900.00", "−$60.00", "+$2,000.00"])
        self.assertEqual(self.kids(0, COL["type"]),
                         ["Checking Account", "Monthly Expense", "Credit Card", "Monthly Income"])
        self.assertEqual(self.kids(1), ["Gas"])
        top = page.tree.topLevelItem(0)
        self.assertEqual(top.text(COL["amount"]), "+$1,040.00")  # 2,000 − 900 − 60
        self.assertIn("$1,000.00 → $2,040.00", top.text(COL["detail"]))

    def test_columns_sort_inside_each_group(self):
        seed_month(self.store)
        self.open(month_group="account")
        self.sort_by("day", ascending=False)
        self.assertEqual(self.kids(0), ["Pay", "Amex", "Rent", "Main Bank"])
        self.assertEqual(self.tops(), ["Main Bank", "Amex"])  # groups keep their order
        self.sort_by("amount")
        self.assertEqual(self.kids(0), ["Rent", "Amex", "Main Bank", "Pay"])  # most money out first
        self.sort_by("name")
        self.assertEqual(self.kids(0), ["Amex", "Main Bank", "Pay", "Rent"])
        self.win.month_page.refresh()  # the sort holds across a refresh
        self.assertEqual(self.kids(0), ["Amex", "Main Bank", "Pay", "Rent"])

    def test_toggle_is_remembered(self):
        from budgetbuddy.prefs import load_prefs

        seed_month(self.store)
        self.open(month_group="account")
        page = self.win.month_page
        page.group_buttons["section"].click()
        process(1)
        self.assertEqual(load_prefs()["month_group"], "section")
        self.assertEqual(self.tops(), ["Checking", "Spent from Checking", "Credit Cards", "Charged to Cards", "Income"])
        self.assertEqual(self.win.month_page.tree.topLevelItem(1).child(0).text(COL["amount"]), "$900.00")
        page.group_buttons["account"].click()
        process(1)
        self.assertEqual(load_prefs()["month_group"], "account")
        self.assertEqual(self.tops(), ["Main Bank", "Amex"])

    def test_type_filter(self):
        seed_month(self.store)
        self.open(month_group="account")
        page = self.win.month_page
        choices = [page.type_combo.itemText(i) for i in range(page.type_combo.count())]
        self.assertEqual(choices, ["All types", "Checking Account", "Credit Card", "Monthly Expense",
                                   "Monthly Income"])
        page.set_type_filter("Monthly Expense")
        self.assertEqual(self.tops(), ["Main Bank", "Amex"])
        self.assertEqual(self.kids(0), ["Rent"])
        self.assertEqual(page.tree.topLevelItem(0).text(COL["amount"]), "−$900.00")
        page.group_buttons["section"].click()  # the filter works in both views
        process(1)
        self.assertEqual(self.tops(), ["Spent from Checking", "Charged to Cards"])
        page.set_type_filter("All types")
        self.assertEqual(len(self.tops()), 5)

    def test_status_click_and_edit_work_by_account(self):
        _chk, _card, rent, _pay, _gas = seed_month(self.store)
        self.open(month_group="account")
        page = self.win.month_page
        self.select(rent.id)
        self.assertTrue(page.btn_edit.isEnabled())
        page._clicked(self.item_of(rent.id), COL["status"])
        process()
        self.assertEqual(self.item_of(rent.id).text(COL["status"]), "✓ Paid")

    def test_group_open_state_is_remembered(self):
        from budgetbuddy.prefs import load_prefs

        chk, card, *_ = seed_month(self.store)
        self.open(month_group="account")
        page = self.win.month_page
        page.collapse_all()
        self.assertEqual(load_prefs()["groups_open"], {f"account:{chk.id}": False, f"account:{card.id}": False})
        page.refresh()
        self.assertFalse(page.tree.topLevelItem(0).isExpanded())
        page.tree.topLevelItem(0).setExpanded(True)
        self.assertTrue(load_prefs()["groups_open"][f"account:{chk.id}"])

    def test_buttons_are_colored_by_what_they_do(self):
        self.open()
        page = self.win.month_page
        self.assertTrue(page.btn_add.property("primary"))
        self.assertEqual(page.btn_edit.property("tone"), "edit")
        self.assertEqual(page.btn_deact.property("tone"), "edit")
        self.assertEqual(page.btn_audit.property("tone"), "tool")
        self.assertTrue(page.btn_del.property("danger"))
        self.assertIsNone(page.btn_collapse.property("tone"))

    def test_month_title_keeps_its_width(self):
        self.open()
        page = self.win.month_page
        widths, lefts = set(), set()
        for month in ("2026-05", "2026-09", "2026-07", "2026-12"):
            page.set_month(month)
            process(1)
            widths.add(page.title.width())
            lefts.add(page.btn_prev.mapTo(page, page.btn_prev.rect().topLeft()).x())
        self.assertEqual(len(widths), 1)
        self.assertEqual(len(lefts), 1)  # ‹ doesn't move when the month name gets longer
        self.assertGreaterEqual(page.title.width(), page.title.fontMetrics().horizontalAdvance("September 2026"))
        self.win.bump_text(4)
        process(1)
        self.assertGreater(page.title.width(), widths.pop())  # it follows the text size


if __name__ == "__main__":
    unittest.main()
