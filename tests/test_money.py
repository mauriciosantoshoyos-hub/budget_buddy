import unittest
from decimal import Decimal

from budgetbuddy.errors import ValidationError
from budgetbuddy.money import (
    format_money,
    interest_cents,
    parse_apr,
    parse_money,
    parse_pct,
    round_cents,
)


class MoneyTests(unittest.TestCase):
    def test_parse_plain(self):
        self.assertEqual(parse_money("12.34"), 1234)

    def test_parse_dollar_commas(self):
        self.assertEqual(parse_money("$1,000.00"), 100000)

    def test_three_decimals_refused(self):
        with self.assertRaises(ValidationError):
            parse_money("1.234")

    def test_max_accepted(self):
        self.assertEqual(parse_money("$999,999,999.99"), 99999999999)

    def test_over_max_refused(self):
        with self.assertRaises(ValidationError):
            parse_money("$1,000,000,000.00")

    def test_negative_refused_by_default(self):
        with self.assertRaises(ValidationError):
            parse_money("-1.00")

    def test_negative_balance_allowed(self):
        self.assertEqual(parse_money("-1.00", allow_negative=True), -100)

    def test_blank(self):
        self.assertIsNone(parse_money("", allow_blank=True))
        with self.assertRaises(ValidationError):
            parse_money("")

    def test_format(self):
        self.assertEqual(format_money(1234), "$12.34")
        self.assertEqual(format_money(-50), "-$0.50")

    def test_half_up(self):
        self.assertEqual(round_cents(Decimal("0.005")), 1)
        self.assertEqual(round_cents(Decimal("0.015")), 2)

    def test_apr_three_decimals(self):
        self.assertEqual(parse_apr("5.250"), "5.250")

    def test_apr_four_decimals_refused(self):
        with self.assertRaises(ValidationError):
            parse_apr("5.2501")

    def test_apr_over_100(self):
        with self.assertRaises(ValidationError):
            parse_apr("150")

    def test_pct_two_decimals(self):
        self.assertEqual(parse_pct("10.25"), "10.25")
        with self.assertRaises(ValidationError):
            parse_pct("10.255")

    def test_interest_12_percent_on_1000(self):
        self.assertEqual(interest_cents(100000, "12"), 1000)
