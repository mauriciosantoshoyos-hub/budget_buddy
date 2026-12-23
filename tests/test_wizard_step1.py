"""Wizard step 1 helpers on a synthetic book (§6.0, §6.2)."""

import tempfile
import unittest
from pathlib import Path

from budgetbuddy.gnucash import Book
from budgetbuddy.wizard import account_summary, debt_defaults, load_wizard_book
from tests.test_audit import _BookWriter


class Step1Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "book.gnucash"
        w = _BookWriter(path)
        w.tx("2026-01-01", "Opening Balance", ("bank", 500000), ("salary", -500000))
        w.tx("2026-01-01", "Opening Balance", ("visa", -20000), ("food", 20000))
        w.tx("2026-02-07", "VISA PAY", ("bank", -15000), ("visa", 15000))
        w.tx("2026-03-09", "VISA PAY", ("bank", -12000), ("visa", 12000))
        w.tx("2026-03-02", "template", ("tbank", -99999), ("visa", 99999))
        w.close()
        self.book = Book(path)
        self.addCleanup(self.book.close)

    def test_day1_opening_balance_is_left_out_but_reported(self):
        jan = account_summary(load_wizard_book(self.book, "2026-01"), "bank", "2026-01")
        self.assertEqual((jan["balance"], jan["used"], jan["day1_count"]), (0, True, 1))
        feb = account_summary(load_wizard_book(self.book, "2026-02"), "bank", "2026-02")
        self.assertEqual((feb["balance"], feb["day1_count"]), (500000, 0))
        self.assertEqual(account_summary(load_wizard_book(self.book, "2026-02"), "visa", "2026-02")["balance"], 20000)  # flipped

    def test_unused_account(self):
        info = account_summary(load_wizard_book(self.book, "2026-02"), "power", "2026-02")
        self.assertEqual((info["balance"], info["used"]), (0, False))

    def test_debt_defaults_from_latest_bank_payment(self):
        d = debt_defaults(load_wizard_book(self.book, "2026-04"), "visa", "2026-04")
        self.assertEqual(d, {"due_day": 9, "pay_from_guid": "bank", "payment": 12000})
        self.assertEqual(debt_defaults(load_wizard_book(self.book, "2026-03"), "visa", "2026-03")["due_day"], 7)
        self.assertEqual(debt_defaults(load_wizard_book(self.book, "2026-02"), "visa", "2026-02"), {})


if __name__ == "__main__":
    unittest.main()
