"""Month table inline edit (F2), tooltips and double-click (Qt, offscreen) (§5.2, §5.2a, §4.0c)."""

from __future__ import annotations

import unittest

from tests.qt_support import QtCase, process
from tests.test_inline_edit import _seed


class InlineGuiTests(QtCase):
    def setUp(self):
        super().setUp()
        self.t, self.chk, self.chk2, self.card, self.rent, self.loan, self.gym = _seed(self.store)
        self.win = self.open()
        self.page = self.win.month_page

    def f2(self, eid):
        from PySide6.QtCore import Qt

        self.select(eid)
        self.page.tree.setFocus()
        self.key(self.page.tree, Qt.Key.Key_F2)
        self.assertIsNotNone(self.page.editor)
        return self.page.editor

    def enter(self, editor, text):
        from PySide6.QtCore import Qt

        editor.field.setText(text)
        self.key(editor.field, Qt.Key.Key_Return)

    def test_f2_commit_writes_one_undo_step(self):
        ed = self.f2(self.rent.id)
        self.assertEqual(ed.text(), "$900.00")
        self.enter(ed, "950")
        self.assertIsNone(self.page.editor)
        self.assertEqual(self.store.amount_in_effect(self.rent.id, "2026-01"), 95000)
        self.assertEqual(self.item_of(self.rent.id).text(1), "$950.00")
        self.assertEqual(self.page.selected_entity_id(), self.rent.id)
        self.assertTrue(self.win.undo.undo())
        self.assertEqual(self.store.amount_in_effect(self.rent.id, "2026-01"), 90000)
        self.assertFalse(self.win.undo.can_undo())

    def test_unchanged_commit_adds_no_undo_step(self):
        ed = self.f2(self.rent.id)
        self.enter(ed, ed.text())
        self.assertFalse(self.win.undo.can_undo())

    def test_escape_and_focus_out_cancel(self):
        from PySide6.QtCore import Qt

        ed = self.f2(self.rent.id)
        ed.field.setText("1")
        self.key(ed.field, Qt.Key.Key_Escape)
        self.assertIsNone(self.page.editor)
        ed = self.f2(self.rent.id)
        ed.field.setText("2")
        self.page.month_combo.setFocus()
        ed._check_focus()
        process()
        self.assertIsNone(self.page.editor)
        self.assertEqual(self.store.amount_in_effect(self.rent.id, "2026-01"), 90000)
        self.assertFalse(self.win.undo.can_undo())

    def test_scrolling_cancels(self):
        self.f2(self.rent.id)
        self.page.cancel_edit()
        self.assertIsNone(self.page.editor)

    def test_invalid_input_keeps_editor_with_message(self):
        ed = self.f2(self.rent.id)
        self.enter(ed, "12.345")
        self.assertIs(self.page.editor, ed)
        self.assertTrue(ed.error.text())
        self.assertFalse(ed.error.isHidden())
        self.assertEqual(self.store.amount_in_effect(self.rent.id, "2026-01"), 90000)
        self.assertFalse(self.win.undo.can_undo())

    def test_card_reset_to_auto_is_one_undo_step(self):
        self.store.set_amount(self.card.id, "2026-01", 7000, always_write=True)
        self.conn.commit()
        self.page.refresh()
        ed = self.f2(self.card.id)
        self.assertEqual(ed.text(), "$70.00")
        self.assertTrue(ed.hint.text())
        self.enter(ed, "")
        self.assertIsNone(self.store.amount_in_effect(self.card.id, "2026-01"))
        self.assertEqual(self.item_of(self.card.id).text(1), "$40.00")
        self.win.undo.undo()
        self.assertEqual(self.store.amount_in_effect(self.card.id, "2026-01"), 7000)

    def test_checking_balance_sets_as_of(self):
        ed = self.f2(self.chk.id)
        self.enter(ed, "1234.56")
        ent = self.store.entity(self.chk.id)
        self.assertEqual((ent.balance, ent.balance_as_of), (123456, "2026-01"))

    def test_double_click_opens_edit_dialog_not_cell_editor(self):
        opened = []
        self.page.edit = lambda: opened.append(self.page.selected_entity_id())
        item = self.item_of(self.rent.id)
        self.select(self.rent.id)
        self.page._double_clicked(item, 1)
        process()
        self.assertIsNone(self.page.editor)
        self.assertEqual(opened, [self.rent.id])
        self.page._double_clicked(item, 4)  # Status: single-click only
        process()
        self.assertEqual(opened, [self.rent.id])

    def test_not_editable_cells(self):
        self.assertFalse(self.page.begin_edit(self.chk.id, "pay"))
        self.assertFalse(self.page.begin_edit(self.chk.id, "day"))
        self.assertFalse(self.page.begin_edit(self.card.id, "detail"))
        self.assertFalse(self.page.begin_edit(self.rent.id, "status"))
        self.assertIsNone(self.page.editor)

    def test_pay_combobox_commits_on_pick(self):
        from PySide6.QtWidgets import QComboBox

        self.assertTrue(self.page.begin_edit(self.rent.id, "pay"))
        ed = self.page.editor
        self.assertIsInstance(ed.field, QComboBox)
        self.assertFalse(ed.field.isEditable())
        self.assertEqual([ed.field.itemText(i) for i in range(ed.field.count())],
                         ["Ally", "Amex (credit card)", "Main Bank"])
        ed.field.setCurrentIndex(0)
        ed.field.activated.emit(0)
        process()
        self.assertEqual(self.store.entity(self.rent.id).pay_from, self.chk2.id)

    def test_notes_tooltip_on_selection_and_hover(self):
        from budgetbuddy.ui.month_page import COL

        self.select(self.rent.id)
        self.assertEqual(self.page.selection_tip(), "Always: landlord")
        item = self.item_of(self.rent.id)
        self.assertEqual(self.page.cell_tip(item, COL["notes"]), "Always: landlord")
        self.assertEqual(self.page.cell_tip(item, COL["amount"]), "")

    def test_overlap_tooltip_on_name(self):
        from budgetbuddy.ui.month_page import COL

        self.store.update_entity(self.gym.id, {"name": "rent"}, selected_month="2026-01")
        self.page.refresh()
        item = self.item_of(self.gym.id)
        self.assertTrue(item.text(0).startswith("⚠ "))
        self.assertIn("Rent (Monthly Expense, from 2026-01)", self.page.cell_tip(item, COL["name"]))


if __name__ == "__main__":
    unittest.main()
