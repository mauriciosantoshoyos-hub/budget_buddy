import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from budgetbuddy.errors import BookError
from budgetbuddy.gnucash import Book


def _make_book(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE books (guid TEXT, root_account_guid TEXT);
        CREATE TABLE accounts (
            guid TEXT PRIMARY KEY, name TEXT, account_type TEXT,
            parent_guid TEXT, hidden INTEGER, placeholder INTEGER, commodity_guid TEXT
        );
        CREATE TABLE transactions (guid TEXT, post_date TEXT, enter_date TEXT, description TEXT);
        CREATE TABLE splits (
            guid TEXT, tx_guid TEXT, account_guid TEXT,
            value_num INTEGER, value_denom INTEGER,
            quantity_num INTEGER, quantity_denom INTEGER
        );
        INSERT INTO books VALUES ('b1', 'root');
        INSERT INTO accounts VALUES ('root', 'Root', 'ROOT', NULL, 0, 0, 'usd');
        INSERT INTO accounts VALUES ('bank', 'Checking', 'BANK', 'root', 0, 0, 'usd');
        INSERT INTO accounts VALUES ('exp', 'Food', 'EXPENSE', 'root', 0, 0, 'usd');
        """
    )
    conn.commit()
    conn.close()


class GnuCashTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "book.gnucash"

    def test_missing(self):
        with self.assertRaises(BookError):
            Book(self.path)

    def test_not_a_book(self):
        self.path.write_text("hello", encoding="utf-8")
        with self.assertRaises(BookError) as ctx:
            Book(self.path)
        self.assertIn("Not a SQLite book", str(ctx.exception))

    def test_xml_book(self):
        self.path.write_text('<?xml version="1.0"?><gnc-v2/>', encoding="utf-8")
        with self.assertRaises(BookError) as ctx:
            Book(self.path)
        self.assertIn("This book is XML", str(ctx.exception))

    def test_sqlite_not_gnucash(self):
        import sqlite3 as _sq

        c = _sq.connect(self.path)
        c.execute("CREATE TABLE x (y)")
        c.commit()
        c.close()
        with self.assertRaises(BookError) as ctx:
            Book(self.path)
        self.assertIn("Not a GnuCash book", str(ctx.exception))

    def test_reads_accounts(self):
        _make_book(self.path)
        book = Book(self.path)
        self.addCleanup(book.close)
        names = {a.name for a in book.accounts()}
        self.assertIn("Checking", names)
        bank = next(a for a in book.accounts() if a.name == "Checking")
        self.assertEqual(bank.account_type, "BANK")
        self.assertTrue(any(a.guid == bank.guid for a in book.eligible("checking")))

    def test_sum_fractions_round_once(self):
        _make_book(self.path)
        book = Book(self.path)
        self.addCleanup(book.close)
        self.assertEqual(book.summed_quantity_cents([(5, 1000), (5, 1000)]), 1)
