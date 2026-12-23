import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from budgetbuddy.db import create_new_db
from budgetbuddy.detect import detect_recurring_from
from budgetbuddy.gnucash import Book
from budgetbuddy.model import Store
from budgetbuddy.wizard import import_book_accounts, import_recurring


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
        INSERT INTO accounts VALUES ('cc', 'Visa', 'CREDIT', 'root', 0, 0, 'usd');
        INSERT INTO accounts VALUES ('exp', 'Food', 'EXPENSE', 'root', 0, 0, 'usd');
        INSERT INTO transactions VALUES ('t1', '2026-03-15 00:00:00', '2026-03-15', 'open');
        INSERT INTO splits VALUES ('s1', 't1', 'bank', 10000, 100, 10000, 100);
        INSERT INTO splits VALUES ('s2', 't1', 'exp', -10000, 100, -10000, 100);
        INSERT INTO transactions VALUES ('t2', '2026-01-15 00:00:00', '2026-01-15', 'Groceries');
        INSERT INTO splits VALUES ('s3', 't2', 'bank', -5000, 100, -5000, 100);
        INSERT INTO splits VALUES ('s4', 't2', 'exp', 5000, 100, 5000, 100);
        INSERT INTO transactions VALUES ('t3', '2026-02-14 00:00:00', '2026-02-14', 'Groceries');
        INSERT INTO splits VALUES ('s5', 't3', 'bank', -5000, 100, -5000, 100);
        INSERT INTO splits VALUES ('s6', 't3', 'exp', 5000, 100, 5000, 100);
        INSERT INTO transactions VALUES ('t4', '2026-03-16 00:00:00', '2026-03-16', 'Groceries');
        INSERT INTO splits VALUES ('s7', 't4', 'bank', -5000, 100, -5000, 100);
        INSERT INTO splits VALUES ('s8', 't4', 'exp', 5000, 100, 5000, 100);
        """
    )
    conn.commit()
    conn.close()


class WizardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["XDG_DATA_HOME"] = str(Path(self.tmp.name) / "data")
        os.environ["XDG_CONFIG_HOME"] = str(Path(self.tmp.name) / "config")
        os.environ["XDG_STATE_HOME"] = str(Path(self.tmp.name) / "state")
        self.path = Path(self.tmp.name) / "book.gnucash"
        _make_book(self.path)
        self.book = Book(self.path)
        self.addCleanup(self.book.close)
        self.store = Store(create_new_db())
        self.addCleanup(self.store.conn.close)

    def test_balance_on_day1(self) -> None:
        self.assertEqual(self.book.balance_on("bank", "2026-04"), -5000)
        self.assertEqual(self.book.balance_on("bank", "2026-01"), 0)

    def test_import_checking_then_card(self) -> None:
        created = import_book_accounts(self.store, self.book, "2026-04", ["bank", "cc"])
        self.assertEqual(len(created), 2)
        checking = next(e for e in created if e.kind == "checking")
        card = next(e for e in created if e.kind == "card")
        self.assertEqual(checking.gnucash_account, "bank")
        self.assertEqual(checking.balance, -5000)
        self.assertEqual(checking.start_month, "2026-04")
        self.assertEqual(card.pay_from, checking.id)
        again = import_book_accounts(self.store, self.book, "2026-04", ["bank"])
        self.assertEqual(again, [])

    def test_detects_past_monthly_expense(self) -> None:
        import_book_accounts(self.store, self.book, "2026-03", ["bank"])
        found = detect_recurring_from(self.store, self.book, "2026-03")
        groceries = next(c for c in found if c.name == "Groceries")
        self.assertEqual(groceries.kind, "expense")
        self.assertEqual(groceries.frequency, "monthly")
        self.assertEqual(groceries.amount, 5000)
        created = import_recurring(self.store, self.book, "2026-03", [groceries])
        self.assertEqual(created[0].name, "Groceries")
        self.assertEqual(created[0].due_day, 16)
