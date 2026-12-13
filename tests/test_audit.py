import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from budgetbuddy.audit import run_audit
from budgetbuddy.db import create_new_db
from budgetbuddy.gnucash import Book
from budgetbuddy.model import Store
from tests.test_gnucash import _make_book


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["XDG_DATA_HOME"] = str(Path(self.tmp.name) / "data")
        os.environ["XDG_CONFIG_HOME"] = str(Path(self.tmp.name) / "config")
        os.environ["XDG_STATE_HOME"] = str(Path(self.tmp.name) / "state")
        self.conn = create_new_db()
        self.store = Store(self.conn)
        self.book_path = Path(self.tmp.name) / "book.gnucash"
        _make_book(self.book_path)

    def tearDown(self):
        self.conn.close()

    def test_link_broken(self):
        checking = self.store.add_entity(
            {
                "type_id": next(t.id for t in self.store.types() if t.name == "Checking Account"),
                "name": "Main",
                "start_month": "2026-01",
                "balance": 1,
                "balance_as_of": "2026-01",
                "gnucash_account": "missing-guid",
            }
        )
        book = Book(self.book_path)
        self.addCleanup(book.close)
        findings = run_audit(self.store, "2026-01", book)
        types = {f.finding_type for f in findings}
        self.assertIn("link_broken", types)
        self.assertEqual(findings[0].entity_id, checking.id)
