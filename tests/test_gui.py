import contextlib
import os
import unittest

from budgetbuddy.prefs import default_prefs


def _walk(widget):
    yield widget
    for child in widget.winfo_children():
        yield from _walk(child)


def _has_display() -> bool:
    if not os.environ.get("DISPLAY"):
        return False
    try:
        import tkinter as tk
    except ImportError:
        return False
    try:
        root = tk.Tk()
        root.withdraw()
        root.update_idletasks()
        root.destroy()
        return True
    except tk.TclError:
        return False


@unittest.skipUnless(_has_display(), "no display")
class GuiTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        import tkinter as tk
        from pathlib import Path

        from budgetbuddy.db import InstanceLock, create_new_db
        from budgetbuddy.ui.main import MainWindow

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["XDG_DATA_HOME"] = str(Path(self.tmp.name) / "data")
        os.environ["XDG_CONFIG_HOME"] = str(Path(self.tmp.name) / "config")
        os.environ["XDG_STATE_HOME"] = str(Path(self.tmp.name) / "state")
        self.conn = create_new_db()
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

    def test_tabs(self):
        tabs = [self.win.notebook.tab(i, "text") for i in range(len(self.win.notebook.tabs()))]
        self.assertEqual(tabs, ["Month", "Projections", "Settings"])
        self.assertEqual(self.root.title(), "BudgetBuddy")

    def test_theme_toggle(self):
        self.win.appearance.set_theme("house-dark")
        self.root.update_idletasks()
        self.assertEqual(self.win.appearance.theme, "house-dark")
        self.win.appearance.bump(1)
        self.assertEqual(self.win.appearance.text_size, 12)
        self.win.appearance.reset_text_size()
        self.assertEqual(self.win.appearance.text_size, 11)

    def test_browse_and_tooltips(self):
        import tkinter as tk

        texts = []

        def collect(widget) -> None:
            try:
                texts.append(str(widget.cget("text")))
            except tk.TclError:
                pass
            for child in widget.winfo_children():
                collect(child)

        collect(self.root)
        self.assertIn("Browse…", texts)
        self.assertGreaterEqual(len(self.win.tooltips.tips), 15)

    def test_month_table_has_both_scrollbars(self):
        tree = self.win.month_pane.tree
        self.assertTrue(str(tree.cget("xscrollcommand")))
        self.assertTrue(str(tree.cget("yscrollcommand")))
        self.root.update_idletasks()
        bars = [c for c in tree.master.winfo_children() if c.winfo_class() == "Scrollbar"]
        self.assertEqual({str(b.cget("orient")) for b in bars}, {"horizontal", "vertical"})
        self.assertTrue(all(b.winfo_ismapped() for b in bars))
        tree_bottom = tree.winfo_rooty() + tree.winfo_height()
        self.assertGreaterEqual(self.win.month_pane.btn_add.winfo_rooty(), tree_bottom - 4)

    def test_text_and_table_always_show_scrollbars(self):
        from budgetbuddy.ui.dialogs import table_with_scroll, text_with_scroll

        hold, _tree = table_with_scroll(self.root, columns=("a",), show="headings", height=4)
        hold.pack()
        thold, text = text_with_scroll(self.root, height=4)
        thold.pack()
        self.root.update_idletasks()
        for widget in (hold, thold):
            bars = [c for c in widget.winfo_children() if c.winfo_class() == "Scrollbar"]
            self.assertEqual({str(b.cget("orient")) for b in bars}, {"horizontal", "vertical"})
            self.assertTrue(all(b.winfo_ismapped() for b in bars))
        self.assertTrue(str(text.cget("xscrollcommand")))
        self.assertTrue(str(text.cget("yscrollcommand")))

    def _audit_fixture(self):
        import sys
        from pathlib import Path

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
        store = self.win.store
        store.update_settings(gnucash_book=str(path))
        t = {x.name: x.id for x in store.types()}
        chk = store.add_entity({"type_id": t["Checking Account"], "name": "Checking", "start_month": "2026-01",
                                "balance": "1", "balance_as_of": "2026-01", "gnucash_account": "bank"})
        power = store.add_entity({"type_id": t["Monthly Expense"], "name": "Power", "start_month": "2026-01",
                                  "amount": "150", "due_day": "12", "pay_from": chk.id, "gnucash_account": "power"})
        return chk, power

    def test_audit_panel_flow(self):
        _chk, power = self._audit_fixture()
        pane = self.win.month_pane
        pane.refresh()
        pane.run_audit()
        self.root.update_idletasks()
        panel = pane.audit
        self.assertIn(str(panel.frame), pane.split.panes())
        types = [panel._by_iid[i].finding_type for i in panel.tree.get_children()]
        self.assertIn("amount_drift", types)
        self.assertIn("balance_drift", types)
        # Both scrollbars on the findings table too.
        bars = [c for c in panel.tree.master.winfo_children() if c.winfo_class() == "Scrollbar"]
        self.assertEqual(len(bars), 2)
        # Update amount works while fresh, then findings are out of date.
        iid = next(i for i in panel.tree.get_children() if panel._by_iid[i].finding_type == "amount_drift")
        panel.tree.selection_set(iid)
        panel._update_buttons()
        self.assertFalse(panel.btn_update.instate(["disabled"]))
        panel.update_amount()
        self.assertEqual(self.win.store.amount_in_effect(power.id, "2026-01"), 18700)
        self.assertTrue(panel.out_of_date)
        self.assertIn("out of date", panel.status_var.get())
        iid = next(i for i in panel.tree.get_children() if panel._by_iid[i].finding_type == "balance_drift")
        panel.tree.selection_set(iid)
        panel._update_buttons()
        self.assertTrue(panel.btn_sync.instate(["disabled"]))
        self.assertFalse(panel.btn_ignore.instate(["disabled"]))
        # Ignore hides it at once; Show ignored brings it back; undo restores.
        panel.toggle_ignore()
        self.assertNotIn("balance_drift", [panel._by_iid[i].finding_type for i in panel.tree.get_children()])
        panel.show_ignored.set(True)
        panel._fill()
        self.assertIn("balance_drift", [panel._by_iid[i].finding_type for i in panel.tree.get_children()])
        self.win._on_undo()  # undoes the Ignore (one step)
        panel.run()
        bal = [f for f in panel.findings if f.finding_type == "balance_drift"]
        self.assertFalse(bal[0].ignored)
        self.win._on_undo()  # undoes Update amount
        self.assertEqual(self.win.store.amount_in_effect(power.id, "2026-01"), 15000)
        self.assertTrue(panel.out_of_date)
        panel.run()
        self.assertFalse(panel.out_of_date)
        # Changing month clears the findings.
        pane._set_month("2026-02")
        self.assertEqual(panel.tree.get_children(), ())
        self.assertIsNone(panel.month)

    def test_audit_without_book_says_so(self):
        pane = self.win.month_pane
        pane.run_audit()
        self.assertIn("No book set", pane.audit.status_var.get())

    def test_audit_settings_save_and_validate(self):
        var, _ = self.win._settings_vars["match_window_days"]
        var.set("40")
        self.win._save_audit_setting("match_window_days")
        self.assertIn("0–31", self.win._settings_err.cget("text"))
        self.assertEqual(self.win.store.settings()["match_window_days"], 5)
        var.set("7")
        self.win._save_audit_setting("match_window_days")
        self.assertEqual(self.win.store.settings()["match_window_days"], 7)
        self.assertEqual(self.win._settings_err.cget("text"), "")
        var, _ = self.win._settings_vars["tolerance_abs"]
        var.set("2.50")
        self.win._save_audit_setting("tolerance_abs")
        self.assertEqual(self.win.store.settings()["tolerance_abs"], 250)

    def _sheet(self, name):
        from pathlib import Path

        from tests.test_sheet_import import _month, _ods

        path = Path(self.tmp.name) / name
        _ods(path, {"December": _month(80)})
        return path

    def _import_sheet(self, path):
        from unittest import mock

        info = []
        with mock.patch("tkinter.filedialog.askopenfilename", return_value=str(path)), \
             mock.patch("tkinter.messagebox.askokcancel", return_value=True), \
             mock.patch("tkinter.messagebox.showerror", side_effect=lambda *a, **k: self.fail(a)), \
             mock.patch("tkinter.messagebox.showinfo", side_effect=lambda *a, **k: info.append(a[1])):
            self.win._import_sheet()
        self.root.update_idletasks()
        return info

    def _rows(self):
        tree = self.win.month_pane.tree
        return sum(len(tree.get_children(s)) for s in tree.get_children())

    def test_sheet_import_outside_viewed_month_moves_view(self):
        info = self._import_sheet(self._sheet("2027_budget.ods"))  # viewing 2026-01, items start 2027-12
        self.assertEqual(self.win.selected_month, "2027-12")
        self.assertEqual(self.win.month_pane.month_var.get(), "2027-12")
        self.assertEqual(self.win.prefs["last_viewed_month"], "2027-12")
        self.assertGreater(self._rows(), 0)
        self.assertIn("2027-12", info[0])

    def test_sheet_import_inside_viewed_month_keeps_view(self):
        self.win.month_pane._set_month("2027-12")
        self._import_sheet(self._sheet("2027_budget.ods"))
        self.assertEqual(self.win.selected_month, "2027-12")

    def test_sheet_import_before_viewed_month_keeps_view(self):
        self.win.month_pane._set_month("2028-03")  # after the sheet: its items carry on, so stay
        self._import_sheet(self._sheet("2027_budget.ods"))
        self.assertEqual(self.win.selected_month, "2028-03")
        self.assertGreater(self._rows(), 0)

    def test_empty_month_says_where_items_are(self):
        self._import_sheet(self._sheet("2027_budget.ods"))
        pane = self.win.month_pane
        self.assertFalse(pane.empty_hint.winfo_manager())  # rows shown, no hint
        pane._set_month("2027-01")
        self.root.update_idletasks()
        self.assertEqual(self._rows(), 0)
        self.assertTrue(pane.empty_hint.winfo_manager())
        self.assertIn("2027-12", pane.empty_msg.cget("text"))
        pane.empty_go.invoke()
        self.assertEqual(self.win.selected_month, "2027-12")
        self.assertFalse(pane.empty_hint.winfo_manager())

    def test_biweekly_button_calculates_and_recalculates(self):
        store = self.win.store
        tid = {t.name: t.id for t in store.types()}
        chk = store.add_entity({"type_id": tid["Checking Account"], "name": "Checking", "start_month": "2026-01",
                                "balance": "100", "balance_as_of": "2026-01"})
        pay = store.add_entity({"type_id": tid["Monthly Income"], "name": "Paycheck", "start_month": "2026-01",
                                "amount": "2000", "deposit_day": 1, "deposit_to": chk.id})
        pane = self.win.month_pane
        pane.refresh()
        iid = {v: k for k, v in pane._entity_ids.items()}
        pane.tree.selection_set(iid[chk.id])
        self.root.update()
        self.assertTrue(pane.btn_pay.instate(["disabled"]))  # checking: not a paycheck
        pane.tree.selection_set(iid[pay.id])
        self.root.update()
        self.assertFalse(pane.btn_pay.instate(["disabled"]))

        def run(amount):
            seen = {}

            def fill():
                win = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
                seen["first"], seen["every"] = win.vars["first"].get(), win.vars["every"].get()
                win.vars["amount"].set(amount)
                btn = [b for b in _walk(win) if b.winfo_class() == "TButton" and b.cget("text") == "Calculate"]
                btn[0].invoke()

            self.root.after(50, fill)
            pane.btn_pay.invoke()  # blocks until the dialog closes
            self.root.update()
            self.assertEqual(seen, {"first": "2026-01-01", "every": "15"})

        def income_rows():
            from budgetbuddy.monthview import build_month
            from budgetbuddy.snapshot import load

            rows = build_month(load(store), self.win.selected_month or "").rows["income"]
            return [(r.entity.name, r.day, r.amount_cents) for r in rows]

        run("1000")
        self.assertEqual(income_rows(),
                         [("Paycheck", 1, 100000), ("Paycheck 2", 16, 100000), ("Paycheck 3", 31, 100000)])
        self.assertIn("Income $3,000.00", pane.totals_var.get())
        labels = [w for w in pane.totals_var.get().split() if w[0].isalpha()]
        self.assertEqual(labels, ["Checking", "Income", "Expenses", "Paid", "Due", "Left", "over", "End", "checking"])
        self.assertTrue(pane.totals_var.get().endswith("End checking $3,100.00"))  # $100 + $3,000 income
        self.assertTrue(pane.totals_var.get().startswith("Checking $100.00"))
        self.assertEqual(self._rows(), 4)  # Checking + 3 paychecks, all on screen
        self.assertIsNotNone(pane._selected_entity_id())  # a series row stays selected
        self.assertFalse(pane.btn_pay.instate(["disabled"]))
        run("1100")  # re-trigger with a new amount
        self.assertEqual([r[2] for r in income_rows()], [110000] * 3)
        self.win.undo.undo()
        self.assertEqual([r[2] for r in income_rows()], [100000] * 3)
        self.win.undo.undo()
        self.assertEqual(income_rows(), [("Paycheck", 1, 200000)])

    def test_wizard_card_details_step(self):
        import tkinter as tk

        from budgetbuddy.gnucash import Book
        from budgetbuddy.ui import wizard

        self._audit_fixture()
        path = self.win.store.settings()["gnucash_book"]
        import sqlite3

        c = sqlite3.connect(path)
        c.execute("INSERT INTO transactions VALUES ('pay1', '2026-01-07 10:59:00', '2026-01-07 11:00:00', 'VISA PAY')")
        c.execute("INSERT INTO splits VALUES ('pay1a', 'pay1', 'bank', -30000, 100, -30000, 100)")
        c.execute("INSERT INTO splits VALUES ('pay1b', 'pay1', 'visa', 30000, 100, 30000, 100)")
        c.commit()
        c.close()
        book = Book(path)
        top = tk.Toplevel(self.root)
        self.win.selected_month = "2026-02"
        picked = [a for a in book.step1_accounts() if a.guid == "visa"]
        wizard._step1_details(self.win, top, book, "2026-02", picked)
        self.root.update_idletasks()
        def walk(w):
            for ch in w.winfo_children():
                yield ch
                yield from walk(ch)

        nxt = [w for w in walk(top) if w.winfo_class() == "TButton" and w.cget("text") == "Next"]
        self.assertEqual(len(nxt), 1)
        nxt[0].invoke()
        self.root.update_idletasks()
        cards = [e for e in self.win.store.entities() if e.kind == "card"]
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].due_day, 7)
        chk = next(e for e in self.win.store.entities() if e.kind == "checking")
        self.assertEqual(cards[0].pay_from, chk.id)
        # On to step 2 (recurring) in the same window.
        self.assertTrue(top.winfo_exists())
        top.destroy()
        book.close()
