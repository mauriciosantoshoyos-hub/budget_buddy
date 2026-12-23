"""Review fixes: Month/Settings UI, dialogs, tkui and the spreadsheet import."""

import contextlib
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from budgetbuddy.db import create_new_db
from budgetbuddy.errors import ValidationError
from budgetbuddy.model import Store
from budgetbuddy.prefs import default_prefs
from budgetbuddy.sheet_import import (
    _day,
    amount_problem,
    apply_plan,
    parse_sheet,
    plan_from_file,
    read_ods,
    year_from_name,
)
from budgetbuddy.ui.dialogs import parse_year
from budgetbuddy.ui.main import audit_setting_texts, skipped_text
from budgetbuddy.ui.month_tab import sections_with, step_buttons_enabled
from tests.test_gui import _has_display, _walk
from tests.test_sheet_import import HEAD, _cell, _month, _ods

_XML_HEAD = (
    '<?xml version="1.0"?><office:document-content '
    'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
    "<office:body><office:spreadsheet>"
)
_XML_TAIL = "</office:spreadsheet></office:body></office:document-content>"


def _row(cells, repeat=1):
    attr = f' table:number-rows-repeated="{repeat}"' if repeat > 1 else ""
    return f"<table:table-row{attr}>" + "".join(_cell(v) for v in cells) + "</table:table-row>"


def _raw_ods(path, sheet, rows_xml):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("content.xml", f'{_XML_HEAD}<table:table table:name="{sheet}">{rows_xml}</table:table>{_XML_TAIL}')


class _Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        old = {k: os.environ.get(k) for k in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME")}

        def put_back():
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

        self.addCleanup(put_back)
        for var, sub in (("XDG_DATA_HOME", "d"), ("XDG_CONFIG_HOME", "c"), ("XDG_STATE_HOME", "s")):
            os.environ[var] = str(Path(self.tmp.name) / sub)


class PureHelperTests(unittest.TestCase):
    def test_step_buttons_at_year_bounds(self):
        self.assertEqual(step_buttons_enabled("1900-01"), (False, True))
        self.assertEqual(step_buttons_enabled("2999-12"), (True, False))
        self.assertEqual(step_buttons_enabled("2026-05"), (True, True))
        self.assertEqual(step_buttons_enabled(None), (False, False))

    def test_sections_with_copies_and_defaults_open(self):
        saved = {"checking": False, "bogus": False}
        out = sections_with(saved, {"loans": False, "nope": True})
        self.assertEqual(saved, {"checking": False, "bogus": False})  # input untouched
        self.assertFalse(out["checking"])
        self.assertFalse(out["loans"])
        self.assertTrue(out["income"])
        self.assertNotIn("bogus", out)
        self.assertNotIn("nope", out)
        self.assertTrue(all(sections_with(None, {}).values()))

    def test_skipped_text(self):
        self.assertEqual(skipped_text(()), "")
        text = skipped_text(tuple(f"row {i}" for i in range(10)), limit=3)
        self.assertIn("Not added (10 rows)", text)
        self.assertIn("• row 2", text)
        self.assertNotIn("row 3\n", text)
        self.assertIn("7 more", text)

    def test_audit_setting_texts(self):
        texts = audit_setting_texts(
            {"match_window_days": 5, "tolerance_pct": "10", "tolerance_abs": 250, "stale_months": 3}
        )
        self.assertEqual(texts, {"match_window_days": "5", "tolerance_pct": "10",
                                 "tolerance_abs": "2.50", "stale_months": "3"})

    def test_parse_year(self):
        self.assertEqual(parse_year(" 2026 "), 2026)
        for bad in ("", "26", "1899", "3000", "20x6", "-2026"):
            self.assertIsNone(parse_year(bad), bad)

    def test_year_from_name(self):
        self.assertEqual(year_from_name("2026_budget.ods"), 2026)
        self.assertEqual(year_from_name("/x/budget-1999.ods"), 1999)
        self.assertIsNone(year_from_name("budget.ods"))
        self.assertIsNone(year_from_name("budget_123456.ods"))

    def test_amount_problem(self):
        self.assertIsNone(amount_problem(0))
        self.assertIsNone(amount_problem(99_999_999_999))
        self.assertIn("negative", amount_problem(-2000))
        self.assertIn("over", amount_problem(100_000_000_000))

    def test_day_reads_iso_dates(self):
        self.assertEqual(_day("2026-01-15"), 15)
        self.assertEqual(_day("2026-01-07T00:00:00"), 7)
        self.assertEqual(_day("9"), 9)
        self.assertIsNone(_day("Monday"))


class SheetImportReviewTests(_Env):
    def setUp(self):
        super().setUp()
        self.store = Store(create_new_db())
        self.addCleanup(self.store.conn.close)

    def by_name(self):
        return {e.name: e for e in self.store.entities()}

    def test_repeated_identical_rows_are_all_read(self):
        path = Path(self.tmp.name) / "2026_b.ods"
        rows = _row(HEAD) + _row(["Coffee", 5, "Bank", "Paid", "Food", 3, ""], repeat=2)
        _raw_ods(path, "January", rows)
        self.assertEqual(len(read_ods(path)["January"]), 3)
        apply_plan(self.store, plan_from_file(path, self.store))
        names = sorted(e.name for e in self.store.entities() if e.kind == "expense")
        self.assertEqual(names, ["Coffee", "Coffee 2"])

    def test_negative_and_huge_amounts_are_skipped_with_reason(self):
        rows, skipped = parse_sheet([HEAD, ["Refund", "-20", "Bank"], ["Huge", "1000000000", "Bank"],
                                     ["Ok", "3", "Bank"]])
        self.assertEqual([r.name for r in rows], ["Ok"])
        self.assertEqual(len(skipped), 2)
        self.assertTrue(skipped[0].startswith("Refund: "))
        path = Path(self.tmp.name) / "2026_b.ods"
        _ods(path, {"January": _month(80, extra=[["Refund", -20, "Bank", "", "", 1, ""]])})
        plan = plan_from_file(path, self.store)
        self.assertEqual(plan.skipped, ("January: Refund: -$20.00 is negative (amounts are $0 or more)",))
        apply_plan(self.store, plan)
        self.assertNotIn("Refund", self.by_name())

    def test_card_named_only_in_pay_from_is_not_also_checking(self):
        path = Path(self.tmp.name) / "2026_b.ods"
        _ods(path, {"January": _month(80, extra=[["Netflix", 15, "Visa CC", "", "Media", 9, ""]])})
        apply_plan(self.store, plan_from_file(path, self.store))
        e = self.by_name()
        self.assertEqual([x.kind for x in self.store.entities() if x.name == "Visa CC"], ["card"])
        self.assertEqual(e["Netflix"].pay_from, e["Visa CC"].id)

    def test_loan_with_a_zero_month_stays_one_loan(self):
        path = Path(self.tmp.name) / "2026_b.ods"
        loan = ["Car", 0, "Bank", "Paid", "Debt", 4, "6%"]
        _ods(path, {
            "January": _month(80, extra=[["Car", 300, "Bank", "Paid", "Debt", 4, "6%"]]),
            "February": _month(80, extra=[loan]),
            "March": _month(80, extra=[["Car", 300, "Bank", "Due", "Debt", 4, "6%"]]),
            "April": _month(80, extra=[loan]),  # paid off: ends in March
        })
        apply_plan(self.store, plan_from_file(path, self.store))
        cars = [x for x in self.store.entities() if x.name.startswith("Car")]
        self.assertEqual(len(cars), 1)
        car = cars[0]
        self.assertEqual((car.kind, car.start_month, car.end_month), ("loan", "2026-01", "2026-03"))
        self.assertEqual([self.store.amount_in_effect(car.id, m) for m in ("2026-01", "2026-02", "2026-03")],
                         [30000, 0, 30000])

    def test_no_year_in_name_is_refused_without_reading_the_clock(self):
        path = Path(self.tmp.name) / "budget.ods"
        _ods(path, {"March": _month(80)})
        with self.assertRaises(ValidationError):
            plan_from_file(path, self.store)
        self.assertEqual(plan_from_file(path, self.store, 2031).first, "2031-03")

    def test_date_typed_due_date_gives_its_day(self):
        path = Path(self.tmp.name) / "2026_b.ods"
        date_cell = ('<table:table-cell office:value-type="date" office:date-value="2026-01-17">'
                     "<text:p>Jan 17</text:p></table:table-cell>")
        row = ("<table:table-row>" + "".join(_cell(v) for v in ["Water", 40, "Bank", "Due", "Utilities"])
               + date_cell + "</table:table-row>")
        _raw_ods(path, "January", _row(HEAD) + row)
        apply_plan(self.store, plan_from_file(path, self.store))
        self.assertEqual(self.by_name()["Water"].due_day, 17)

    def test_failed_apply_keeps_nothing(self):
        path = Path(self.tmp.name) / "2026_b.ods"
        _ods(path, {"January": _month(80)})
        plan = plan_from_file(path, self.store)
        real = self.store.add_entity
        calls = []

        def flaky(fields):
            calls.append(fields["name"])
            if len(calls) == 3:
                raise ValidationError("boom")
            return real(fields)

        with mock.patch.object(self.store, "add_entity", side_effect=flaky), self.assertRaises(ValidationError):
            apply_plan(self.store, plan)
        self.assertEqual(self.store.entities(), [])
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM amount_history").fetchone()[0], 0)


@unittest.skipUnless(_has_display(), "no display")
class TkuiTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk

        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    def test_theme_manager_takes_app_bounds(self):
        from tkui import ThemeManager

        mgr = ThemeManager(self.root, theme="house-light", size=28, min_size=8, max_size=32)
        self.assertEqual(mgr.size, 28)
        mgr.apply(size=40)
        self.assertEqual(mgr.size, 32)
        self.assertEqual(ThemeManager(self.root, theme="house-light", size=28).size, 22)  # library default

    def test_worker_keeps_polling_after_a_failing_callback(self):
        from tkui import Worker

        worker = Worker(self.root, interval=5)
        self.addCleanup(worker.close)
        got = []

        def bad():
            raise RuntimeError("bad callback")

        with mock.patch.object(self.root, "report_callback_exception") as report:
            worker.post(bad)
            worker.post(got.append, 1)
            for _ in range(40):
                self.root.update()
                if got and report.called:
                    break
                self.root.after(5)
            worker.post(got.append, 2)
            for _ in range(40):
                self.root.update()
                if len(got) == 2:
                    break
                self.root.after(5)
        self.assertEqual(got, [1, 2])
        self.assertTrue(report.called)


@unittest.skipUnless(_has_display(), "no display")
class MainWindowReviewTests(_Env):
    def setUp(self):
        super().setUp()
        self._dialog_errors = []
        self.addCleanup(lambda: self.assertEqual(self._dialog_errors, []))

    def _open(self, **prefs_over):
        import tkinter as tk

        from budgetbuddy.db import InstanceLock
        from budgetbuddy.ui.main import MainWindow

        self.conn = create_new_db()
        self.lock = InstanceLock()
        self.lock.acquire()
        self.root = tk.Tk()
        prefs = default_prefs()
        prefs["last_viewed_month"] = "2026-01"
        prefs.update(prefs_over)
        self.win = MainWindow(self.root, self.conn, prefs, self.lock)
        self.root.update_idletasks()
        self.addCleanup(self._close)
        return self.win

    def _close(self):
        from tkinter import TclError

        with contextlib.suppress(TclError):
            self.win.close()
        with contextlib.suppress(TclError):
            self.root.destroy()

    def _fixture(self):
        store = self.win.store
        t = {x.name: x.id for x in store.types()}
        chk = store.add_entity({"type_id": t["Checking Account"], "name": "Main Bank", "start_month": "2026-01",
                                "balance": "1000", "balance_as_of": "2026-01"})
        card = store.add_entity({"type_id": t["Credit Card"], "name": "Amex", "start_month": "2026-01",
                                 "balance": "0", "balance_as_of": "2026-01", "apr": "20", "due_day": "5",
                                 "pay_from": chk.id})
        rent = store.add_entity({"type_id": t["Monthly Expense"], "name": "Rent", "start_month": "2026-01",
                                 "amount": "900", "due_day": "1", "pay_from": chk.id})
        self.win.month_pane.refresh()
        return chk, card, rent

    def _row_of(self, eid):
        pane = self.win.month_pane
        return next(iid for iid, e in pane._entity_ids.items() if e == eid)

    def _focus(self, widget):
        widget.focus_force()
        self.root.update()

    def _with_dialog(self, action):
        """Run ``action(toplevel)`` once a new dialog is showing.

        A failing action closes the dialog (so the test can't hang) and its
        error is checked when the test ends.
        """
        import tkinter as tk

        before = {str(w) for w in _walk(self.root) if isinstance(w, tk.Toplevel)}

        def poll():
            tops = [w for w in _walk(self.root) if isinstance(w, tk.Toplevel) and str(w) not in before]
            if not (tops and tops[-1].winfo_viewable()):
                self.root.after(20, poll)
                return
            try:
                action(tops[-1])
            except Exception as exc:  # noqa: BLE001 - reported by the test
                self._dialog_errors.append(exc)
                tops[-1].destroy()

        self.root.after(20, poll)

    # 1
    def test_nested_modal_keeps_grab_and_blocks_shortcuts(self):
        import tkinter as tk

        from budgetbuddy.ui.dialogs import begin_modal, wait_modal

        win = self._open()
        self.assertFalse(win._modal_open())
        outer = tk.Toplevel(self.root)
        begin_modal(outer, self.root)
        self.root.update()
        self.assertTrue(win._modal_open())
        inner = tk.Toplevel(outer)
        self.root.after(150, inner.destroy)
        wait_modal(outer, inner)
        self.assertEqual(self.root.grab_current(), outer)
        self.assertTrue(win._modal_open())
        with mock.patch.object(win.undo, "undo") as undo:
            self.assertEqual(win._on_undo(), "break")
        undo.assert_not_called()
        outer.destroy()

    # 2
    def test_ctrl_n_on_table_adds_not_notes(self):
        win = self._open()
        self._fixture()
        pane = win.month_pane
        pane.tree.selection_set(self._row_of(win.store.entities()[-1].id))
        self._focus(pane.tree)
        with mock.patch.object(pane, "add") as add, mock.patch.object(pane, "notes") as notes:
            pane.tree.event_generate("<Control-n>", when="now")
            self.root.update()
        add.assert_called_once()
        notes.assert_not_called()
        with mock.patch.object(pane, "notes") as notes:
            pane.tree.event_generate("<KeyPress-n>", when="now")
        notes.assert_called_once()

    # 3
    def test_ctrl_enter_in_text_saves_without_newline(self):
        import tkinter as tk

        from budgetbuddy.ui.dialogs import bind_dialog_keys

        self._open()
        top = tk.Toplevel(self.root)
        text = tk.Text(top)
        text.pack()
        text.insert("1.0", "conf 12")
        seen = []
        bind_dialog_keys(top, lambda: seen.append(text.get("1.0", "end-1c")), top.destroy)
        self._focus(text)
        text.event_generate("<Control-Return>", when="now")
        self.assertEqual(seen, ["conf 12"])
        self.assertEqual(text.get("1.0", "end-1c"), "conf 12")
        top.destroy()

    # 4
    def test_deactivate_with_blank_month_is_refused(self):
        from tkinter import ttk

        win = self._open()
        _chk, _card, rent = self._fixture()
        pane = win.month_pane
        pane.tree.selection_set(self._row_of(rent.id))
        errors = []

        def act(top):
            entry = next(w for w in _walk(top) if isinstance(w, ttk.Entry))
            entry.delete(0, "end")
            next(w for w in _walk(top) if isinstance(w, ttk.Button) and w.cget("text") == "Deactivate").invoke()
            errors.extend(w.cget("text") for w in _walk(top) if isinstance(w, ttk.Label) and "YYYY-MM" in
                          str(w.cget("text")) and "Month must" in str(w.cget("text")))
            top.destroy()

        self._with_dialog(act)
        pane.deactivate()
        self.assertTrue(errors)
        self.assertIsNone(win.store.entity(rent.id).end_month)
        self.assertFalse(win.undo.can_undo())

        win.store.update_entity(rent.id, {"end_month": "2026-06"}, selected_month="2026-01")

        def blank_again(top):
            next(w for w in _walk(top) if isinstance(w, ttk.Entry)).delete(0, "end")
            next(w for w in _walk(top) if isinstance(w, ttk.Button) and w.cget("text") == "Deactivate").invoke()
            top.destroy()

        self._with_dialog(blank_again)
        pane.deactivate()
        self.assertEqual(win.store.entity(rent.id).end_month, "2026-06")  # not reactivated

    # 5
    def test_settings_fields_reload_after_reset(self):
        win = self._open()
        var, _ = win._settings_vars["match_window_days"]
        var.set("7")
        win._save_audit_setting("match_window_days")
        win.book_var.set("/tmp/x.gnucash")
        win.store.update_settings(gnucash_book="/tmp/x.gnucash")
        with mock.patch("tkinter.messagebox.askyesno", return_value=True), \
             mock.patch("tkinter.messagebox.showinfo"):
            win._reset_all()
        stored = win.store.settings()
        self.assertEqual(stored["match_window_days"], 5)  # Reset puts the default back
        self.assertEqual(var.get(), "5")
        self.assertEqual(win._settings_vars["match_window_days"][1], "5")
        self.assertEqual(win.book_var.get(), stored.get("gnucash_book") or "")
        var.set("7")  # typing the old value again saves it
        win._save_audit_setting("match_window_days")
        self.assertEqual(win.store.settings()["match_window_days"], 7)

    # 6
    def test_alt_arrows_step_month_only_and_only_on_month_tab(self):
        win = self._open()
        self._fixture()
        pane = win.month_pane
        pane.tree.selection_set("checking")
        pane.tree.focus("checking")
        self._focus(pane.tree)
        pane.tree.event_generate("<Alt-Left>", when="now")
        self.assertEqual(win.selected_month, "2025-12")
        win.month_pane._set_month("2026-01")
        pane.tree.selection_set("checking")
        pane.tree.focus("checking")
        self._focus(pane.tree)
        pane.tree.event_generate("<Alt-Right>", when="now")
        self.assertEqual(win.selected_month, "2026-02")
        self.assertTrue(pane.tree.item("checking", "open"))
        win.notebook.select(2)
        self.root.update()
        self.assertEqual(win._month_step(1), "break")
        self.assertEqual(win.selected_month, "2026-02")

    # 7
    def test_saved_text_size_fits_empty_table_at_startup(self):
        win = self._open(text_size=24)
        tree = win.month_pane.tree
        before = {c: tree.column(c, "width") for c in tree["columns"]}
        win.month_pane._fit_columns()
        self.assertEqual(before, {c: tree.column(c, "width") for c in tree["columns"]})

    # 8
    def test_section_open_state_is_remembered(self):
        from budgetbuddy.prefs import load_prefs

        win = self._open()
        self._fixture()
        pane = win.month_pane
        pane.collapse_all()
        self.assertFalse(load_prefs()["sections_open"]["checking"])
        pane.refresh()
        self.assertFalse(pane.tree.item("checking", "open"))
        pane.tree.focus("checking")
        pane.tree.event_generate("<<TreeviewOpen>>", when="now")
        self.assertTrue(load_prefs()["sections_open"]["checking"])
        self.assertFalse(load_prefs()["sections_open"]["spent_from_checking"])
        pane.expand_all()
        self.assertTrue(all(load_prefs()["sections_open"][k] for k in pane.tree.get_children()))

    def test_saved_closed_section_starts_closed(self):
        sections = dict(default_prefs()["sections_open"], checking=False)
        win = self._open(sections_open=sections)
        self._fixture()
        self.assertFalse(win.month_pane.tree.item("checking", "open"))
        self.assertTrue(win.month_pane.tree.item("spent_from_checking", "open"))

    # 9
    def test_ctrl_shift_a_toggles_audit_panel(self):
        win = self._open()
        pane = win.month_pane
        shown = lambda: str(pane.audit.frame) in pane.split.panes()
        self.assertFalse(shown())
        self._focus(pane.tree)
        pane.tree.event_generate("<Control-Shift-KeyPress-A>", when="now")
        self.assertTrue(shown())
        pane.tree.event_generate("<Control-Shift-KeyPress-A>", when="now")
        self.assertFalse(shown())
        win.notebook.select(1)
        self.root.update()
        win._toggle_audit()
        self.assertFalse(shown())

    # 10
    def test_failed_sheet_import_restores_and_shows_message(self):
        from tests.test_sheet_import import _month as month_rows

        win = self._open()
        path = Path(self.tmp.name) / "2026_budget.ods"
        _ods(path, {"January": month_rows(80)})
        real = win.store.add_entity
        calls, errors = [], []

        def flaky(fields):
            calls.append(1)
            if len(calls) == 3:
                raise ValidationError("Name is too long.")
            return real(fields)

        with mock.patch("tkinter.filedialog.askopenfilename", return_value=str(path)), \
             mock.patch("tkinter.messagebox.askokcancel", return_value=True), \
             mock.patch("tkinter.messagebox.showerror", side_effect=lambda *a, **k: errors.append(a[1])), \
             mock.patch.object(win.store, "add_entity", side_effect=flaky):
            win._import_sheet()
        self.assertEqual(errors, ["Name is too long."])
        self.assertEqual(win.store.entities(), [])

    # 17
    def test_sheet_import_asks_for_year_when_name_has_none(self):
        from tests.test_sheet_import import _month as month_rows

        win = self._open()
        path = Path(self.tmp.name) / "budget.ods"
        _ods(path, {"March": month_rows(80)})
        with mock.patch("tkinter.filedialog.askopenfilename", return_value=str(path)), \
             mock.patch("budgetbuddy.ui.main.ask_year", return_value=None) as ask, \
             mock.patch("tkinter.messagebox.askokcancel") as confirm:
            win._import_sheet()
        ask.assert_called_once()
        confirm.assert_not_called()
        with mock.patch("tkinter.filedialog.askopenfilename", return_value=str(path)), \
             mock.patch("budgetbuddy.ui.main.ask_year", return_value=2030), \
             mock.patch("tkinter.messagebox.askokcancel", return_value=True), \
             mock.patch("tkinter.messagebox.showinfo"):
            win._import_sheet()
        self.assertEqual(win.selected_month, "2030-03")

    # 11
    def test_settings_tab_scrolls(self):
        import tkinter as tk

        win = self._open()
        widget, chain = win._settings_shortcuts, []
        while widget is not None:
            chain.append(widget)
            widget = widget.master
        self.assertTrue(any(isinstance(w, tk.Canvas) for w in chain))

    # 12
    def test_text_size_runs_to_32(self):
        win = self._open(text_size=28)
        self.assertEqual(win.manager.size, 28)
        win._bump_text(10)
        self.assertEqual(win.manager.size, 32)
        self.assertTrue(win.size_btns.larger.instate(["disabled"]))
        self.assertEqual(win.prefs["text_size"], 32)

    # 19
    def test_step_buttons_disable_at_year_bound(self):
        win = self._open()
        win.month_pane._set_month("2999-12")
        self.assertTrue(win.month_pane.btn_next.instate(["disabled"]))
        self.assertFalse(win.month_pane.btn_prev.instate(["disabled"]))
        win.month_pane._set_month("2999-11")
        self.assertFalse(win.month_pane.btn_next.instate(["disabled"]))

    def test_delete_used_checking_offers_deactivate(self):
        win = self._open()
        chk, _card, _rent = self._fixture()
        pane = win.month_pane
        pane.tree.selection_set(self._row_of(chk.id))
        with mock.patch("tkinter.messagebox.askyesno", return_value=True) as ask, \
             mock.patch("tkinter.messagebox.showerror") as err, \
             mock.patch.object(pane, "deactivate") as deact:
            pane.delete()
        self.assertIn("Deactivate it instead", ask.call_args[0][1])
        deact.assert_called_once()
        err.assert_not_called()
        self.assertIsNotNone(win.store.entity(chk.id))

    def test_types_cancel_discards_and_save_keeps(self):
        from tkinter import ttk

        win = self._open()
        n = len(win.store.types())

        def add_then(label):
            def act(top):
                entry = next(w for w in _walk(top) if isinstance(w, ttk.Entry))
                entry.insert(0, "Gym Bill")
                next(w for w in _walk(top) if isinstance(w, ttk.Button) and w.cget("text") == "Add").invoke()
                self.assertEqual(len(win.store.types()), n + 1)
                next(w for w in _walk(top) if isinstance(w, ttk.Button) and w.cget("text") == label).invoke()
            return act

        self._with_dialog(add_then("Cancel"))
        win._open_types()
        self.assertEqual(len(win.store.types()), n)
        self.assertFalse(win.undo.can_undo())
        self._with_dialog(add_then("Save"))
        win._open_types()
        self.assertEqual(len(win.store.types()), n + 1)
        self.assertTrue(win.undo.can_undo())

    def test_card_reset_to_auto_button(self):
        from tkinter import ttk

        win = self._open()
        _chk, card, _rent = self._fixture()
        pane = win.month_pane
        states = []

        def look(top):
            btn = next(w for w in _walk(top) if isinstance(w, ttk.Button) and w.cget("text") == "Reset to auto")
            states.append(btn.instate(["disabled"]))
            if not btn.instate(["disabled"]):
                btn.invoke()
                next(w for w in _walk(top) if isinstance(w, ttk.Button) and w.cget("text") == "Save").invoke()
            else:
                top.destroy()

        pane.tree.selection_set(self._row_of(card.id))
        self._with_dialog(look)
        pane.edit()
        self.assertEqual(states, [True])  # on Auto: disabled
        win.store.set_amount(card.id, "2026-01", 5000, always_write=True)
        pane.refresh()
        pane.tree.selection_set(self._row_of(card.id))
        self._with_dialog(look)
        pane.edit()
        self.assertEqual(states, [True, False])
        self.assertIsNone(win.store.amount_in_effect(card.id, "2026-01"))


if __name__ == "__main__":
    unittest.main()
