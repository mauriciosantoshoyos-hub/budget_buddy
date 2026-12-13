import unittest

from budgetbuddy.errors import ValidationError
from budgetbuddy.months import (
    LAST_MONTH,
    add_months,
    clamp_day,
    in_range,
    parse_month,
    surrounding_months,
)


class MonthTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_month("2026-03"), "2026-03")

    def test_bad_month(self):
        with self.assertRaises(ValidationError):
            parse_month("2026-13")
        with self.assertRaises(ValidationError):
            parse_month("1899-12")
        with self.assertRaises(ValidationError):
            parse_month("3000-01")

    def test_add_months(self):
        self.assertEqual(add_months("2026-12", 1), "2027-01")
        self.assertEqual(add_months("2026-01", -1), "2025-12")

    def test_bounds(self):
        with self.assertRaises(ValidationError):
            add_months(LAST_MONTH, 1)

    def test_clamp_feb(self):
        self.assertEqual(clamp_day(2026, 2, 31), 28)
        self.assertEqual(clamp_day(2024, 2, 31), 29)

    def test_in_range(self):
        self.assertTrue(in_range("2026-03", "2026-01", "2026-06"))
        self.assertFalse(in_range("2026-07", "2026-01", "2026-06"))
        self.assertTrue(in_range("2026-07", "2026-01", None))

    def test_surrounding_omits_out_of_bounds(self):
        months = surrounding_months("1900-01", 12)
        self.assertEqual(months[0], "1900-01")
        self.assertNotIn("1899-12", months)
