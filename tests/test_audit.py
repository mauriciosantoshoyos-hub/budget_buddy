"""Audit engine (§6.1, §6.4) against a synthetic SQLite book. No real ledger data."""

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from budgetbuddy.audit import (
    ignore_finding,
    run_audit_from,
    sync_balance,
    unignore_finding,
    update_amount,
)
from budgetbuddy.db import create_new_db
from budgetbuddy.gnucash import Book
from budgetbuddy.model import Store

SCHEMA = """
CREATE TABLE books (guid TEXT, root_account_guid TEXT, root_template_guid TEXT);
CREATE TABLE commodities (guid TEXT, mnemonic TEXT);
CREATE TABLE accounts (
    guid TEXT PRIMARY KEY, name TEXT, account_type TEXT,
    parent_guid TEXT, hidden INTEGER, placeholder INTEGER, commodity_guid TEXT
);
CREATE TABLE transactions (guid TEXT, post_date TEXT, enter_date TEXT, description TEXT);
CREATE TABLE splits (
    guid TEXT, tx_guid TEXT, account_guid TEXT,
    value_num INTEGER, value_denom INTEGER, quantity_num INTEGER, quantity_denom INTEGER
);
INSERT INTO books VALUES ('b1', 'root', 'troot');
INSERT INTO commodities VALUES ('usd', 'USD');
INSERT INTO accounts VALUES ('root', 'Root', 'ROOT', NULL, 0, 0, 'usd');
INSERT INTO accounts VALUES ('troot', 'Template', 'ROOT', NULL, 0, 0, 'usd');
INSERT INTO accounts VALUES ('tbank', 'tmpl', 'BANK', 'troot', 0, 0, 'usd');
INSERT INTO accounts VALUES ('trent', 'tmpl2', 'EXPENSE', 'troot', 0, 0, 'usd');
INSERT INTO accounts VALUES ('bank', 'Checking', 'BANK', 'root', 0, 0, 'usd');
INSERT INTO accounts VALUES ('visa', 'Visa', 'CREDIT', 'root', 0, 0, 'usd');
INSERT INTO accounts VALUES ('rent', 'Rent', 'EXPENSE', 'root', 0, 0, 'usd');
INSERT INTO accounts VALUES ('power', 'Power', 'EXPENSE', 'root', 0, 0, 'usd');
INSERT INTO accounts VALUES ('gym', 'Gym', 'EXPENSE', 'root', 0, 0, 'usd');
INSERT INTO accounts VALUES ('salary', 'Salary', 'INCOME', 'root', 0, 0, 'usd');
INSERT INTO accounts VALUES ('food', 'Food', 'EXPENSE', 'root', 0, 0, 'usd');
"""


class _BookWriter:
    def __init__(self, path: Path):
        self.conn = sqlite3.connect(path)
        self.conn.executescript(SCHEMA)
        self.n = 0

    def tx(self, day: str, desc: str, *splits: tuple[str, int]) -> None:
        """``splits``: (account guid, signed cents as GnuCash stores them)."""
        self.n += 1
        tid = f"t{self.n:03d}"
        self.conn.execute(
            "INSERT INTO transactions VALUES (?, ?, ?, ?)", (tid, f"{day} 10:59:00", f"{day} 11:00:00", desc)
        )
        for i, (acct, cents) in enumerate(splits):
            self.conn.execute(
                "INSERT INTO splits VALUES (?, ?, ?, ?, 100, ?, 100)", (f"{tid}s{i}", tid, acct, cents, cents)
            )

    def close(self):
        self.conn.commit()
        self.conn.close()


class AuditTests(unittest.TestCase):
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
        w = _BookWriter(self.path)
        w.tx("2025-12-20", "Opening", ("bank", 500000), ("salary", -500000))
        for m in ("2026-01", "2026-02", "2026-03"):
            w.tx(f"{m}-01", "RENT PAYMENT", ("bank", -90000), ("rent", 90000))
            w.tx(f"{m}-15", "ACME PAYROLL", ("bank", 200000), ("salary", -200000))
            w.tx(f"{m}-07", "VISA AUTOPAY", ("bank", -30000), ("visa", 30000))
            w.tx(f"{m}-10", "Netflix", ("visa", -1599), ("food", 1599))  # recurring, untracked
        w.tx("2026-03-12", "POWER CO", ("bank", -18700), ("power", 18700))  # drift vs $150
        w.tx("2026-03-02", "RENT REFUND", ("bank", 5000), ("rent", -5000))  # wrong direction
        w.tx("2026-03-01", "RENT PAYMENT", ("tbank", -90000), ("trent", 90000))  # template: ignored
        w.close()
        self.book = Book(self.path)
        self.addCleanup(lambda: self.book.close())

        add = self.store.add_entity
        self.chk = add({"type_id": self.t["Checking Account"], "name": "Checking", "start_month": "2025-11",
                        "balance": "1234", "balance_as_of": "2026-01", "gnucash_account": "bank"})
        self.visa = add({"type_id": self.t["Credit Card"], "name": "Visa", "start_month": "2026-01",
                         "balance": "0", "balance_as_of": "2026-01", "apr": "20", "due_day": "7",
                         "pay_from": self.chk.id, "gnucash_account": "visa", "amount": "300"})
        self.rent = add({"type_id": self.t["Monthly Expense"], "name": "Rent", "start_month": "2026-01",
                         "amount": "900", "due_day": "1", "pay_from": self.chk.id, "gnucash_account": "rent"})
        self.pay = add({"type_id": self.t["Monthly Income"], "name": "Paycheck", "start_month": "2026-01",
                        "amount": "2000", "deposit_day": "15", "deposit_to": self.chk.id, "rule_text": "payroll"})
        self.power = add({"type_id": self.t["Monthly Expense"], "name": "Power", "start_month": "2026-01",
                          "amount": "150", "due_day": "12", "pay_from": self.chk.id, "gnucash_account": "power"})
        self.gym = add({"type_id": self.t["Monthly Expense"], "name": "Gym", "start_month": "2025-11",
                        "amount": "40", "due_day": "3", "pay_from": self.chk.id, "gnucash_account": "gym"})
        self.loose = add({"type_id": self.t["Monthly Expense"], "name": "Loose", "start_month": "2026-01",
                          "amount": "10", "due_day": "3", "pay_from": self.chk.id})

    def audit(self, month="2026-03"):
        return run_audit_from(self.store, month, self.book)

    def by(self, result, ftype):
        return [f for f in result.findings if f.finding_type == ftype]

    def one(self, ftype, eid, month="2026-03"):
        return next(f for f in self.by(self.audit(month), ftype) if f.entity_id == eid)

    def test_matches_and_finding_types(self):
        r = self.audit()
        missing = {f.entity_id for f in self.by(r, "missing")}
        # Rent, Paycheck (rule-only, net deposit) and Visa (debt payment) match.
        self.assertNotIn(self.rent.id, missing)
        self.assertNotIn(self.pay.id, missing)
        self.assertNotIn(self.visa.id, missing)
        self.assertIn(self.gym.id, missing)
        drift = self.by(r, "amount_drift")
        self.assertEqual([(f.entity_id, f.matched_amount) for f in drift], [(self.power.id, 18700)])
        self.assertTrue(drift[0].can_update_amount)
        bal = self.by(r, "balance_drift")
        self.assertEqual([f.entity_id for f in bal], [self.chk.id])
        self.assertEqual(bal[0].book_balance, 500000 + 2 * (200000 - 90000 - 30000))
        stale = {f.entity_id for f in self.by(r, "stale")}
        self.assertEqual(stale, {self.gym.id})
        untracked = self.by(r, "untracked")
        self.assertTrue(
            any("netflix" in (f.description or f.message).casefold() or f.book_account == "food" for f in untracked),
            [f.message for f in untracked],
        )
        self.assertFalse(any(f.book_account == "rent" for f in untracked))
        self.assertEqual(r.not_linked, 1)  # Loose

    def test_refund_and_template_do_not_match(self):
        self.book.close()
        c = sqlite3.connect(self.path)
        c.execute(
            "DELETE FROM splits WHERE tx_guid IN (SELECT guid FROM transactions "
            "WHERE description='RENT PAYMENT' AND post_date LIKE '2026-03%') AND account_guid IN ('bank', 'rent')"
        )
        c.commit()
        c.close()
        self.book = Book(self.path)
        missing = {f.entity_id for f in self.by(self.audit(), "missing")}
        self.assertIn(self.rent.id, missing)

    def test_card_charge_is_not_a_payment(self):
        # Without the autopay, the Netflix charge on the card must not match the card bill.
        self.book.close()
        c = sqlite3.connect(self.path)
        c.execute("DELETE FROM splits WHERE tx_guid IN (SELECT guid FROM transactions WHERE description='VISA AUTOPAY')")
        c.commit()
        c.close()
        self.book = Book(self.path)
        self.assertIn(self.visa.id, {f.entity_id for f in self.by(self.audit(), "missing")})

    def test_link_broken_replaces_other_findings(self):
        self.store.update_entity(self.gym.id, {"gnucash_account": "visa"}, selected_month="2026-03")
        gym = [f.finding_type for f in self.audit().findings if f.entity_id == self.gym.id]
        self.assertEqual(gym, ["link_broken"])

    def test_ignore_scopes(self):
        miss = self.one("missing", self.gym.id)
        ignore_finding(self.store, miss)
        self.assertTrue(self.one("missing", self.gym.id).ignored)
        self.assertFalse(self.one("missing", self.gym.id, "2026-02").ignored)  # that month only
        unignore_finding(self.store, miss)
        self.assertFalse(self.one("missing", self.gym.id).ignored)
        # Stale ignored in Feb still hides it in March (no Stale-match since).
        ignore_finding(self.store, self.one("stale", self.gym.id, "2026-02"))
        stale_mar = self.one("stale", self.gym.id)
        self.assertTrue(stale_mar.ignored)
        unignore_finding(self.store, stale_mar)
        self.assertFalse(self.one("stale", self.gym.id).ignored)
        # Untracked ignore is for good.
        u = self.by(self.audit(), "untracked")[0]
        ignore_finding(self.store, u)
        same = [f for f in self.by(self.audit("2026-02"), "untracked")
                if (f.description, f.book_account) == (u.description, u.book_account)]
        self.assertTrue(all(f.ignored for f in same))

    def test_actions(self):
        r = self.audit()
        update_amount(self.store, self.by(r, "amount_drift")[0])
        self.assertEqual(self.store.amount_in_effect(self.power.id, "2026-03"), 18700)
        self.assertEqual(self.store.amount_in_effect(self.power.id, "2026-02"), 15000)
        sync_balance(self.store, self.by(r, "balance_drift")[0], "2026-03")
        chk = self.store.entity(self.chk.id)
        self.assertEqual((chk.balance, chk.balance_as_of), (660000, "2026-03"))
        self.assertFalse(self.by(self.audit(), "balance_drift"))
        self.assertFalse(self.by(self.audit(), "amount_drift"))

    def test_sync_balance_clears_passed_target_only(self):
        f = self.by(self.audit(), "balance_drift")[0]
        self.conn.execute("UPDATE entities SET target_month='2026-02' WHERE id=?", (self.chk.id,))
        told = sync_balance(self.store, f, "2026-03")
        self.assertIsNone(self.store.entity(self.chk.id).target_month)
        self.assertIn("2026-02", told)
        self.conn.execute("UPDATE entities SET target_month='2026-03' WHERE id=?", (self.chk.id,))
        self.assertIsNone(sync_balance(self.store, f, "2026-03"))
        self.assertEqual(self.store.entity(self.chk.id).target_month, "2026-03")

    def test_no_book_or_card_on_auto(self):
        self.assertEqual(run_audit_from(self.store, "2026-03", None).findings, ())
        self.store.update_entity(self.visa.id, {"amount": None, "reset_to_auto": True}, selected_month="2026-01")
        # Card on Auto with no charges recorded in the app => $0 => skipped.
        self.assertNotIn(self.visa.id, {f.entity_id for f in self.audit().findings
                                        if f.finding_type in ("missing", "amount_drift")})


if __name__ == "__main__":
    unittest.main()


class BookErrorTests(AuditTests):
    """A broken book entry is shown as a Book error, never dropped silently (§6.4)."""

    def setUp(self):
        super().setUp()
        self.book.close()
        c = sqlite3.connect(self.path)
        c.execute("INSERT INTO transactions VALUES ('bad1', '2026-03-05 10:59:00', '2026-03-05 11:00:00', 'Water bill')")
        c.execute("INSERT INTO splits VALUES ('bad1s0', 'bad1', 'bank', NULL, 100, NULL, 100)")
        c.execute("INSERT INTO splits VALUES ('bad1s1', 'bad1', 'food', 4500, 100, 4500, 100)")
        c.execute("INSERT INTO transactions VALUES ('bad2', 'not a date', '2026-03-06 11:00:00', 'Cash')")
        c.execute("INSERT INTO splits VALUES ('bad2s0', 'bad2', 'bank', -2000, 100, -2000, 100)")
        c.execute("INSERT INTO transactions VALUES ('bad3', '2026-03-07 10:59:00', '2026-03-07 11:00:00', 'Odd')")
        c.execute("INSERT INTO splits VALUES ('bad3s0', 'bad3', 'bank', 700, 0, 700, 0)")
        # A scheduled-transaction template with no amount is not a real entry.
        c.execute("INSERT INTO transactions VALUES ('tpl', '2026-03-08 10:59:00', '2026-03-08 11:00:00', 'Template')")
        c.execute("INSERT INTO splits VALUES ('tpls0', 'tpl', 'tbank', NULL, 100, NULL, 100)")
        c.commit()
        c.close()
        self.book = Book(self.path)

    def test_broken_entries_are_listed_first_and_cannot_be_ignored(self):
        r = self.audit()
        errors = self.by(r, "book_error")
        self.assertEqual(
            [f.message for f in errors],
            [
                "Cash (not a date): its date can't be read; fix it in GnuCash",
                "Odd (2026-03-07 10:59:00): a split's amount can't be read; fix it in GnuCash",
                "Water bill (2026-03-05 10:59:00): a split has no amount; fix it in GnuCash",
            ],
        )
        self.assertEqual(r.findings[: len(errors)], tuple(errors))  # listed first
        self.assertEqual(self.by(self.audit("2026-01"), "book_error"), errors)  # any month
        self.assertTrue(all(not f.ignored for f in errors))
