import contextlib
import os
import tempfile
import time
import unittest
from pathlib import Path

from budgetbuddy import inline
from budgetbuddy.db import create_new_db
from budgetbuddy.errors import ValidationError
from budgetbuddy.model import Store, overlap_warning, shown_together
from budgetbuddy.snapshot import load
from tests.test_gui import _has_display


def _xdg(test):
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    for var, sub in (("XDG_DATA_HOME", "d"), ("XDG_CONFIG_HOME", "c"), ("XDG_STATE_HOME", "s")):
        os.environ[var] = str(Path(tmp.name) / sub)


def _seed(store):
    t = {x.name: x.id for x in store.types()}
    chk = store.add_entity({"type_id": t["Checking Account"], "name": "Main Bank", "start_month": "2026-01",
                            "balance": "1000", "balance_as_of": "2026-01"})
    chk2 = store.add_entity({"type_id": t["Checking Account"], "name": "Ally", "start_month": "2026-01",
                             "balance": "5", "balance_as_of": "2026-01"})
    card = store.add_entity({"type_id": t["Credit Card"], "name": "Amex", "start_month": "2026-01",
                             "balance": "0", "balance_as_of": "2026-01", "apr": "20", "due_day": "5",
                             "pay_from": chk.id})
    rent = store.add_entity({"type_id": t["Monthly Expense"], "name": "Rent", "start_month": "2026-01",
                             "amount": "900", "due_day": "1", "pay_from": chk.id,
                             "notes": "landlord\nsecond line", "category": "Housing"})
    loan = store.add_entity({"type_id": t["Loan"], "name": "Car", "start_month": "2026-01", "amount": "300",
                             "balance": "9000", "balance_as_of": "2026-01", "apr": "5", "due_day": "10",
                             "pay_from": chk.id})
    gym = store.add_entity({"type_id": t["Monthly Expense"], "name": "Gym", "start_month": "2026-01",
                            "amount": "40", "due_day": "3", "pay_from": card.id})
    return t, chk, chk2, card, rent, loan, gym


def _history_rows(store, eid):
    return store.conn.execute(
        "SELECT effective_month, amount FROM amount_history WHERE entity_id=? ORDER BY effective_month", (eid,)
    ).fetchall()


class InlineSaveTests(unittest.TestCase):
    def setUp(self):
        _xdg(self)
        self.conn = create_new_db()
        self.addCleanup(self.conn.close)
        self.store = Store(self.conn)
        self.t, self.chk, self.chk2, self.card, self.rent, self.loan, self.gym = _seed(self.store)

    def save(self, ent, col, text, month="2026-03", fork=None):
        asked = []

        def ask():
            asked.append(True)
            return fork

        res = inline.save(self.store, ent.id, col, text, month, ask)
        return res, asked

    def test_editable_cells_per_kind(self):
        e = inline.editable
        chk, card, rent, loan = (self.store.entity(x.id) for x in (self.chk, self.card, self.rent, self.loan))
        self.assertEqual([e(chk, c) for c in inline.COLUMNS], [True, True, False, False, False])
        self.assertEqual([e(card, c) for c in inline.COLUMNS], [True, True, True, True, False])
        self.assertEqual([e(loan, c) for c in inline.COLUMNS], [True, True, True, True, False])
        self.assertEqual([e(rent, c) for c in inline.COLUMNS], [True, True, True, True, True])
        for col in ("status", "notes"):
            self.assertFalse(e(rent, col))

    def test_amount_edit_writes_selected_month_only_when_changed(self):
        before = _history_rows(self.store, self.rent.id)
        res, _ = self.save(self.rent, "amount", "$900.00")
        self.assertFalse(res.changed)
        self.assertEqual(_history_rows(self.store, self.rent.id), before)
        res, _ = self.save(self.rent, "amount", "1,000")
        self.assertTrue(res.changed)
        self.assertEqual(self.store.amount_in_effect(self.rent.id, "2026-02"), 90000)
        self.assertEqual(self.store.amount_in_effect(self.rent.id, "2026-03"), 100000)

    def test_invalid_amounts_refused_and_nothing_saved(self):
        before = _history_rows(self.store, self.rent.id)
        for text, msg in (("12.345", None), ("-5", None), ("abc", None), ("1000000000", None),
                          ("", "Amount is required.")):
            with self.assertRaises(ValidationError) as cm:
                self.save(self.rent, "amount", text)
            if msg:
                self.assertEqual(str(cm.exception), msg)
        with self.assertRaises(ValidationError) as cm:
            self.save(self.loan, "amount", "")
        self.assertEqual(str(cm.exception), "Payment is required.")
        self.assertEqual(_history_rows(self.store, self.rent.id), before)

    def test_card_blank_on_auto_is_unchanged_typed_overrides_blank_resets(self):
        before = [tuple(r) for r in _history_rows(self.store, self.card.id)]
        self.assertEqual(before, [("2026-01", None)])  # a new card starts on Auto
        start = inline.start_editor(load(self.store), self.store.entity(self.card.id), "amount", "2026-03")
        self.assertEqual((start.text, start.hint), ("", "auto $40.00"))
        res, _ = self.save(self.card, "amount", "")
        self.assertFalse(res.changed)
        self.assertEqual([tuple(r) for r in _history_rows(self.store, self.card.id)], before)
        # A typed amount equal to auto still differs from the stored NULL.
        res, _ = self.save(self.card, "amount", "40")
        self.assertTrue(res.changed)
        self.assertEqual(self.store.amount_in_effect(self.card.id, "2026-03"), 4000)
        self.assertEqual(inline.start_editor(load(self.store), self.store.entity(self.card.id), "amount", "2026-04").text, "$40.00")
        res, _ = self.save(self.card, "amount", "", month="2026-05")
        self.assertTrue(res.changed)
        self.assertEqual([tuple(r) for r in _history_rows(self.store, self.card.id)],
                         [("2026-01", None), ("2026-03", 4000), ("2026-05", None)])

    def test_checking_balance_sets_as_of(self):
        res, _ = self.save(self.chk, "amount", "-12.50")
        self.assertTrue(res.changed)
        chk = self.store.entity(self.chk.id)
        self.assertEqual((chk.balance, chk.balance_as_of), (-1250, "2026-03"))
        res, _ = self.save(self.chk, "amount", "-12.50")
        self.assertFalse(res.changed)
        with self.assertRaises(ValidationError):
            self.save(self.chk, "amount", "")

    def test_name_trim_blank_and_overlap_warning(self):
        with self.assertRaises(ValidationError):
            self.save(self.rent, "name", "   ")
        res, _ = self.save(self.gym, "name", "  rent ")
        self.assertTrue(res.changed)
        self.assertEqual(self.store.entity(self.gym.id).name, "rent")
        self.assertIn("Rent", res.message)
        self.assertIsNotNone(overlap_warning(self.store, self.rent.id))

    def test_yearly_same_name_in_different_months_is_not_an_overlap(self):
        a = self.store.add_entity({"type_id": self.t["Yearly Expense"], "name": "Tax", "start_month": "2026-01",
                                   "amount": "10", "due_day": "1", "due_month": "3", "pay_from": self.chk.id})
        b = self.store.add_entity({"type_id": self.t["Yearly Expense"], "name": "tax", "start_month": "2026-01",
                                   "amount": "10", "due_day": "1", "due_month": "4", "pay_from": self.chk.id})
        self.assertFalse(shown_together(self.store.entity(a.id), self.store.entity(b.id)))
        self.assertIsNone(overlap_warning(self.store, a.id))
        # A monthly one is shown in March with the first.
        self.save(self.gym, "name", "TAX")
        self.assertEqual([e.id for e in self.store.overlaps_for(a.id)], [self.gym.id])
        # Shared range Apr 2026–Feb 2027 never includes March: no overlap.
        self.conn.execute("UPDATE entities SET start_month='2026-04' WHERE id=?", (self.gym.id,))
        self.conn.execute("UPDATE entities SET end_month='2027-02' WHERE id=?", (a.id,))
        self.assertFalse(shown_together(self.store.entity(a.id), self.store.entity(self.gym.id)))
        self.conn.execute("UPDATE entities SET end_month='2027-03' WHERE id=?", (a.id,))
        self.assertTrue(shown_together(self.store.entity(a.id), self.store.entity(self.gym.id)))

    def test_day_validation_and_past_months_question(self):
        with self.assertRaises(ValidationError) as cm:
            self.save(self.rent, "day", "32")
        self.assertEqual(str(cm.exception), "Due day must be 1–31.")
        # Cancelling the question aborts the edit.
        res, asked = self.save(self.rent, "day", "15", fork=None)
        self.assertEqual((res.changed, asked), (False, [True]))
        self.assertEqual(self.store.entity(self.rent.id).due_day, 1)
        res, _ = self.save(self.rent, "day", "15", fork="everywhere")
        self.assertTrue(res.changed)
        self.assertEqual(self.store.entity(self.rent.id).due_day, 15)
        res, _ = self.save(self.rent, "day", "20", fork="from")
        self.assertTrue(res.changed)
        old = self.store.entity(self.rent.id)
        self.assertEqual((old.due_day, old.end_month), (15, "2026-02"))
        copy = next(e for e in self.store.entities() if e.name == "Rent" and e.id != self.rent.id)
        self.assertEqual((copy.due_day, copy.start_month), (20, "2026-03"))

    def test_no_question_in_start_month_or_for_accounts(self):
        res, asked = self.save(self.rent, "day", "7", month="2026-01")
        self.assertEqual((res.changed, asked), (True, []))
        res, asked = self.save(self.loan, "day", "11")
        self.assertEqual((res.changed, asked), (True, []))

    def test_pay_choices_and_card_switch_asks(self):
        rent = self.store.entity(self.rent.id)
        labels = [lbl for _i, lbl in inline.pay_choices(load(self.store), rent, "2026-03")]
        self.assertEqual(labels, ["Ally", "Amex (credit card)", "Main Bank"])
        with self.assertRaises(ValidationError):
            self.save(self.rent, "pay", "Nope")
        res, asked = self.save(self.rent, "pay", "Ally")  # checking -> checking: no question
        self.assertEqual((res.changed, asked), (True, []))
        res, asked = self.save(self.rent, "pay", "Amex (credit card)", fork="everywhere")
        self.assertEqual((res.changed, asked), (True, [True]))
        self.assertEqual(self.store.entity(self.rent.id).pay_from, self.card.id)
        loan = self.store.entity(self.loan.id)
        self.assertEqual([lbl for _i, lbl in inline.pay_choices(load(self.store), loan, "2026-03")], ["Ally", "Main Bank"])

    def test_category(self):
        res, _ = self.save(self.rent, "detail", " Home ")
        self.assertTrue(res.changed)
        self.assertEqual(self.store.entity(self.rent.id).category, "Home")
        res, _ = self.save(self.rent, "detail", "Home")
        self.assertFalse(res.changed)
        with self.assertRaises(ValidationError):
            self.save(self.chk, "detail", "x")

    def test_month_rows_name_overlaps(self):
        from budgetbuddy.monthview import build_month

        self.save(self.gym, "name", "Rent")
        rows = [r for rs in build_month(load(self.store), "2026-03").rows.values() for r in rs]
        marked = {r.entity.id: r.overlap_with for r in rows if r.overlap}
        self.assertEqual(set(marked), {self.rent.id, self.gym.id})
        self.assertIn("Rent (Monthly Expense, from 2026-01)", marked[self.rent.id][0])


@unittest.skipUnless(_has_display(), "no display")
class InlineGuiTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk

        from budgetbuddy.db import InstanceLock
        from budgetbuddy.prefs import default_prefs
        from budgetbuddy.ui.main import MainWindow

        _xdg(self)
        self.conn = create_new_db()
        self.store = Store(self.conn)
        self.t, self.chk, self.chk2, self.card, self.rent, self.loan, self.gym = _seed(self.store)
        self.lock = InstanceLock()
        self.lock.acquire()
        self.root = tk.Tk()
        self.root.geometry("1400x900")
        prefs = default_prefs()
        prefs["last_viewed_month"] = "2026-01"
        self.win = MainWindow(self.root, self.conn, prefs, self.lock)
        self.pane = self.win.month_pane
        self.root.update()

    def tearDown(self):
        from tkinter import TclError

        with contextlib.suppress(TclError):
            self.win.close()
        with contextlib.suppress(TclError):
            self.root.destroy()

    def iid(self, eid):
        return next(i for i, e in self.pane._entity_ids.items() if e == eid)

    def f2(self, eid):
        self.pane.tree.selection_set(self.iid(eid))
        self.pane.tree.focus_set()
        self.pane._inline_amount()
        self.root.update()
        self.assertIsNotNone(self.pane._editor)
        return self.pane._editor

    def type_into(self, editor, text):
        editor.widget.delete(0, "end")
        editor.widget.insert(0, text)

    def test_f2_commit_writes_one_undo_step(self):
        ed = self.f2(self.rent.id)
        self.assertEqual(ed.text(), "$900.00")
        self.type_into(ed, "950")
        ed.widget.event_generate("<Return>")
        self.root.update()
        self.assertIsNone(self.pane._editor)
        self.assertEqual(self.store.amount_in_effect(self.rent.id, "2026-01"), 95000)
        self.assertEqual(self.pane.tree.set(self.iid(self.rent.id), "amount"), "$950.00")
        self.assertEqual(self.pane._selected_entity_id(), self.rent.id)
        self.assertTrue(self.win.undo.undo())
        self.assertEqual(self.store.amount_in_effect(self.rent.id, "2026-01"), 90000)
        self.assertFalse(self.win.undo.can_undo())

    def test_unchanged_commit_adds_no_undo_step(self):
        ed = self.f2(self.rent.id)
        ed.widget.event_generate("<Return>")
        self.root.update()
        self.assertFalse(self.win.undo.can_undo())

    def test_escape_and_focus_out_cancel(self):
        ed = self.f2(self.rent.id)
        self.type_into(ed, "1")
        ed.widget.event_generate("<Escape>")
        self.root.update()
        self.assertIsNone(self.pane._editor)
        ed = self.f2(self.rent.id)
        self.type_into(ed, "2")
        self.win.notebook.focus_set()
        self.root.update()
        self.root.update()
        self.assertIsNone(self.pane._editor)
        self.assertEqual(self.store.amount_in_effect(self.rent.id, "2026-01"), 90000)
        self.assertFalse(self.win.undo.can_undo())

    def test_invalid_input_keeps_editor_with_message(self):
        ed = self.f2(self.rent.id)
        self.type_into(ed, "12.345")
        ed.widget.event_generate("<Return>")
        self.root.update()
        self.assertIs(self.pane._editor, ed)
        self.assertTrue(ed.error.cget("text"))
        self.assertTrue(ed.error.winfo_ismapped())
        self.assertEqual(self.store.amount_in_effect(self.rent.id, "2026-01"), 90000)
        self.assertFalse(self.win.undo.can_undo())

    def test_card_reset_to_auto_is_one_undo_step(self):
        self.store.set_amount(self.card.id, "2026-01", 7000, always_write=True)
        self.conn.commit()
        self.pane.refresh()
        ed = self.f2(self.card.id)
        self.assertEqual(ed.text(), "$70.00")
        self.assertIsNotNone(ed.hint_label)
        self.type_into(ed, "")
        ed.widget.event_generate("<Return>")
        self.root.update()
        self.assertIsNone(self.store.amount_in_effect(self.card.id, "2026-01"))
        self.assertEqual(self.pane.tree.set(self.iid(self.card.id), "amount"), "$40.00")
        self.win.undo.undo()
        self.assertEqual(self.store.amount_in_effect(self.card.id, "2026-01"), 7000)

    def test_double_click_opens_edit_dialog_not_cell_editor(self):
        opened = []
        self.pane.edit = lambda *_a: opened.append(self.pane._selected_entity_id())
        iid = self.iid(self.rent.id)
        x, y, w, h = self.pane.tree.bbox(iid, "#2")

        class Ev:
            pass

        ev = Ev()
        ev.x, ev.y = x + w // 2, y + h // 2
        self.pane._on_double(ev)
        self.root.update()
        self.assertIsNone(self.pane._editor)
        self.assertEqual(opened, [self.rent.id])

    def test_not_editable_cells(self):
        self.assertFalse(self.pane.begin_edit(self.iid(self.chk.id), "pay"))
        self.assertFalse(self.pane.begin_edit(self.iid(self.chk.id), "day"))
        self.assertFalse(self.pane.begin_edit(self.iid(self.card.id), "detail"))
        self.assertFalse(self.pane.begin_edit(self.iid(self.rent.id), "status"))
        section = self.pane.tree.parent(self.iid(self.rent.id))
        self.assertFalse(self.pane.begin_edit(section, "name"))
        self.assertIsNone(self.pane._editor)

    def test_pay_combobox_commits_on_pick(self):
        self.assertTrue(self.pane.begin_edit(self.iid(self.rent.id), "pay"))
        ed = self.pane._editor
        self.assertEqual(str(ed.widget.cget("state")), "readonly")
        self.assertEqual(list(ed.widget.cget("values")), ["Ally", "Amex (credit card)", "Main Bank"])
        ed.widget.set("Ally")
        ed.widget.event_generate("<<ComboboxSelected>>")
        self.root.update()
        self.assertEqual(self.store.entity(self.rent.id).pay_from, self.chk2.id)

    def wait_tip(self, timeout=2.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.root.update()
            if self.pane.cell_tip.text():
                return self.pane.cell_tip.text()
            time.sleep(0.02)
        return None

    def test_notes_tooltip_on_selection_and_hover(self):
        self.root.deiconify()
        self.root.update()
        iid = self.iid(self.rent.id)
        self.pane.tree.selection_set(iid)
        self.assertEqual(self.wait_tip(), "Always: landlord")
        self.pane.cell_tip.hide()
        x, y, w, h = self.pane.tree.bbox(iid, "#7")

        class Ev:
            pass

        ev = Ev()
        ev.x, ev.y = x + w // 2, y + h // 2
        self.pane._hover(ev)
        self.assertEqual(self.wait_tip(), "Always: landlord")

    def test_overlap_tooltip_on_name(self):
        self.root.update()
        self.store.update_entity(self.gym.id, {"name": "rent"}, selected_month="2026-01")
        self.pane.refresh()
        iid = self.iid(self.gym.id)
        self.assertTrue(self.pane.tree.set(iid, "name").startswith("⚠ "))
        x, y, w, h = self.pane.tree.bbox(iid, "#1")

        class Ev:
            pass

        ev = Ev()
        ev.x, ev.y = x + w // 2, y + h // 2
        self.pane._hover(ev)
        tip = self.wait_tip()
        self.assertIn("Rent (Monthly Expense, from 2026-01)", tip)


if __name__ == "__main__":
    unittest.main()
