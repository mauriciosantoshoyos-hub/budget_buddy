"""Main window tests (Qt, offscreen): tabs, header, Month tab, Settings, imports, audit, wizard."""

from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

from budgetbuddy.errors import ValidationError
from budgetbuddy.ui.logic import COLUMN_INDEX as COL
from tests.qt_support import QtCase, children, process, seed_basic


class WindowTests(QtCase):
    def test_tabs_and_title(self):
        win = self.open()
        self.assertEqual([b.text() for b in win.nav_buttons], ["Month", "Projections", "Settings"])
        self.assertEqual(win.windowTitle(), "BudgetBuddy")
        win.select_tab(2)
        self.assertEqual(win.current_tab(), 2)
        self.assertTrue(win.nav_buttons[2].isChecked())

    def test_theme_and_text_size_are_applied_and_saved(self):
        from budgetbuddy.prefs import load_prefs

        win = self.open()
        win.theme_buttons["dark"].click()
        self.assertEqual(self.theme.theme, "dark")
        self.assertIn(self.theme.palette.bg, self.app.styleSheet())
        self.assertEqual(load_prefs()["theme"], "dark")
        win.btn_larger.click()
        self.assertEqual(self.theme.size, 12)
        self.assertEqual(self.app.font().pointSize(), 12)
        self.assertEqual(load_prefs()["text_size"], 12)
        win.btn_reset.click()
        self.assertEqual(self.theme.size, 11)
        win.toggle_theme()
        self.assertEqual(load_prefs()["theme"], "light")
        self.assertTrue(win.theme_buttons["light"].isChecked())

    def test_size_buttons_disable_at_bounds(self):
        win = self.open(text_size=32)
        self.assertEqual(self.theme.size, 32)
        self.assertFalse(win.btn_larger.isEnabled())
        self.assertTrue(win.btn_smaller.isEnabled())
        win.btn_smaller.click()
        self.assertEqual(self.theme.size, 31)
        self.assertTrue(win.btn_larger.isEnabled())
        for _ in range(30):
            win.bump_text(-1)
        self.assertEqual(self.theme.size, 8)
        self.assertFalse(win.btn_smaller.isEnabled())

    def test_text_size_runs_to_32(self):
        win = self.open(text_size=28)
        win.bump_text(10)
        self.assertEqual(self.theme.size, 32)
        self.assertEqual(win.prefs["text_size"], 32)

    def test_buttons_have_tooltips(self):
        from PySide6.QtWidgets import QPushButton

        win = self.open()
        buttons = children(win, QPushButton)
        self.assertTrue(children(win, QPushButton, "Browse…"))
        missing = [b.text() for b in buttons if not b.toolTip()]
        self.assertEqual(missing, [])
        self.assertGreaterEqual(len(buttons), 20)

    def test_text_keys_skip_entries_and_work_in_dialogs(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLineEdit

        win = self.open()
        win.month_page.tree.setFocus()
        self.key(win.month_page.tree, Qt.Key.Key_Equal, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.theme.size, 12)
        self.key(win.month_page.tree, Qt.Key.Key_T, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.theme.theme, "dark")
        win.select_tab(2)
        entry = win.settings_page.book
        entry.setFocus()
        self.key(entry, Qt.Key.Key_Minus, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.theme.size, 12)  # typing in an entry: not a shortcut
        seen = []

        def in_dialog(dlg):
            button = next(b for b in children(dlg, type(win.btn_reset)) if b.text() == "Save")
            button.setFocus()
            self.key(button, Qt.Key.Key_0, Qt.KeyboardModifier.ControlModifier)
            seen.append(self.theme.size)
            line = children(dlg, QLineEdit)[0]
            line.setFocus()
            self.key(line, Qt.Key.Key_T, Qt.KeyboardModifier.ControlModifier)
            seen.append(self.theme.theme)
            dlg.reject()

        self.on_dialog(in_dialog)
        win.select_tab(0)
        win.month_page.tree.setFocus()
        win.change_start_month()
        self.assertEqual(seen, [11, "dark"])

    def test_shortcuts_blocked_while_a_dialog_is_open(self):
        win = self.open()
        chk, _card, rent = seed_basic(self.store)
        win.refresh_all()
        with self.win.undo.action(self.conn):
            self.store.toggle_paid(rent.id, "2026-01")
        undone = []

        def act(dlg):
            with mock.patch.object(win.undo, "undo", side_effect=lambda: undone.append(1)):
                win.undo_last()
                win._tab_key(2)
            dlg.reject()

        self.on_dialog(act)
        win.change_start_month()
        self.assertEqual(undone, [])
        self.assertEqual(win.current_tab(), 0)
        del chk

    def test_ctrl_z_undoes_one_action(self):
        win = self.open()
        _chk, _card, rent = seed_basic(self.store)
        win.refresh_all()
        self.select(rent.id)
        win.month_page.toggle_status()
        self.assertEqual(self.item_of(rent.id).text(COL["status"]), "✓ Paid")
        win.undo_last()
        self.assertEqual(self.item_of(rent.id).text(COL["status"]), "● Due")


class MonthTabTests(QtCase):
    def test_sections_totals_and_status_click(self):
        win = self.open()
        _chk, card, rent = seed_basic(self.store)
        win.refresh_all()
        page = win.month_page
        tree = page.tree
        self.assertEqual([tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())],
                         ["Checking", "Spent from Checking", "Credit Cards"])
        self.assertIn("Income $0.00", page.totals_text)
        self.assertIn("Expenses $900.00", page.totals_text)
        self.assertEqual(page.stat_cards["left_over"].value.text(), "−$900.00")
        self.assertEqual(page.stat_cards["left_over"].value.property("tone"), "warn")
        self.assertEqual(self.item_of(card.id).text(COL["status"]), "—")  # a $0 card on auto
        item = self.item_of(rent.id)
        self.select(rent.id)
        page._clicked(item, COL["status"])
        process()
        self.assertEqual(self.item_of(rent.id).text(COL["status"]), "✓ Paid")
        self.assertEqual(page.paid_bar.value(), 1000)

    def test_buttons_follow_the_selection(self):
        win = self.open()
        chk, _card, rent = seed_basic(self.store)
        win.refresh_all()
        page = win.month_page
        self.assertFalse(page.btn_edit.isEnabled())
        tree = page.tree
        tree.setCurrentItem(tree.topLevelItem(0))
        self.assertFalse(page.btn_edit.isEnabled())  # a section row
        self.select(rent.id)
        self.assertTrue(page.btn_edit.isEnabled())
        self.assertTrue(page.btn_del.isEnabled())
        self.assertFalse(page.btn_pay.isEnabled())  # not an income
        del chk

    def test_ctrl_n_on_table_adds_not_notes(self):
        from PySide6.QtCore import Qt

        win = self.open()
        _chk, _card, rent = seed_basic(self.store)
        win.refresh_all()
        page = win.month_page
        self.select(rent.id)
        page.tree.setFocus()
        with mock.patch.object(page, "add") as add, mock.patch.object(page, "notes") as notes:
            self.key(page.tree, Qt.Key.Key_N, Qt.KeyboardModifier.ControlModifier)
        add.assert_called_once()
        notes.assert_not_called()
        with mock.patch.object(page, "notes") as notes:
            self.key(page.tree, Qt.Key.Key_N)
        notes.assert_called_once()

    def test_row_keys(self):
        from PySide6.QtCore import Qt

        win = self.open()
        _chk, _card, rent = seed_basic(self.store)
        win.refresh_all()
        page = win.month_page
        self.select(rent.id)
        page.tree.setFocus()
        self.key(page.tree, Qt.Key.Key_Space)
        self.assertEqual(self.item_of(rent.id).text(COL["status"]), "✓ Paid")
        with mock.patch.object(page, "edit") as edit:
            self.key(page.tree, Qt.Key.Key_Return)
        edit.assert_called_once()
        with mock.patch.object(page, "delete") as delete:
            self.key(page.tree, Qt.Key.Key_Delete)
        delete.assert_called_once()

    def test_alt_arrows_step_month_only_on_month_tab(self):
        from PySide6.QtCore import Qt

        win = self.open()
        seed_basic(self.store)
        win.refresh_all()
        page = win.month_page
        page.tree.setCurrentItem(page.tree.topLevelItem(0))
        page.tree.setFocus()
        self.key(page.tree, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(win.selected_month, "2025-12")
        page.set_month("2026-01")
        page.tree.setFocus()
        self.key(page.tree, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(win.selected_month, "2026-02")
        self.assertTrue(page.tree.topLevelItem(0).isExpanded())
        win.select_tab(2)
        win.month_step(1)
        self.assertEqual(win.selected_month, "2026-02")

    def test_step_buttons_disable_at_year_bound(self):
        win = self.open()
        win.month_page.set_month("2999-12")
        self.assertFalse(win.month_page.btn_next.isEnabled())
        self.assertTrue(win.month_page.btn_prev.isEnabled())
        win.month_page.set_month("2999-11")
        self.assertTrue(win.month_page.btn_next.isEnabled())

    def test_section_open_state_is_remembered(self):
        from budgetbuddy.prefs import load_prefs

        win = self.open()
        seed_basic(self.store)
        win.refresh_all()
        page = win.month_page
        page.collapse_all()
        self.assertFalse(load_prefs()["sections_open"]["checking"])
        page.refresh()
        self.assertFalse(page.tree.topLevelItem(0).isExpanded())
        page.tree.topLevelItem(0).setExpanded(True)
        self.assertTrue(load_prefs()["sections_open"]["checking"])
        self.assertFalse(load_prefs()["sections_open"]["spent_from_checking"])
        page.expand_all()
        self.assertTrue(all(load_prefs()["sections_open"].values()))

    def test_saved_closed_section_starts_closed(self):
        from budgetbuddy.prefs import default_prefs

        seed_basic(self.store)
        win = self.open(sections_open=dict(default_prefs()["sections_open"], checking=False))
        tree = win.month_page.tree
        self.assertFalse(tree.topLevelItem(0).isExpanded())
        self.assertTrue(tree.topLevelItem(1).isExpanded())

    def test_ctrl_shift_a_toggles_audit_panel(self):
        win = self.open()
        page = win.month_page
        self.assertFalse(page.audit.isVisible())
        win._audit_key()
        self.assertTrue(page.audit.isVisible())
        win._audit_key()
        self.assertFalse(page.audit.isVisible())
        win.select_tab(1)
        win._audit_key()
        self.assertFalse(page.audit.isVisible())

    def test_delete_asks_and_is_one_undo_step(self):
        win = self.open()
        _chk, _card, rent = seed_basic(self.store)
        win.refresh_all()
        self.select(rent.id)
        self.prompts.answers = [False]
        win.month_page.delete()
        self.assertIn("Delete Rent?", self.prompts.asked[-1])
        self.assertTrue(any(e.id == rent.id for e in self.store.entities()))
        win.month_page.delete()
        self.assertFalse(any(e.id == rent.id for e in self.store.entities()))
        win.undo_last()
        self.assertTrue(any(e.id == rent.id for e in self.store.entities()))

    def test_delete_used_checking_offers_deactivate(self):
        win = self.open()
        chk, _card, _rent = seed_basic(self.store)
        win.refresh_all()
        self.select(chk.id)
        with mock.patch.object(win.month_page, "deactivate") as deact:
            win.month_page.delete()
        self.assertIn("Deactivate it instead", self.prompts.asked[-1])
        deact.assert_called_once()
        self.assertIsNotNone(self.store.entity(chk.id))

    def test_deactivate_with_blank_month_is_refused(self):
        from PySide6.QtWidgets import QLineEdit

        win = self.open()
        _chk, _card, rent = seed_basic(self.store)
        win.refresh_all()
        self.select(rent.id)
        errors = []

        def act(dlg):
            children(dlg, QLineEdit)[0].setText("")
            dlg.primary_button.click()
            errors.append(dlg.warn.text())
            dlg.reject()

        self.on_dialog(act)
        win.month_page.deactivate()
        self.assertTrue(errors[0])
        self.assertIsNone(self.store.entity(rent.id).end_month)
        self.assertFalse(win.undo.can_undo())

    def test_deactivate_sets_the_end_month(self):
        win = self.open()
        _chk, _card, rent = seed_basic(self.store)
        win.refresh_all()
        self.select(rent.id)

        def act(dlg):
            dlg.entry.setText("2026-06")
            dlg.primary_button.click()

        self.on_dialog(act)
        win.month_page.deactivate()
        self.assertEqual(self.store.entity(rent.id).end_month, "2026-06")
        self.assertTrue(win.undo.can_undo())

    def test_notes_dialog_saves_both_and_ctrl_enter_keeps_text(self):
        from PySide6.QtCore import Qt

        win = self.open()
        _chk, _card, rent = seed_basic(self.store)
        win.refresh_all()
        self.select(rent.id)

        def act(dlg):
            dlg.this.setPlainText("conf 12")
            dlg.always.setPlainText("landlord")
            dlg.this.setFocus()
            self.key(dlg.this, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)

        self.on_dialog(act)
        win.month_page.notes()
        row = self.conn.execute("SELECT note FROM month_entries WHERE entity_id = ? AND month = '2026-01'",
                                (rent.id,)).fetchone()
        self.assertEqual(row["note"], "conf 12")
        self.assertEqual(self.store.entity(rent.id).notes, "landlord")
        self.assertEqual(self.item_of(rent.id).text(COL["notes"]), "●")
        self.assertIn("Always: landlord", win.month_page.selection_tip())

    def test_add_flow_creates_an_entity(self):
        from budgetbuddy.ui.entity_dialog import EntityDialog

        win = self.open()
        chk, _card, _rent = seed_basic(self.store)
        win.refresh_all()
        steps = []

        def pick(dlg):
            index = next(i for i in range(dlg.combo.count()) if dlg.combo.itemText(i).startswith("Monthly Income"))
            dlg.combo.setCurrentIndex(index)
            steps.append("type")
            self.on_dialog(fill, EntityDialog)
            dlg.primary_button.click()

        def fill(dlg):
            dlg.edits["name"].setText("Salary")
            dlg.edits["amount"].setText("2500")
            dlg.edits["deposit_day"].setText("15")
            steps.append("fields")
            dlg.primary_button.click()
            if dlg.isVisible():
                steps.append(dlg.err.text())
                dlg.reject()

        self.on_dialog(pick)
        win.month_page.add()
        self.assertEqual(steps, ["type", "fields"])
        salary = next(e for e in self.store.entities() if e.name == "Salary")
        self.assertEqual(salary.deposit_to, chk.id)
        self.assertIn("Income $2,500.00", win.month_page.totals_text)

    def test_edit_dialog_shows_errors_and_keeps_open(self):
        win = self.open()
        _chk, _card, rent = seed_basic(self.store)
        win.refresh_all()
        self.select(rent.id)
        seen = []

        def act(dlg):
            dlg.edits["due_day"].setText("40")
            dlg.primary_button.click()
            seen.append((dlg.isVisible(), dlg.err.text()))
            dlg.reject()

        self.on_dialog(act)
        win.month_page.edit()
        self.assertTrue(seen[0][0])
        self.assertIn("Due day", seen[0][1])
        self.assertEqual(self.store.entity(rent.id).due_day, 1)

    def test_card_reset_to_auto_button(self):
        win = self.open()
        _chk, card, _rent = seed_basic(self.store)
        win.refresh_all()
        states = []

        def look(dlg):
            states.append(dlg.reset_button.isEnabled())
            if dlg.reset_button.isEnabled():
                dlg.reset_button.click()
                dlg.primary_button.click()
            else:
                dlg.reject()

        self.select(card.id)
        self.on_dialog(look)
        win.month_page.edit()
        self.assertEqual(states, [False])
        self.store.set_amount(card.id, "2026-01", 5000, always_write=True)
        self.conn.commit()
        win.refresh_all()
        self.select(card.id)
        self.on_dialog(look)
        win.month_page.edit()
        self.assertEqual(states, [False, True])
        self.assertIsNone(self.store.amount_in_effect(card.id, "2026-01"))

    def test_loan_helper_offers_a_payment(self):
        win = self.open()
        chk, _card, _rent = seed_basic(self.store)
        t = {x.name: x.id for x in self.store.types()}
        loan = self.store.add_entity({"type_id": t["Loan"], "name": "Car", "start_month": "2026-01",
                                      "balance": "12000", "balance_as_of": "2026-01", "apr": "6", "due_day": "8",
                                      "pay_from": chk.id, "amount": "300"})
        win.refresh_all()
        self.select(loan.id)
        seen = []

        def act(dlg):
            seen.append(dlg.helper.text())
            dlg.edits["target_month"].setText("2027-12")
            seen.append(dlg.use_button.isEnabled())
            dlg.use_button.click()
            seen.append(dlg.edits["amount"].text())
            dlg.reject()

        self.on_dialog(act)
        win.month_page.edit()
        self.assertIn("Interest-only floor", seen[0])
        self.assertTrue(seen[1])
        self.assertNotEqual(seen[2], "300.00")

    def test_empty_month_says_where_items_are(self):
        win = self.open()
        seed_basic(self.store)
        win.month_page.set_month("2025-06")
        self.assertEqual(self.rows(), 0)
        self.assertFalse(win.month_page.empty.isHidden())
        self.assertIn("2026-01", win.month_page.empty_msg.text())
        win.month_page.empty_go.click()
        self.assertEqual(win.selected_month, "2026-01")
        self.assertTrue(win.month_page.empty.isHidden())

    def test_biweekly_button_calculates_and_recalculates(self):
        win = self.open()
        t = {x.name: x.id for x in self.store.types()}
        chk = self.store.add_entity({"type_id": t["Checking Account"], "name": "Checking", "start_month": "2026-01",
                                     "balance": "100", "balance_as_of": "2026-01"})
        pay = self.store.add_entity({"type_id": t["Monthly Income"], "name": "Paycheck", "start_month": "2026-01",
                                     "amount": "2000", "deposit_day": 1, "deposit_to": chk.id})
        win.refresh_all()
        page = win.month_page
        self.select(chk.id)
        self.assertFalse(page.btn_pay.isEnabled())
        self.select(pay.id)
        self.assertTrue(page.btn_pay.isEnabled())

        def run(amount):
            seen = {}

            def fill(dlg):
                seen["first"], seen["every"] = dlg.fields["first"].text(), dlg.fields["every"].text()
                dlg.fields["amount"].setText(amount)
                dlg.primary_button.click()

            self.on_dialog(fill)
            page.btn_pay.click()
            self.assertEqual(seen, {"first": "2026-01-01", "every": "15"})

        def income_rows():
            from budgetbuddy.monthview import build_month
            from budgetbuddy.snapshot import load

            rows = build_month(load(self.store), win.selected_month or "").rows["income"]
            return [(r.entity.name, r.day, r.amount_cents) for r in rows]

        run("1000")
        self.assertEqual(income_rows(),
                         [("Paycheck", 1, 100000), ("Paycheck 2", 16, 100000), ("Paycheck 3", 31, 100000)])
        self.assertTrue(page.totals_text.startswith("Checking $100.00"))
        self.assertTrue(page.totals_text.endswith("End checking $3,100.00"))
        self.assertEqual(self.rows(), 4)
        self.assertIsNotNone(page.selected_entity_id())
        self.assertTrue(page.btn_pay.isEnabled())
        run("1100")
        self.assertEqual([r[2] for r in income_rows()], [110000] * 3)
        win.undo.undo()
        self.assertEqual([r[2] for r in income_rows()], [100000] * 3)
        win.undo.undo()
        self.assertEqual(income_rows(), [("Paycheck", 1, 200000)])

    def test_saved_text_size_fits_columns(self):
        win = self.open(text_size=24)
        seed_basic(self.store)
        win.refresh_all()
        tree = win.month_page.tree
        fm = tree.fontMetrics()
        self.assertGreaterEqual(tree.columnWidth(1), fm.horizontalAdvance("$1,000.00"))


class SettingsTests(QtCase):
    def test_audit_settings_save_and_validate(self):
        win = self.open()
        page = win.settings_page
        page.fields["match_window_days"].setText("40")
        page.save_audit_setting("match_window_days")
        self.assertIn("0–31", page.err.text())
        self.assertEqual(self.store.settings()["match_window_days"], 5)
        page.fields["match_window_days"].setText("7")
        page.save_audit_setting("match_window_days")
        self.assertEqual(self.store.settings()["match_window_days"], 7)
        self.assertEqual(page.err.text(), "")
        page.fields["tolerance_abs"].setText("2.50")
        page.save_audit_setting("tolerance_abs")
        self.assertEqual(self.store.settings()["tolerance_abs"], 250)

    def test_settings_fields_reload_after_reset(self):
        win = self.open()
        page = win.settings_page
        page.fields["match_window_days"].setText("7")
        page.save_audit_setting("match_window_days")
        self.store.update_settings(gnucash_book="/tmp/x.gnucash")
        win.reset_all()
        stored = self.store.settings()
        self.assertEqual(stored["match_window_days"], 5)
        self.assertEqual(page.fields["match_window_days"].text(), "5")
        self.assertEqual(page.book.text(), stored.get("gnucash_book") or "")
        page.fields["match_window_days"].setText("7")
        page.save_audit_setting("match_window_days")
        self.assertEqual(self.store.settings()["match_window_days"], 7)

    def test_settings_tab_scrolls_at_large_text(self):
        win = self.open(text_size=32)
        win.select_tab(2)
        win.resize(1000, 640)
        process()
        bar = win.settings_page.scroll_area.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        win.settings_page.scroll_to_bottom()
        self.assertEqual(bar.value(), bar.maximum())

    def test_shortcuts_list(self):
        win = self.open()
        self.assertIn("Ctrl+T — Switch Light / Dark", win.settings_page.shortcuts_text)

    def test_types_cancel_discards_and_save_keeps(self):
        win = self.open()
        n = len(self.store.types())

        def add_then(which):
            def act(dlg):
                dlg.name.setText("Gym Bill")
                next(b for b in children(dlg, type(dlg.primary_button)) if b.text() == "Add").click()
                self.assertEqual(len(self.store.types()), n + 1)
                (dlg.reject if which == "cancel" else dlg.primary_button.click)()
            return act

        self.on_dialog(add_then("cancel"))
        win.open_types()
        self.assertEqual(len(self.store.types()), n)
        self.assertFalse(win.undo.can_undo())
        self.on_dialog(add_then("save"))
        win.open_types()
        self.assertEqual(len(self.store.types()), n + 1)
        self.assertTrue(win.undo.can_undo())

    def test_export_then_import_json(self):
        win = self.open()
        seed_basic(self.store)
        path = Path(self.tmp.name) / "export.json"
        self.prompts.save_path = path
        win.export_json()
        self.assertTrue(path.exists())
        win.reset_all()
        self.assertEqual(self.store.entities(), [])
        self.prompts.open_path = path
        win.import_json()
        self.assertEqual(len(self.store.entities()), 3)
        self.assertIn("Data replaced.", self.prompts.infos)

    def test_restore_backup(self):
        win = self.open()
        seed_basic(self.store)
        win.reset_all()  # rotates the 3 entities into backup 1
        self.assertEqual(self.store.entities(), [])

        def act(dlg):
            dlg.primary_button.click()

        self.on_dialog(act)
        win.restore_backup()
        self.assertEqual(len(self.store.entities()), 3)


class SheetImportTests(QtCase):
    def _sheet(self, name, months=None):
        from tests.test_sheet_import import _month, _ods

        path = Path(self.tmp.name) / name
        _ods(path, months or {"December": _month(80)})
        return path

    def _import(self, path):
        self.prompts.open_path = path
        self.win.import_sheet()
        self.assertEqual(self.prompts.errors, [])
        return self.prompts.infos

    def test_outside_viewed_month_moves_view(self):
        win = self.open()
        info = self._import(self._sheet("2027_budget.ods"))
        self.assertEqual(win.selected_month, "2027-12")
        self.assertEqual(win.month_page.month_combo.currentText(), "2027-12")
        self.assertEqual(win.prefs["last_viewed_month"], "2027-12")
        self.assertGreater(self.rows(), 0)
        self.assertIn("2027-12", info[0])

    def test_inside_or_after_viewed_month_keeps_view(self):
        win = self.open()
        win.month_page.set_month("2028-03")
        self._import(self._sheet("2027_budget.ods"))
        self.assertEqual(win.selected_month, "2028-03")
        self.assertGreater(self.rows(), 0)

    def test_failed_import_keeps_nothing_and_says_why(self):
        from tests.test_sheet_import import _month

        win = self.open()
        path = self._sheet("2026_budget.ods", {"January": _month(80)})
        real = self.store.add_entity
        calls = []

        def flaky(fields):
            calls.append(1)
            if len(calls) == 3:
                raise ValidationError("Name is too long.")
            return real(fields)

        self.prompts.open_path = path
        with mock.patch.object(win.store, "add_entity", side_effect=flaky):
            win.import_sheet()
        self.assertEqual(self.prompts.errors, ["Name is too long."])
        self.assertEqual(self.store.entities(), [])

    def test_asks_for_year_when_name_has_none(self):
        from tests.test_sheet_import import _month

        win = self.open()
        path = self._sheet("budget.ods", {"March": _month(80)})
        self.prompts.open_path = path
        with mock.patch("budgetbuddy.ui.main.ask_year", return_value=None) as ask:
            win.import_sheet()
        ask.assert_called_once()
        self.assertEqual(self.prompts.asked, [])
        with mock.patch("budgetbuddy.ui.main.ask_year", return_value=2030):
            win.import_sheet()
        self.assertEqual(win.selected_month, "2030-03")


class AuditTests(QtCase):
    def _fixture(self):
        sys.path.insert(0, str(Path(__file__).parent))
        from test_audit import _BookWriter

        path = Path(self.tmp.name) / "book.gnucash"
        w = _BookWriter(path)
        w.tx("2025-12-20", "Opening", ("bank", 500000), ("salary", -500000))
        for m in ("2026-01", "2026-02"):
            w.tx(f"{m}-12", "POWER CO", ("bank", -18700), ("power", 18700))
            w.tx(f"{m}-10", "Netflix", ("bank", -1599), ("food", 1599))
            w.tx(f"{m}-09", "Netflix 2", ("bank", -1599), ("food", 1599))
        w.close()
        self.store.update_settings(gnucash_book=str(path))
        t = {x.name: x.id for x in self.store.types()}
        chk = self.store.add_entity({"type_id": t["Checking Account"], "name": "Checking", "start_month": "2026-01",
                                     "balance": "1", "balance_as_of": "2026-01", "gnucash_account": "bank"})
        power = self.store.add_entity({"type_id": t["Monthly Expense"], "name": "Power", "start_month": "2026-01",
                                       "amount": "150", "due_day": "12", "pay_from": chk.id,
                                       "gnucash_account": "power"})
        return path, chk, power

    def _types(self, panel):
        tree = panel.tree
        return [panel.findings[int(tree.topLevelItem(i).data(0, 256))].finding_type
                for i in range(tree.topLevelItemCount())]

    def _pick(self, panel, ftype):
        tree = panel.tree
        for i in range(tree.topLevelItemCount()):
            item = tree.topLevelItem(i)
            if panel.findings[int(item.data(0, 256))].finding_type == ftype:
                tree.setCurrentItem(item)
                item.setSelected(True)
                return
        self.fail(ftype)

    def test_audit_panel_flow(self):
        _path, _chk, power = self._fixture()
        win = self.open()
        page = win.month_page
        page.run_audit()
        panel = page.audit
        self.assertTrue(panel.isVisible())
        self.assertIn("amount_drift", self._types(panel))
        self.assertIn("balance_drift", self._types(panel))
        self._pick(panel, "amount_drift")
        self.assertTrue(panel.btn_update.isEnabled())
        panel.update_amount()
        self.assertEqual(self.store.amount_in_effect(power.id, "2026-01"), 18700)
        self.assertTrue(panel.out_of_date)
        self.assertIn("out of date", panel.status.text())
        self._pick(panel, "balance_drift")
        self.assertFalse(panel.btn_sync.isEnabled())
        self.assertTrue(panel.btn_ignore.isEnabled())
        panel.toggle_ignore()
        self.assertNotIn("balance_drift", self._types(panel))
        panel.show_ignored.setChecked(True)
        self.assertIn("balance_drift", self._types(panel))
        win.undo_last()  # the Ignore
        panel.run()
        self.assertFalse(next(f for f in panel.findings if f.finding_type == "balance_drift").ignored)
        win.undo_last()  # Update amount
        self.assertEqual(self.store.amount_in_effect(power.id, "2026-01"), 15000)
        self.assertTrue(panel.out_of_date)
        panel.run()
        self.assertFalse(panel.out_of_date)
        page.set_month("2026-02")
        self.assertEqual(panel.tree.topLevelItemCount(), 0)
        self.assertIsNone(panel.month)

    def test_audit_without_book_says_so(self):
        win = self.open()
        win.month_page.run_audit()
        self.assertIn("No book set", win.month_page.audit.status.text())

    def test_wizard_card_details_step(self):
        from budgetbuddy.gnucash import Book
        from budgetbuddy.ui.wizard import GnuCashWizard

        path, _chk, _power = self._fixture()
        c = sqlite3.connect(path)
        c.execute("INSERT INTO transactions VALUES ('pay1', '2026-01-07 10:59:00', '2026-01-07 11:00:00', 'VISA PAY')")
        c.execute("INSERT INTO splits VALUES ('pay1a', 'pay1', 'bank', -30000, 100, -30000, 100)")
        c.execute("INSERT INTO splits VALUES ('pay1b', 'pay1', 'visa', 30000, 100, 30000, 100)")
        c.commit()
        c.close()
        win = self.open()
        win.selected_month = "2026-02"
        book = Book(str(path))
        wiz = GnuCashWizard(win, book, "2026-02")
        picked = [a for a in book.step1_accounts() if a.guid == "visa"]
        wiz.step1_details(picked)
        wiz.next_button.click()
        cards = [e for e in self.store.entities() if e.kind == "card"]
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].due_day, 7)
        chk = next(e for e in self.store.entities() if e.kind == "checking")
        self.assertEqual(cards[0].pay_from, chk.id)
        self.assertEqual(wiz.next_button.text(), "Import")  # on to step 2 in the same window
        wiz.reject()


class WizardStep2Tests(QtCase):
    month = "2026-03"

    def setUp(self):
        super().setUp()
        from budgetbuddy.gnucash import Book
        from tests.test_audit import _BookWriter

        path = Path(self.tmp.name) / "book.gnucash"
        w = _BookWriter(path)
        for m in ("2026-01", "2026-02", "2026-03"):
            w.tx(f"{m}-10", "Netflix", ("visa", -1599), ("food", 1599))
            w.tx(f"{m}-07", "VISA PAY", ("bank", -1599), ("visa", 1599))
        w.close()
        self.book = Book(str(path))
        self.addCleanup(self.book.close)
        t = {x.name: x.id for x in self.store.types()}
        self.chk = self.store.add_entity({"type_id": t["Checking Account"], "name": "Checking",
                                          "start_month": "2026-01", "balance": "0", "balance_as_of": "2026-01",
                                          "gnucash_account": "bank"})

    def test_ctrl_a_does_nothing_on_cards_page(self):
        from budgetbuddy.ui.wizard import GnuCashWizard

        win = self.open()
        wiz = GnuCashWizard(win, self.book, "2026-03")
        picked = [a for a in self.book.step1_accounts() if a.guid == "visa"]
        wiz.step1_details(picked)
        wiz._select_all()  # must not touch step 1's (gone) table
        wiz.reject()

    def test_step2_requires_a_pick_for_unlinked_source(self):
        from budgetbuddy.ui.wizard import GnuCashWizard, set_ticks

        win = self.open()
        wiz = GnuCashWizard(win, self.book, "2026-03")
        wiz.step2()
        tree = wiz.items
        self.assertEqual(tree.topLevelItem(0).text(5), "— pick —")
        tree.setCurrentItem(tree.topLevelItem(0))
        set_ticks(tree, True)
        wiz.next_button.click()
        self.assertFalse([e for e in self.store.entities() if e.kind == "expense"])
        self.assertIn("Pick Pay from", wiz.err.text())
        wiz.pick_box.setCurrentIndex(0)
        wiz.set_pick()
        self.assertEqual(tree.topLevelItem(0).text(5), "Checking")
        wiz.next_button.click()
        (exp,) = [e for e in self.store.entities() if e.kind == "expense"]
        self.assertEqual(exp.pay_from, self.chk.id)
        self.assertTrue(self.prompts.infos)


if __name__ == "__main__":
    unittest.main()
