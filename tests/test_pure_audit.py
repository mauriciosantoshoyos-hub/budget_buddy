"""Hand-checked tests of the pure audit / detection / wizard core (§6.1–§6.4).

Every input is built directly as a frozen BudgetData and BookData: no SQLite.
"""

import dataclasses
import unittest
from decimal import Decimal
from types import MappingProxyType

from budgetbuddy.audit import audit_window, ignore_row, run_audit, sync_plan
from budgetbuddy.detect import (
    Member,
    _already_tracked,
    _median,
    _recurring_members,
    detect_debt_payment,
    detect_recurring,
    is_debt_payment,
    tolerance_cents,
)
from budgetbuddy.errors import ValidationError
from budgetbuddy.gnucash import (
    BookAccount,
    BookChart,
    BookData,
    BookSplit,
    BookTx,
    balance_on,
)
from budgetbuddy.model import Entity, EntityType
from budgetbuddy.snapshot import BudgetData, Ignore, Rule
from budgetbuddy.wizard import (
    NewAccount,
    account_summary,
    candidate_fields,
    debt_defaults,
    plan_book_import,
)

_ACCOUNTS = {
    "root": ("Root", "ROOT"),
    "bank": ("Checking", "BANK"),
    "bank2": ("Savings", "BANK"),
    "visa": ("Visa", "CREDIT"),
    "loan": ("Car Loan", "LIABILITY"),
    "rent": ("Rent", "EXPENSE"),
    "power": ("Power", "EXPENSE"),
    "gym": ("Gym", "EXPENSE"),
    "ins": ("Insurance", "EXPENSE"),
    "interest": ("Interest", "EXPENSE"),
    "salary": ("Salary", "INCOME"),
}
CHART = BookChart(
    MappingProxyType(
        {
            g: BookAccount(g, name, typ, None if g == "root" else "root", False, False, "usd", "" if g == "root" else name)
            for g, (name, typ) in _ACCOUNTS.items()
        }
    ),
    root_guid="root",
    currency="usd",
)
TYPES = (
    EntityType(1, "Checking Account", "checking", None),
    EntityType(2, "Credit Card", "card", None),
    EntityType(3, "Loan", "loan", None),
    EntityType(4, "Monthly Expense", "expense", "monthly"),
    EntityType(5, "Yearly Expense", "expense", "yearly"),
    EntityType(6, "Monthly Income", "income", "monthly"),
)
SETTINGS = {"match_window_days": 5, "tolerance_pct": "10", "tolerance_abs": 500, "stale_months": 3}


def tx(guid, day, desc, *legs):
    """A transaction on local ``day``; legs are (account, cents as GnuCash signs them)."""
    splits = tuple(BookSplit(f"{guid}s{i}", acc, cents, 100) for i, (acc, cents) in enumerate(legs))
    return BookTx(guid, day, f"{day} 12:00:00", f"{day} 13:00:00", desc, splits)


def book(*txs, first="2024-01", last="2027-12", opening=None):
    return BookData(
        CHART, first, last, tuple(txs), MappingProxyType(opening or {}),
        frozenset(s.account_guid for t in txs for s in t.splits if s.quantity_num),
    )


def ent(eid, kind, name, freq=None, start="2025-01", **kw):
    return Entity(id=eid, type_id=1, name=name, start_month=start, extra={"kind": kind, "frequency": freq}, **kw)


CHK = ent(1, "checking", "Checking", gnucash_account="bank", balance=None, balance_as_of="2025-01")


def data(*entities, amounts=None, rules=None, ignored=(), **settings):
    return BudgetData(
        entities=(CHK, *entities),
        types=TYPES,
        amounts=MappingProxyType({k: tuple(v) for k, v in (amounts or {}).items()}),
        rules=MappingProxyType(rules or {}),
        ignored=tuple(ignored),
        settings=MappingProxyType({**SETTINGS, **settings}),
    )


def kinds(result, eid):
    return [f.finding_type for f in result.findings if f.entity_id == eid]


def monthly_payments(prefix, acc, cents, days, desc="PAY"):
    """One expense paid from the bank per day in ``days``."""
    return [tx(f"{prefix}{i}", d, desc, ("bank", -cents), (acc, cents)) for i, d in enumerate(days)]


class ToleranceTests(unittest.TestCase):
    def test_percent_part_rounds_half_up(self):
        # 10 % of $100.05 = $10.005 -> $10.01 (half up), not $10.00.
        self.assertEqual(tolerance_cents(10005, "10", 0), 1001)
        # The absolute part wins when larger: max($10.01, $20.00).
        self.assertEqual(tolerance_cents(10005, "10", 2000), 2000)
        # The sign of the amount doesn't matter.
        self.assertEqual(tolerance_cents(-10005, "10", 0), 1001)
        # 2.5 % of $1.00 = 2.5 cents -> 3 cents.
        self.assertEqual(tolerance_cents(100, "2.5", 0), 3)

    def _power(self, paid):
        power = ent(2, "expense", "Power", "monthly", gnucash_account="power", due_day=12, pay_from=1)
        d = data(power, amounts={2: [("2025-01", 10005)]}, tolerance_abs=0)
        b = book(*monthly_payments("p", "power", paid, ["2026-01-12", "2026-02-12", "2026-03-12"]))
        return run_audit(d, b, "2026-03")

    def test_drift_exactly_at_the_tolerance_is_not_reported(self):
        # |$110.06 − $100.05| = $10.01 = the tolerance -> no finding.
        self.assertEqual(kinds(self._power(11006), 2), [])

    def test_one_cent_over_is_amount_drift(self):
        # |$110.07 − $100.05| = $10.02 > $10.01.
        (f,) = [f for f in self._power(11007).findings if f.entity_id == 2]
        self.assertEqual(f.finding_type, "amount_drift")
        self.assertEqual(f.message, "Power is $100.05 in app, $110.07 in GnuCash")
        self.assertEqual((f.matched_amount, f.month, f.can_update_amount), (11007, "2026-03", True))

    def test_rule_tolerance_beats_settings(self):
        power = ent(2, "expense", "Power", "monthly", gnucash_account="power", due_day=12, pay_from=1)
        d = data(power, amounts={2: [("2025-01", 10000)]}, rules={2: Rule(None, "0", 0)})
        b = book(*monthly_payments("p", "power", 10001, ["2026-01-12", "2026-02-12", "2026-03-12"]))
        # Settings would allow max(10 % of $100, $5) = $10; the rule allows $0, so 1 cent drifts.
        self.assertEqual(kinds(run_audit(d, b, "2026-03"), 2), ["amount_drift"])


class MatchWindowTests(unittest.TestCase):
    RENT = ent(2, "expense", "Rent", "monthly", gnucash_account="rent", due_day=2, pay_from=1)

    def audit(self, day, month):
        d = data(self.RENT, amounts={2: [("2025-01", 90000)]})
        jan = monthly_payments("j", "rent", 90000, ["2026-01-02"])
        return run_audit(d, book(*jan, *monthly_payments("x", "rent", 90000, [day])), month)

    def test_payment_late_in_february_matches_the_march_occurrence(self):
        # Feb 27 is 3 days before Mar 2 (window 5) and 25 days after Feb 2:
        # nearest is March, so March is matched and February is Missing.
        self.assertEqual(kinds(self.audit("2026-02-27", "2026-03"), 2), [])
        self.assertEqual(kinds(self.audit("2026-02-27", "2026-02"), 2), ["missing"])

    def test_outside_the_window_is_missing(self):
        # Feb 24 is 6 days before Mar 2: outside the 5-day window.
        self.assertEqual(kinds(self.audit("2026-02-24", "2026-03"), 2), ["missing"])

    def test_wrong_direction_is_missing_not_drift(self):
        # A refund (money into the bank) never matches an expense.
        d = data(self.RENT, amounts={2: [("2025-01", 90000)]})
        refund = tx("r", "2026-03-02", "RENT REFUND", ("bank", 90000), ("rent", -90000))
        b = book(*monthly_payments("j", "rent", 90000, ["2026-01-02", "2026-02-02"]), refund)
        (f,) = [f for f in run_audit(d, b, "2026-03").findings if f.entity_id == 2]
        self.assertEqual((f.finding_type, f.message), ("missing", "Rent: no matching GnuCash transaction"))

    def test_one_transaction_fills_one_occurrence_only(self):
        # Two entities on the same book account: the one payment goes to the
        # nearer occurrence (Rent on the 2nd, 0 days), Storage on the 4th is Missing.
        storage = ent(3, "expense", "Storage", "monthly", gnucash_account="rent", due_day=4, pay_from=1)
        d = data(self.RENT, storage, amounts={2: [("2025-01", 90000)], 3: [("2025-01", 90000)]})
        b = book(*monthly_payments("j", "rent", 90000, ["2026-01-02", "2026-02-02", "2026-03-02"]))
        r = run_audit(d, b, "2026-03")
        self.assertEqual((kinds(r, 2), kinds(r, 3)), ([], ["missing"]))


class StaleTests(unittest.TestCase):
    """stale_months = 3, audited in June 2026: monthly items need a match in Apr–Jun."""

    def test_monthly_item_without_a_match_in_its_window(self):
        gym = ent(2, "expense", "Gym", "monthly", gnucash_account="gym", due_day=3, pay_from=1)
        d = data(gym, amounts={2: [("2025-01", 4000)]})
        r = run_audit(d, book(*monthly_payments("g", "gym", 4000, ["2026-02-03", "2026-03-03"])), "2026-06")
        (stale,) = [f for f in r.findings if f.entity_id == 2 and f.finding_type == "stale"]
        self.assertEqual(stale.message, "Gym: no GnuCash match in the last 3 months (cancelled?)")
        self.assertEqual(stale.match_months, ("2026-02", "2026-03"))
        # A match in April (the window's first month) is enough.
        r = run_audit(d, book(*monthly_payments("g", "gym", 4000, ["2026-04-03"])), "2026-06")
        self.assertNotIn("stale", kinds(r, 2))

    def test_too_new_to_be_stale(self):
        # Start May 2026 is after the window start (Apr): not Stale yet.
        gym = ent(2, "expense", "Gym", "monthly", start="2026-05", gnucash_account="gym", due_day=3, pay_from=1)
        r = run_audit(data(gym, amounts={2: [("2026-05", 4000)]}), book(), "2026-06")
        self.assertNotIn("stale", kinds(r, 2))

    def test_yearly_item_gets_13_months(self):
        # Window = Jun 2025 – Jun 2026. Paid Jun 11 2025: inside, not Stale.
        ins = ent(2, "expense", "Insurance", "yearly", gnucash_account="ins", due_day=11, due_month=6, pay_from=1)
        d = data(ins, amounts={2: [("2024-01", 120000)]})
        r = run_audit(d, book(*monthly_payments("i", "ins", 120000, ["2025-06-11"])), "2026-06")
        self.assertNotIn("stale", kinds(r, 2))
        # Paid May 11 2025 only: outside, Stale over 13 months.
        r = run_audit(d, book(*monthly_payments("i", "ins", 120000, ["2025-05-11"])), "2026-06")
        msgs = [f.message for f in r.findings if f.entity_id == 2 and f.finding_type == "stale"]
        self.assertEqual(msgs, ["Insurance: no GnuCash match in the last 13 months (cancelled?)"])

    def test_loan_counts_as_monthly(self):
        # A loan has no frequency, so it gets stale_months (3), not 13: a
        # payment in December 2025 doesn't cover Apr–Jun 2026.
        loan = ent(2, "loan", "Car", gnucash_account="loan", due_day=5, pay_from=1, balance=900000,
                   balance_as_of="2025-01")
        d = data(loan, amounts={2: [("2025-01", 50000)]})
        pay = tx("l", "2025-12-05", "CAR LOAN", ("bank", -50000), ("loan", 45000), ("interest", 5000))
        r = run_audit(d, book(pay), "2026-06")
        self.assertIn("stale", kinds(r, 2))


class RecurringTestTests(unittest.TestCase):
    @staticmethod
    def members(*days, amount=1000):
        return [
            Member(f"t{i}", d.replace("-", ""), "", "SUB", amount, "gym", "bank", int(d[8:]), int(d[5:7]))
            for i, d in enumerate(days)
        ]

    def test_monthly_gaps_25_and_35_days_pass(self):
        # Jan 1 -> Jan 26 = 25 days, Jan 26 -> Mar 2 = 35 days.
        kept = _recurring_members(self.members("2026-01-01", "2026-01-26", "2026-03-02"), "monthly", "2026-03", "10", 0)
        self.assertEqual([m.post_date for m in kept], ["20260101", "20260126", "20260302"])

    def test_monthly_gaps_24_or_36_days_fail(self):
        # Jan 1 -> Jan 25 = 24 days.
        self.assertIsNone(_recurring_members(self.members("2026-01-01", "2026-01-25", "2026-02-25"), "monthly",
                                             "2026-02", "10", 0))
        # Jan 1 -> Feb 6 = 36 days.
        self.assertIsNone(_recurring_members(self.members("2026-01-01", "2026-02-06", "2026-03-08"), "monthly",
                                             "2026-03", "10", 0))

    def test_monthly_needs_three_and_a_recent_one(self):
        self.assertIsNone(_recurring_members(self.members("2026-01-05", "2026-02-05"), "monthly", "2026-02", "10", 0))
        days = ("2026-01-05", "2026-02-05", "2026-03-05")
        # Latest in March: fine for April (recent = March or April), not for May.
        self.assertIsNotNone(_recurring_members(self.members(*days), "monthly", "2026-04", "10", 0))
        self.assertIsNone(_recurring_members(self.members(*days), "monthly", "2026-05", "10", 0))

    def test_yearly_gaps_350_to_380_days(self):
        # 2025-03-10 -> 2026-03-10 = 365 days; two members are enough.
        self.assertIsNotNone(_recurring_members(self.members("2025-03-10", "2026-03-10"), "yearly", "2026-12",
                                                "10", 0))
        # 2025-03-10 -> 2026-03-25 = 380 days (passes); -> 2026-03-26 = 381 (fails).
        self.assertIsNotNone(_recurring_members(self.members("2025-03-10", "2026-03-25"), "yearly", "2026-03",
                                                "10", 0))
        self.assertIsNone(_recurring_members(self.members("2025-03-10", "2026-03-26"), "yearly", "2026-03", "10", 0))
        # 2025-03-10 -> 2026-02-23 = 350 (passes); -> 2026-02-22 = 349 (fails).
        self.assertIsNotNone(_recurring_members(self.members("2025-03-10", "2026-02-23"), "yearly", "2026-02",
                                                "10", 0))
        self.assertIsNone(_recurring_members(self.members("2025-03-10", "2026-02-22"), "yearly", "2026-02", "10", 0))
        # Latest Mar 2026 is more than 12 months before Apr 2027 (recent_from = Apr 2026).
        self.assertIsNone(_recurring_members(self.members("2025-03-10", "2026-03-10"), "yearly", "2027-04", "10", 0))

    def test_median_with_even_count(self):
        # (4000 + 4001) / 2 = 4000.5 -> 4001 (half up); (2 + 3) / 2 = 2.5 -> 3.
        self.assertEqual(_median([4001, 4000]), 4001)
        self.assertEqual(_median([10, 1, 3, 2]), 3)
        self.assertEqual(_median([5, 1, 3]), 3)

    def test_tolerance_is_around_the_median(self):
        # Amounts 1000, 1000, 1200, 1200: median (1000 + 1200) / 2 = 1100.
        # With 0 % and $1.00, each is exactly $1.00 off: all four kept.
        days = ("2026-01-05", "2026-02-05", "2026-03-05", "2026-04-05")
        group = [dataclasses.replace(m, amount=a)
                 for m, a in zip(self.members(*days), (1000, 1000, 1200, 1200), strict=True)]
        self.assertEqual(len(_recurring_members(group, "monthly", "2026-04", "0", 100)), 4)
        # With 99 cents none is within, so the group fails.
        self.assertIsNone(_recurring_members(group, "monthly", "2026-04", "0", 99))


class DebtPaymentTests(unittest.TestCase):
    LOAN = (("bank", -50000), ("loan", 45000), ("interest", 5000))

    def test_is_debt_payment(self):
        split = lambda acc, c: BookSplit(acc, acc, c, 100)
        self.assertTrue(is_debt_payment(CHART, [split(a, c) for a, c in self.LOAN]))
        # Borrowing more (credit to the loan) isn't a payment.
        self.assertFalse(is_debt_payment(CHART, [split("bank", 50000), split("loan", -50000)]))
        # A card charge has no BANK split.
        self.assertFalse(is_debt_payment(CHART, [split("visa", -1599), split("power", 1599)]))

    def test_loan_payments_are_not_detection_input(self):
        days = ("2026-01-05", "2026-02-05", "2026-03-05")
        loan = book(*[tx(f"l{i}", d, "CAR LOAN", *self.LOAN) for i, d in enumerate(days)])
        self.assertEqual(detect_recurring(data(), loan, "2026-03"), ())
        # The same interest without the loan split is an ordinary recurring expense.
        plain = book(*[tx(f"l{i}", d, "CAR LOAN", ("bank", -5000), ("interest", 5000)) for i, d in enumerate(days)])
        (cand,) = detect_recurring(data(), plain, "2026-03")
        self.assertEqual((cand.name, cand.amount, cand.day, cand.counter_guid), ("CAR LOAN", 5000, 5, "interest"))

    def test_step1_loan_detection_takes_the_bank_amount(self):
        days = ("2026-01-05", "2026-02-05", "2026-03-05")
        b = book(*[tx(f"l{i}", d, "CAR LOAN", *self.LOAN) for i, d in enumerate(days)])
        m = detect_debt_payment(b, "loan", "2026-03", "10", 0)
        # The BANK split's $500.00, not the $450.00 principal.
        self.assertEqual((m.amount, m.day, m.counter_guid, m.tx_guid), (50000, 5, "bank", "l2"))
        self.assertEqual(debt_defaults(b, "loan", "2026-03"),
                         {"due_day": 5, "pay_from_guid": "bank", "payment": 50000})


class RuleOnlyTrackingTests(unittest.TestCase):
    PAYROLL = tuple(tx(f"p{i}", d, f"ACME PAYROLL {1000 + i}", ("bank", 200000), ("salary", -200000))
                    for i, d in enumerate(("2026-01-15", "2026-02-15", "2026-03-15")))

    def test_a_rule_tracks_its_group(self):
        pay = ent(2, "income", "Paycheck", "monthly", deposit_day=15, deposit_to=1)
        untracked = data(pay, amounts={2: [("2025-01", 200000)]})
        (cand,) = detect_recurring(untracked, book(*self.PAYROLL), "2026-03")
        # Digit runs of 4+ are masked in the key; the name is the latest description.
        self.assertEqual((cand.key, cand.name, cand.kind), ("d:acme payroll #", "ACME PAYROLL 1002", "income"))
        tracked = data(pay, amounts={2: [("2025-01", 200000)]}, rules={2: Rule("payroll", None, None)})
        self.assertTrue(_already_tracked(tracked, CHART, cand))
        self.assertEqual(detect_recurring(tracked, book(*self.PAYROLL), "2026-03"), ())
        # The rule also matches in the audit: no Missing, no Stale.
        self.assertEqual(kinds(run_audit(tracked, book(*self.PAYROLL), "2026-03"), 2), [])

    def test_blank_or_other_rule_text_does_not_track(self):
        pay = ent(2, "income", "Paycheck", "monthly", deposit_day=15, deposit_to=1)
        for text in ("  ", "bonus"):
            d = data(pay, amounts={2: [("2025-01", 200000)]}, rules={2: Rule(text, None, None)})
            self.assertEqual(len(detect_recurring(d, book(*self.PAYROLL), "2026-03")), 1, text)


class BalanceAndActionTests(unittest.TestCase):
    def test_balance_on_adds_the_opening_and_flips_debts(self):
        b = book(
            tx("a", "2026-01-10", "x", ("bank", -2500), ("power", 2500)),
            tx("b", "2026-02-01", "x", ("bank", -1000), ("power", 1000)),
            tx("c", "2026-01-20", "x", ("visa", -1599), ("power", 1599)),
            first="2026-01", last="2026-03", opening={"bank": Decimal("100.00"), "visa": Decimal("-10.00")},
        )
        # $100.00 − $25.00 = $75.00 on Feb 1 (the Feb 1 payment is not before it).
        self.assertEqual(balance_on(b, "bank", "2026-02"), 7500)
        self.assertEqual(balance_on(b, "bank", "2026-03"), 6500)
        # Card owed: −(−$10.00 − $15.99) = $25.99.
        self.assertEqual(balance_on(b, "visa", "2026-02"), 2599)
        # Outside the window (Jan … Apr) there's no answer.
        self.assertIsNone(balance_on(b, "bank", "2025-12"))
        self.assertIsNone(balance_on(b, "bank", "2026-05"))

    def test_balance_drift_and_sync_plan(self):
        chk = ent(1, "checking", "Checking", gnucash_account="bank", balance=10000, balance_as_of="2026-02",
                  target_month="2026-01")
        d = BudgetData(entities=(chk,), types=TYPES, settings=MappingProxyType(SETTINGS))
        b = book(tx("a", "2026-01-10", "x", ("bank", 7500), ("salary", -7500)),
                 tx("b", "2026-02-10", "x", ("bank", -500), ("power", 500)))
        (f,) = run_audit(d, b, "2026-03").findings
        # App $100.00 vs book $75.00 on Feb 1; Mar 1 book balance $70.00.
        self.assertEqual((f.finding_type, f.message, f.month, f.book_balance),
                         ("balance_drift", "Checking: app $100.00, book $75.00", "2026-02", 7000))
        plan = sync_plan(chk, f, "2026-03")
        self.assertEqual((plan.balance, plan.balance_as_of, plan.clear_target), (7000, "2026-03", True))
        self.assertIn("2026-01 cleared", plan.message)

    def test_ignore_scopes(self):
        gym = ent(2, "expense", "Gym", "monthly", gnucash_account="gym", due_day=3, pay_from=1)
        base = {"amounts": {2: [("2025-01", 4000)]}}
        r = run_audit(data(gym, **base), book(), "2026-03")
        miss = next(f for f in r.findings if f.finding_type == "missing")
        self.assertEqual(ignore_row(miss), Ignore("missing", 2, None, None, "2026-03"))
        # A Stale ignore from February hides March's Stale (no Stale-match since).
        d = data(gym, **base, ignored=[Ignore("missing", 2, None, None, "2026-03"),
                                       Ignore("stale", 2, None, None, "2026-02")])
        found = {f.finding_type: f for f in run_audit(d, book(), "2026-03").findings}
        self.assertTrue(found["missing"].ignored)
        self.assertEqual((found["stale"].ignored, found["stale"].ignore_month), (True, "2026-02"))
        # A Stale-match after the ignore ends it. With a 1-month Stale window,
        # a February match leaves March Stale, but it falls in Jan–Mar after a
        # January ignore, so that ignore no longer hides it.
        d = data(gym, **base, ignored=[Ignore("stale", 2, None, None, "2026-01")], stale_months=1)
        feb = book(*monthly_payments("g", "gym", 4000, ["2026-02-03"]))
        stale = next(f for f in run_audit(d, feb, "2026-03").findings if f.finding_type == "stale")
        self.assertEqual((stale.match_months, stale.ignored), (("2026-02",), False))

    def test_audit_window_reaches_old_ignores_and_balances(self):
        chk = ent(1, "checking", "Checking", gnucash_account="bank", balance=0, balance_as_of="2027-09")
        d = BudgetData(entities=(chk,), settings=MappingProxyType(SETTINGS),
                       ignored=(Ignore("stale", 1, None, None, "2020-05"),))
        # Earliest Stale ignore 2020-05; latest as-of 2027-09 beyond Mar 2026 + 13 = Apr 2027.
        self.assertEqual(audit_window(d, "2026-03"), ("2020-05", "2027-09"))


class WizardPlanTests(unittest.TestCase):
    def test_new_checking_pays_the_new_card(self):
        b = book(tx("a", "2026-02-10", "x", ("bank", 7500), ("salary", -7500)),
                 tx("v", "2026-02-07", "VISA", ("bank", -3000), ("visa", 3000)))
        d = BudgetData(entities=(), types=TYPES, settings=MappingProxyType(SETTINGS))
        plan = plan_book_import(d, b, "2026-03", ["bank", "visa"])
        (bank,) = plan.banks
        self.assertEqual((bank["type_id"], bank["balance"], bank["balance_as_of"]), (1, 4500, "2026-03"))
        (visa,) = plan.debts
        # Due day and pay-from from the last payment (Feb 7, from "bank", created in this import).
        self.assertEqual((visa["due_day"], visa["pay_from"], visa["amount"], visa["balance"]),
                         (7, NewAccount("bank"), None, -3000))

    def test_cards_need_a_checking_account(self):
        d = BudgetData(entities=(), types=TYPES, settings=MappingProxyType(SETTINGS))
        with self.assertRaises(ValidationError):
            plan_book_import(d, book(), "2026-03", ["visa"])
        with self.assertRaises(ValidationError):  # a loan with no payment found or entered
            plan_book_import(d, book(), "2026-03", ["bank", "loan"])

    def test_account_summary_counts_day_one(self):
        b = book(tx("a", "2026-03-01", "Opening", ("bank", 1000), ("salary", -1000)), first="2024-03", last="2026-03")
        # The day-1 deposit is not in the Mar 1 balance.
        self.assertEqual(account_summary(b, "bank", "2026-03"), {"balance": 0, "used": True, "day1_count": 1})
        self.assertEqual(account_summary(b, "bank2", "2026-03"), {"balance": 0, "used": False, "day1_count": 0})

    def test_candidate_fields_use_the_linked_account(self):
        b = book(*[tx(f"g{i}", d, "GYM 123456", ("bank", -4000), ("gym", 4000))
                   for i, d in enumerate(("2026-01-03", "2026-02-03", "2026-03-03"))])
        d = data()
        (cand,) = detect_recurring(d, b, "2026-03")
        fields = candidate_fields(d, "2026-04", cand)
        self.assertEqual(
            fields,
            {"type_id": 4, "name": "GYM 123456", "start_month": "2026-04", "gnucash_account": "gym",
             "amount": 4000, "due_day": 3, "pay_from": 1, "rule_text": "GYM"},
        )


if __name__ == "__main__":
    unittest.main()


class BookErrorPureTests(unittest.TestCase):
    def test_split_and_date_problems(self):
        from budgetbuddy.gnucash import date_problem, split_problem

        self.assertIsNone(split_problem(4500, 100))
        self.assertIsNone(split_problem(0, 0))  # a $0 split with no denominator still reads as $0
        self.assertEqual(split_problem(None, 100), "a split has no amount")
        self.assertEqual(split_problem(4500, None), "a split has no amount")
        self.assertEqual(split_problem(700, 0), "a split's amount can't be read")
        self.assertIsNone(date_problem("2026-02-28"))
        self.assertEqual(date_problem("2026-02-30"), "its date can't be read")
        self.assertEqual(date_problem("not a dat"), "its date can't be read")
        self.assertEqual(date_problem(None), "its date can't be read")

    def test_run_audit_shows_each_book_problem(self):
        from budgetbuddy.gnucash import BookProblem

        broken = dataclasses.replace(
            book(), problems=(BookProblem("t9", "  ", "", "a split has no amount"),
                              BookProblem("t8", "Water", "2026-03-05 10:59:00", "its date can't be read"))
        )
        r = run_audit(data(), broken, "2026-03")
        self.assertEqual(
            [(f.finding_type, f.message, f.ignored) for f in r.findings[:2]],
            [
                ("book_error", "(no description): a split has no amount; fix it in GnuCash", False),
                ("book_error", "Water (2026-03-05 10:59:00): its date can't be read; fix it in GnuCash", False),
            ],
        )
