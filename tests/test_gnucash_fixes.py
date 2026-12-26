import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from budgetbuddy.db import create_new_db
from budgetbuddy.detect import _median, detect_recurring_from
from budgetbuddy.errors import ValidationError
from budgetbuddy.gnucash import Book, local_date
from budgetbuddy.model import Store
from budgetbuddy.wizard import import_book_accounts

SCHEMA = """
CREATE TABLE books (guid TEXT, root_account_guid TEXT);
CREATE TABLE accounts (guid TEXT PRIMARY KEY, name TEXT, account_type TEXT,
    parent_guid TEXT, hidden INTEGER, placeholder INTEGER, commodity_guid TEXT);
CREATE TABLE transactions (guid TEXT, post_date TEXT, enter_date TEXT, description TEXT);
CREATE TABLE splits (guid TEXT, tx_guid TEXT, account_guid TEXT, value_num INTEGER, value_denom INTEGER,
    quantity_num INTEGER, quantity_denom INTEGER);
INSERT INTO books VALUES ('b1', 'root');
INSERT INTO accounts VALUES ('root', 'Root', 'ROOT', NULL, 0, 0, 'usd');
INSERT INTO accounts VALUES ('bank', 'Checking', 'BANK', 'root', 0, 0, 'usd');
INSERT INTO accounts VALUES ('eurbank', 'Euro Bank', 'BANK', 'root', 0, 0, 'eur');
INSERT INTO accounts VALUES ('loan', 'Car Loan', 'LIABILITY', 'root', 0, 0, 'usd');
INSERT INTO accounts VALUES ('exp', 'Food', 'EXPENSE', 'root', 0, 0, 'usd');
INSERT INTO accounts VALUES ('eurexp', 'Paris Rent', 'EXPENSE', 'root', 0, 0, 'eur');
"""


def _tx(conn, guid, when, desc, legs):
    conn.execute("INSERT INTO transactions VALUES (?, ?, ?, ?)", (guid, when, when[:10], desc))
    for i, (acc, cents) in enumerate(legs):
        conn.execute("INSERT INTO splits VALUES (?, ?, ?, ?, 100, ?, 100)", (f"{guid}s{i}", guid, acc, cents, cents))


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for var, sub in (("XDG_DATA_HOME", "d"), ("XDG_CONFIG_HOME", "c"), ("XDG_STATE_HOME", "s")):
            os.environ[var] = str(Path(self.tmp.name) / sub)
        self.path = Path(self.tmp.name) / "book.gnucash"
        conn = sqlite3.connect(self.path)
        conn.executescript(SCHEMA)
        self.fill(conn)
        conn.commit()
        conn.close()
        self.book = Book(self.path)
        self.addCleanup(self.book.close)
        self.store = Store(create_new_db())
        self.addCleanup(self.store.conn.close)

    def fill(self, conn):
        pass


class TzMixin(unittest.TestCase):
    def use_tz(self, name):
        if not hasattr(time, "tzset"):
            self.skipTest("Windows can't switch time zones inside one process")
        old = os.environ.get("TZ")

        def restore():
            if old is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old
            time.tzset()

        self.addCleanup(restore)
        os.environ["TZ"] = name
        time.tzset()


class LocalDateTests(TzMixin):
    def test_utc_converted_to_local(self):
        self.use_tz("America/Los_Angeles")
        self.assertEqual(local_date("2026-03-01 03:00:00"), "2026-02-28")
        self.assertEqual(local_date("2026-03-01 10:59:00"), "2026-03-01")
        self.use_tz("Pacific/Auckland")
        self.assertEqual(local_date("2026-02-28 20:00:00"), "2026-03-01")

    def test_offset_suffix_and_bare_dates(self):
        self.use_tz("UTC")
        self.assertEqual(local_date("2026-03-01 01:00:00 +0500"), "2026-02-28")
        self.assertEqual(local_date("2026-03-01"), "2026-03-01")
        self.assertIsNone(local_date(None))


class BookLocalDateTests(TzMixin, _Base):
    def fill(self, conn):
        # 03:00 UTC on April 1 is still March 31 on the US west coast.
        _tx(conn, "late", "2026-04-01 03:00:00", "Groceries", [("bank", -2500), ("exp", 2500)])

    def test_balance_uses_local_date(self):
        self.use_tz("America/Los_Angeles")
        self.assertEqual(self.book.balance_on("bank", "2026-04"), -2500)
        self.use_tz("UTC")
        self.assertEqual(self.book.balance_on("bank", "2026-04"), 0)


class MedianTests(unittest.TestCase):
    def test_even_count_mean_rounds_half_up(self):
        self.assertEqual(_median([1, 2]), 2)
        self.assertEqual(_median([5000, 5001, 1, 9999]), 5001)
        self.assertEqual(_median([4000, 4002]), 4001)
        self.assertEqual(_median([3, 1, 2]), 2)


class ForeignAccountTests(_Base):
    def fill(self, conn):
        for i, month in enumerate(("01", "02", "03")):
            _tx(conn, f"f{i}", f"2026-{month}-05 10:59:00", "Food", [("bank", -4000), ("exp", 4000)])
            _tx(conn, f"e{i}", f"2026-{month}-06 10:59:00", "Paris", [("eurbank", -90000), ("eurexp", 90000)])

    def test_foreign_accounts_not_offered_or_detected(self):
        self.assertEqual([a.guid for a in self.book.step1_accounts()], ["bank", "loan"])
        self.assertNotIn("eurexp", [a.guid for a in self.book.eligible("expense")])
        with self.assertRaises(ValidationError):
            import_book_accounts(self.store, self.book, "2026-04", ["eurbank"])
        import_book_accounts(self.store, self.book, "2026-04", ["bank"])
        names = [c.name for c in detect_recurring_from(self.store, self.book, "2026-04")]
        self.assertIn("Food", names)
        self.assertNotIn("Paris", names)
        self.assertNotIn("Paris Rent", names)


class LoanPaymentTests(_Base):
    def fill(self, conn):
        _tx(conn, "open", "2026-01-02 10:59:00", "loan", [("loan", -900000), ("bank", 900000)])

    def test_loan_without_detected_payment_needs_one(self):
        with self.assertRaises(ValidationError) as cm:
            import_book_accounts(self.store, self.book, "2026-04", ["bank", "loan"])
        self.assertEqual(str(cm.exception), "Car Loan: Payment is required.")
        self.assertEqual(self.store.entities(), [])  # nothing half-imported
        created = import_book_accounts(self.store, self.book, "2026-04", ["bank", "loan"],
                                       {"loan": {"amount": 25000}})
        loan = next(e for e in created if e.kind == "loan")
        self.assertEqual(self.store.amount_in_effect(loan.id, "2026-04"), 25000)


if __name__ == "__main__":
    unittest.main()
