import unittest

from budgetbuddy.loanhelp import (
    interest_only_floor,
    months_inclusive,
    payment_to_finish_by,
)
from budgetbuddy.money import interest_cents


def _loop(balance, apr, payment, n):
    bal = balance
    for _ in range(n):
        if bal <= 0:
            break
        bal += interest_cents(bal, apr)
        bal -= max(0, min(payment, bal))
    return bal


class LoanHelperTests(unittest.TestCase):
    def test_floor(self):
        self.assertEqual(interest_only_floor(1200000, "7.5"), 7500)
        self.assertEqual(interest_only_floor(-5, "7.5"), 0)

    def test_months_inclusive(self):
        self.assertEqual(months_inclusive("2026-12", "2026-12"), 1)
        self.assertEqual(months_inclusive("2026-12", "2029-12"), 37)

    def test_zero_apr(self):
        self.assertEqual(payment_to_finish_by(120000, "0", "2026-01", "2026-12"), 10000)
        self.assertEqual(payment_to_finish_by(120001, "0", "2026-01", "2026-12"), 10001)

    def test_smallest_cent(self):
        pay = payment_to_finish_by(1200000, "7.5", "2026-12", "2029-12")
        n = months_inclusive("2026-12", "2029-12")
        assert pay is not None
        self.assertLessEqual(_loop(1200000, "7.5", pay, n), 0)
        self.assertGreater(_loop(1200000, "7.5", pay - 1, n), 0)

    def test_target_before_as_of(self):
        with self.assertRaises(ValueError):
            payment_to_finish_by(100, "5", "2026-05", "2026-04")

    def test_unreachable(self):
        self.assertIsNone(payment_to_finish_by(99999999999, "100", "2026-01", "2026-01"))


if __name__ == "__main__":
    unittest.main()
