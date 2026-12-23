"""Review fixes in audit, detection, wizard, paychecks and book reading (§5.2b, §6)."""

import contextlib
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

from budgetbuddy.audit import run_audit_from
from budgetbuddy.bookpick import book_currency
from budgetbuddy.db import create_new_db
from budgetbuddy.detect import (
    Candidate,
    detect_recurring_from,
    rule_text,
    tolerance_cents,
)
from budgetbuddy.errors import BookError, ValidationError
from budgetbuddy.gnucash import Book, local_date
from budgetbuddy.model import Store
from budgetbuddy.paychecks import Plan, describe
from budgetbuddy.snapshot import load
from budgetbuddy.wizard import (
    candidate_fields,
    debt_defaults,
    import_recurring,
    load_wizard_book,
)
from tests.test_audit import _BookWriter
from tests.test_gui import _has_display, _walk


class _Base(unittest.TestCase):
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
        self.t = {x.name: x.id for x in self.store.types()}
        self.path = Path(self.tmp.name) / "book.gnucash"
        self.w = _BookWriter(self.path)
        self.w.conn.execute("INSERT INTO accounts VALUES ('loan', 'Car Loan', 'LIABILITY', 'root', 0, 0, 'usd')")
        self.w.conn.execute("INSERT INTO accounts VALUES ('interest', 'Interest', 'EXPENSE', 'root', 0, 0, 'usd')")
        self.w.conn.execute("INSERT INTO accounts VALUES ('ins', 'Insurance', 'EXPENSE', 'root', 0, 0, 'usd')")

    def book(self) -> Book:
        self.w.close()
        book = Book(self.path)
        self.addCleanup(book.close)
        return book

    def checking(self, start="2024-01"):
        return self.store.add_entity({"type_id": self.t["Checking Account"], "name": "Checking", "start_month": start,
                                      "balance": "0", "balance_as_of": start, "gnucash_account": "bank"})

    def types(self, result, eid):
        return [f.finding_type for f in result.findings if f.entity_id == eid]


class AuditReviewTests(_Base):
    def test_yearly_item_not_missing_outside_its_month(self):
        chk = self.checking()
        ins = self.store.add_entity({"type_id": self.t["Yearly Expense"], "name": "Insurance", "start_month": "2026-01",
                                     "amount": "600", "due_day": "5", "due_month": "6", "pay_from": chk.id,
                                     "gnucash_account": "ins"})
        book = self.book()
        self.assertNotIn("missing", self.types(run_audit_from(self.store, "2026-03", book), ins.id))
        self.assertIn("missing", self.types(run_audit_from(self.store, "2026-06", book), ins.id))

    def test_card_stale_window_is_stale_months(self):
        chk = self.checking()
        for m in ("2026-01", "2026-02"):
            self.w.tx(f"{m}-07", "VISA PAY", ("bank", -30000), ("visa", 30000))
        visa = self.store.add_entity({"type_id": self.t["Credit Card"], "name": "Visa", "start_month": "2026-01",
                                      "apr": "20", "due_day": "7", "pay_from": chk.id, "gnucash_account": "visa",
                                      "balance": "0", "balance_as_of": "2026-01",
                                      "amount": "300"})
        book = self.book()
        # Stale window 3 months (May–Jul): no payment, so Stale (a card is never yearly).
        self.assertIn("stale", self.types(run_audit_from(self.store, "2026-07", book), visa.id))

    def test_long_stale_window_reads_far_enough_back(self):
        self.store.update_settings(stale_months=18)
        chk = self.checking()
        self.w.tx("2025-02-03", "GYM", ("bank", -4000), ("gym", 4000))
        gym = self.store.add_entity({"type_id": self.t["Monthly Expense"], "name": "Gym", "start_month": "2024-06",
                                     "amount": "40", "due_day": "3", "pay_from": chk.id, "gnucash_account": "gym"})
        book = self.book()
        # Feb 2025 is 16 months before Jun 2026: inside the 18-month Stale window.
        self.assertNotIn("stale", self.types(run_audit_from(self.store, "2026-06", book), gym.id))

    def test_tolerance_rounds_half_up(self):
        self.assertEqual(tolerance_cents(10005, "10", 0), 1001)  # 1000.5 → 1001, not truncated to 1000
        chk = self.checking()
        self.w.tx("2026-03-03", "GYM", ("bank", -11006), ("gym", 11006))
        gym = self.store.add_entity({"type_id": self.t["Monthly Expense"], "name": "Gym", "start_month": "2026-03",
                                     "amount": "100.05", "due_day": "3", "pay_from": chk.id, "gnucash_account": "gym"})
        self.conn.execute("INSERT INTO rules (entity_id, description_contains, tolerance_pct, tolerance_abs) "
                          "VALUES (?, '', '10', 0)", (gym.id,))
        self.assertNotIn("amount_drift", self.types(run_audit_from(self.store, "2026-03", self.book()), gym.id))

    def test_audit_and_detection_at_year_limits(self):
        chk = self.checking("1900-01")
        self.store.add_entity({"type_id": self.t["Monthly Expense"], "name": "Gym", "start_month": "1900-01",
                               "amount": "40", "due_day": "3", "pay_from": chk.id, "gnucash_account": "gym"})
        book = self.book()
        for month in ("1900-01", "2998-12", "2999-12"):
            run_audit_from(self.store, month, book)  # must not raise
        self.assertEqual(detect_recurring_from(self.store, book, "1900-01"), ())


class DetectionReviewTests(_Base):
    def test_loan_payment_with_interest_is_not_untracked(self):
        for m in ("2026-01", "2026-02", "2026-03"):
            self.w.tx(f"{m}-05", "CAR LOAN", ("bank", -50000), ("loan", 45000), ("interest", 5000))
        found = detect_recurring_from(self.store, self.book(), "2026-03")
        self.assertEqual(found, ())

    def test_rule_only_entity_tracks_its_group(self):
        chk = self.checking()
        for m in ("2026-01", "2026-02", "2026-03"):
            self.w.tx(f"{m}-15", "ACME PAYROLL", ("bank", 200000), ("salary", -200000))
        self.store.add_entity({"type_id": self.t["Monthly Income"], "name": "Paycheck", "start_month": "2026-01",
                               "amount": "2000", "deposit_day": "15", "deposit_to": chk.id, "rule_text": "payroll"})
        self.assertEqual(detect_recurring_from(self.store, self.book(), "2026-03"), ())

    def test_link_broken_entity_does_not_track(self):
        chk = self.checking()
        for m in ("2026-01", "2026-02", "2026-03"):
            self.w.tx(f"{m}-10", "Netflix", ("bank", -1599), ("food", 1599))
        # An income linked to an EXPENSE book account: Link broken.
        self.store.add_entity({"type_id": self.t["Monthly Income"], "name": "Odd", "start_month": "2026-01",
                               "amount": "15.99", "deposit_day": "10", "deposit_to": chk.id,
                               "gnucash_account": "food"})
        names = [c.name for c in detect_recurring_from(self.store, self.book(), "2026-03")]
        self.assertEqual(names, ["Netflix"])

    def test_description_groups_use_tolerance_and_25_35_day_gaps(self):
        for day, cents in (("2026-01-10", 10000), ("2026-02-10", 10000), ("2026-03-10", 30000)):
            self.w.tx(day, "CITY UTILITY", ("bank", -cents), ("power", cents))
        for day in ("2026-01-01", "2026-01-23", "2026-02-14", "2026-03-08"):  # 22-day gaps
            self.w.tx(day, "GYM CLASS", ("bank", -4000), ("gym", 4000))
        self.assertEqual(detect_recurring_from(self.store, self.book(), "2026-03"), ())


class WizardReviewTests(_Base):
    def _cand(self, source="visa", name="COMCAST 12345678 CABLE"):
        return Candidate(key="d:x", kind="expense", frequency="monthly", name=name, amount=5000, day=3,
                         month_num=None, counter_guid="power", source_guid=source, by_description=True)

    def test_rule_text_drops_reference_numbers(self):
        self.assertEqual(rule_text("COMCAST 12345678 CABLE BILL"), "CABLE BILL")
        self.assertEqual(rule_text("Netflix"), "Netflix")
        self.assertEqual(candidate_fields(load(self.store), "2026-03", self._cand())["rule_text"], "COMCAST")

    def test_new_rule_matches_next_months_payment(self):
        chk = self.checking()
        for m, ref in (("2026-01", "1111"), ("2026-02", "2222"), ("2026-03", "3333")):
            self.w.tx(f"{m}-03", f"COMCAST REF {ref}", ("bank", -5000), ("power", 5000))
        self.w.tx("2026-04-03", "COMCAST REF 4444", ("bank", -5000), ("power", 5000))
        book = self.book()
        cand = next(c for c in detect_recurring_from(self.store, book, "2026-03") if c.by_description)
        (ent,) = import_recurring(self.store, book, "2026-03", [cand])
        self.assertEqual(ent.pay_from, chk.id)
        self.assertNotIn("missing", self.types(run_audit_from(self.store, "2026-04", book), ent.id))

    def test_unlinked_source_needs_a_pick(self):
        chk = self.checking()
        book = self.book()
        with self.assertRaises(ValidationError):
            import_recurring(self.store, book, "2026-03", [self._cand()])
        self.assertEqual(candidate_fields(load(self.store), "2026-03", self._cand())["pay_from"], None)
        (ent,) = import_recurring(self.store, book, "2026-03", [self._cand()], [chk.id])
        self.assertEqual(ent.pay_from, chk.id)
        income = Candidate(key="a:salary", kind="income", frequency="monthly", name="Pay", amount=100, day=1,
                           month_num=None, counter_guid="salary", source_guid=None, by_description=False)
        with self.assertRaises(ValidationError):  # a card is not a deposit account
            visa = self.store.add_entity({"type_id": self.t["Credit Card"], "name": "Visa", "start_month": "2026-01",
                                          "apr": "0", "due_day": "7", "pay_from": chk.id,
                                          "balance": "0", "balance_as_of": "2026-01"})
            candidate_fields(load(self.store), "2026-03", income, account=visa.id)

    def test_loan_payment_from_recurring_group_including_selected_month(self):
        for m in ("2026-01", "2026-02", "2026-03"):
            self.w.tx(f"{m}-05", "CAR LOAN", ("bank", -45000), ("loan", 40000), ("interest", 5000))
        self.w.tx("2026-02-20", "EXTRA PRINCIPAL", ("bank", -500000), ("loan", 500000))
        d = debt_defaults(load_wizard_book(self.book(), "2026-03"), "loan", "2026-03")
        self.assertEqual(d, {"due_day": 5, "pay_from_guid": "bank", "payment": 45000})

    def test_loan_with_one_payment_has_no_default(self):
        self.w.tx("2026-02-05", "CAR LOAN", ("bank", -45000), ("loan", 45000))
        self.assertEqual(debt_defaults(load_wizard_book(self.book(), "2026-03"), "loan", "2026-03"), {})


class PaycheckReviewTests(_Base):
    def test_more_than_max_slots_is_refused(self):
        plan = Plan(base="Pay", first=date(2026, 1, 1), amount=100, every=3, final="2026-02", type_id=1,
                    deposit_to=1)
        with self.assertRaises(ValidationError) as ctx:
            describe(self.store, plan)
        self.assertIn("at most 9", str(ctx.exception))


class BookReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def message(self, path) -> str:
        with self.assertRaises(BookError) as ctx:
            Book(path)
        return str(ctx.exception)

    def test_open_failures_are_book_errors_with_spec_messages(self):
        self.assertEqual(self.message(""), "No book set")
        self.assertEqual(self.message(self.dir / "nope.gnucash"), f"Book not found at {self.dir / 'nope.gnucash'}")
        self.assertTrue(self.message(self.dir).startswith("Can't read book: "))
        corrupt = self.dir / "corrupt.gnucash"
        corrupt.write_bytes(b"SQLite format 3\x00" + b"\xff" * 2000)
        self.assertTrue(self.message(corrupt).startswith("Can't read book: "))

    def test_old_compact_post_date(self):
        self.assertEqual(local_date("20260115120000"), "2026-01-15")

    def test_currency_fallback_agrees(self):
        path = self.dir / "book.gnucash"
        w = _BookWriter(path)
        w.conn.execute("UPDATE accounts SET commodity_guid = NULL WHERE guid = 'root'")
        w.conn.execute("INSERT INTO accounts VALUES ('eur', 'Euro', 'BANK', 'root', 0, 0, 'eur')")
        w.close()
        book = Book(path)
        self.addCleanup(book.close)
        self.assertEqual(book.currency, "usd")
        self.assertEqual(book_currency(book), "usd")
        self.assertTrue(book.is_foreign(book.account("eur")))
        self.assertNotIn("eur", [a.guid for a in book.step1_accounts()])


@unittest.skipUnless(_has_display(), "no display")
class WizardGuiReviewTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk

        from budgetbuddy.db import InstanceLock
        from budgetbuddy.prefs import default_prefs
        from budgetbuddy.ui.main import MainWindow

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for var, sub in (("XDG_DATA_HOME", "data"), ("XDG_CONFIG_HOME", "config"), ("XDG_STATE_HOME", "state")):
            os.environ[var] = str(Path(self.tmp.name) / sub)
        self.conn = create_new_db()
        self.lock = InstanceLock()
        self.lock.acquire()
        self.root = tk.Tk()
        prefs = default_prefs()
        prefs["last_viewed_month"] = "2026-03"
        self.win = MainWindow(self.root, self.conn, prefs, self.lock)
        path = Path(self.tmp.name) / "book.gnucash"
        w = _BookWriter(path)
        for m in ("2026-01", "2026-02", "2026-03"):
            w.tx(f"{m}-10", "Netflix", ("visa", -1599), ("food", 1599))
            w.tx(f"{m}-07", "VISA PAY", ("bank", -1599), ("visa", 1599))
        w.close()
        self.book = Book(path)
        t = {x.name: x.id for x in self.win.store.types()}
        self.chk = self.win.store.add_entity({"type_id": t["Checking Account"], "name": "Checking",
                                              "start_month": "2026-01", "balance": "0", "balance_as_of": "2026-01",
                                              "gnucash_account": "bank"})

    def tearDown(self):
        from tkinter import TclError

        self.book.close()
        with contextlib.suppress(TclError):
            self.win.close()
        with contextlib.suppress(TclError):
            self.root.destroy()

    def test_ctrl_a_unbound_on_cards_page(self):
        import tkinter as tk

        from budgetbuddy.ui import wizard

        top = tk.Toplevel(self.root)
        top.bind("<Control-a>", lambda e: None)  # as step 1 leaves it
        picked = [a for a in self.book.step1_accounts() if a.guid == "visa"]
        wizard._step1_details(self.win, top, self.book, "2026-03", picked)
        self.assertEqual(top.bind("<Control-a>"), "")
        top.destroy()

    def test_step2_requires_a_pick_for_unlinked_source(self):
        import tkinter as tk
        from unittest import mock

        from budgetbuddy.ui import wizard

        self.addCleanup(mock.patch.stopall)
        mock.patch.object(wizard.messagebox, "showinfo").start()
        top = tk.Toplevel(self.root)
        wizard._step2(self.win, top, self.book, "2026-03", [])
        self.root.update()
        tree = next(w for w in _walk(top) if w.winfo_class() == "Treeview")
        self.assertEqual(tree.set("0", "account"), "— pick —")
        tree.selection_set("0")
        self.root.update()
        next(w for w in _walk(top) if w.winfo_class() == "TButton" and w.cget("text") == "Select all").invoke()
        imp = next(w for w in _walk(top) if w.winfo_class() == "TButton" and w.cget("text") == "Import")
        imp.invoke()
        self.assertFalse([e for e in self.win.store.entities() if e.kind == "expense"])
        box = next(w for w in _walk(top) if w.winfo_class() == "TCombobox")
        box.current(0)
        box.event_generate("<<ComboboxSelected>>")
        self.root.update()
        self.assertEqual(tree.set("0", "account"), "Checking")
        with contextlib.suppress(tk.TclError):  # the window closes after the import
            imp.invoke()
        (exp,) = [e for e in self.win.store.entities() if e.kind == "expense"]
        self.assertEqual(exp.pay_from, self.chk.id)


if __name__ == "__main__":
    unittest.main()
