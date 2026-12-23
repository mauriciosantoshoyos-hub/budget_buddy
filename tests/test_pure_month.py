"""Hand-checked tests of the Month tab's pure core and the money, month and loan helpers.

Every input is built in the test (no database); every expected value is worked out
by hand in the comment beside it.
"""

import unittest
from decimal import Decimal
from types import MappingProxyType

from budgetbuddy import inline
from budgetbuddy.errors import ValidationError
from budgetbuddy.loanhelp import helper_view, months_inclusive, payment_to_finish_by
from budgetbuddy.model import Entity, EntityType
from budgetbuddy.money import (
    format_money,
    interest_cents,
    parse_apr,
    parse_money,
    round_cents,
)
from budgetbuddy.months import (
    add_months,
    clamp_day,
    compare_months,
    in_range,
    last_day,
    month_after,
    month_before,
    split_month,
    surrounding_months,
)
from budgetbuddy.monthview import (
    attach_kinds,
    build_month,
    card_charges_total,
    nearest_month_with_items,
    section_key,
    status_text,
)
from budgetbuddy.snapshot import BudgetData, MonthEntry, with_kinds

TYPES = (
    EntityType(1, "Checking Account", "checking", None),
    EntityType(2, "Credit Card", "card", None),
    EntityType(3, "Loan", "loan", None),
    EntityType(4, "Monthly Expense", "expense", "monthly"),
    EntityType(5, "Monthly Income", "income", "monthly"),
    EntityType(6, "Yearly Expense", "expense", "yearly"),
)
_KIND = {t.id: (t.kind, t.frequency) for t in TYPES}


def ent(eid, type_id, name, **kw):
    """An entity of type ``type_id``, in range from 2026-01 unless ``start_month`` is given."""
    kind, freq = _KIND[type_id]
    kw.setdefault("start_month", "2026-01")
    return Entity(id=eid, type_id=type_id, name=name, extra={"kind": kind, "frequency": freq}, **kw)


def budget(entities, amounts=None, entries=None):
    """A BudgetData over ``entities``; ``amounts`` is id -> cents from 2026-01."""
    history = {eid: (("2026-01", cents),) for eid, cents in (amounts or {}).items()}
    return BudgetData(
        entities=with_kinds(tuple(entities)),
        types=TYPES,
        amounts=MappingProxyType(history),
        month_entries=MappingProxyType(entries or {}),
    )


def march():
    """The worked March 2026 example used by the totals tests (all balances as of 2026-03)."""
    entities = [
        ent(1, 1, "Main", balance=100000, balance_as_of="2026-03"),
        ent(2, 2, "Visa", balance=50000, balance_as_of="2026-03", apr="0", due_day=20, pay_from=1),
        ent(3, 4, "Netflix", due_day=5, pay_from=2),
        ent(4, 4, "Rent", due_day=1, pay_from=1, category="Home"),
        ent(5, 3, "Car", balance=300000, balance_as_of="2026-03", apr="0", due_day=10, pay_from=1),
        ent(6, 5, "Pay", deposit_day=15, deposit_to=1),
        ent(7, 4, "Gym", due_day=3, pay_from=1),
        ent(8, 6, "Insurance", due_day=1, due_month=7, pay_from=1),
    ]
    amounts = {2: None, 3: 1500, 4: 80000, 5: 25000, 6: 200000, 7: 0, 8: 60000}
    entries = {(4, "2026-03"): MonthEntry(paid=1, note="paid early")}
    return budget(entities, amounts, entries)


class BuildMonthTotals(unittest.TestCase):
    def test_worked_march(self):
        view = build_month(march(), "2026-03")
        t = view.totals
        # Income: Pay $2,000.00.
        self.assertEqual(t.income, 200000)
        # Expenses: Rent 80,000 + Visa Auto 1,500 (its Netflix charge) + Car 25,000 = 106,500.
        # Gym is a $0 bill ("—") and counts nowhere; Insurance is yearly (July), not shown.
        self.assertEqual(t.expenses, 106500)
        self.assertEqual(t.paid, 80000)  # Rent is marked paid
        self.assertEqual(t.due, 26500)  # 1,500 + 25,000
        self.assertEqual(t.left_over, 93500)  # 200,000 − 106,500
        self.assertEqual(t.checking, 100000)  # as of this month: nothing carried
        self.assertEqual(t.end_checking, 193500)  # 100,000 + 200,000 − 106,500
        self.assertEqual(
            dict(t.sections),
            {
                "checking": 100000,
                "spent_from_checking": 80000,  # Rent + Gym $0
                "credit_cards": 1500,
                "loans": 25000,
                "charged_to_cards": 1500,  # Netflix
                "income": 200000,
            },
        )

    def test_worked_march_rows(self):
        rows = build_month(march(), "2026-03").rows
        self.assertEqual([r.entity.name for r in rows["spent_from_checking"]], ["Rent", "Gym"])  # day 1, day 3
        self.assertEqual([(r.status, r.notes_glyph) for r in rows["spent_from_checking"]], [("✓ Paid", "●"), ("—", "○")])
        visa = rows["credit_cards"][0]
        self.assertEqual((visa.amount_cents, visa.auto_cents, visa.status, visa.detail, visa.pay_label),
                         (1500, 1500, "● Due", "auto $15.00", "Main"))
        car = rows["loans"][0]
        self.assertEqual((car.amount_cents, car.detail, car.day), (25000, "$3,000.00", 10))
        self.assertEqual(rows["charged_to_cards"][0].status, "On card")
        main = rows["checking"][0]
        self.assertEqual((main.amount_cents, main.detail, main.pay_label, main.day), (100000, "as of 2026-03", "", None))
        pay = rows["income"][0]
        self.assertEqual((pay.amount_cents, pay.pay_label, pay.day, pay.status), (200000, "Main", 15, ""))

    def test_yearly_item_shown_in_its_month(self):
        t = build_month(march(), "2026-07").totals
        # July adds Insurance 60,000; Rent has no month entry in July, so it is Due.
        # Expenses 80,000 + 1,500 + 25,000 + 60,000 = 166,500, all Due.
        self.assertEqual((t.expenses, t.paid, t.due), (166500, 0, 166500))

    def test_balance_carried_and_end_checking_is_next_months_start(self):
        data = budget(
            [
                ent(1, 1, "Main", balance=100000, balance_as_of="2026-02"),
                ent(2, 5, "Pay", deposit_day=15, deposit_to=1),
                ent(3, 4, "Rent", due_day=1, pay_from=1),
            ],
            {2: 200000, 3: 80000},
        )
        feb = build_month(data, "2026-02").totals
        self.assertEqual(feb.end_checking, 220000)  # 100,000 + 200,000 − 80,000
        mar = build_month(data, "2026-03")
        self.assertEqual(mar.totals.checking, 220000)  # carried: February's end
        self.assertEqual(mar.rows["checking"][0].detail, "carried from 2026-02")
        self.assertEqual(mar.totals.end_checking, 340000)  # 220,000 + 200,000 − 80,000

    def test_loan_payment_capped_at_what_is_owed(self):
        data = budget(
            [
                ent(1, 1, "Main", balance=100000, balance_as_of="2026-03"),
                ent(2, 3, "Car", balance=10000, balance_as_of="2026-03", apr="0", due_day=10, pay_from=1),
            ],
            {2: 25000},
        )
        view = build_month(data, "2026-03")
        car = view.rows["loans"][0]
        # It owes $100.00 at 0% APR, so the $250.00 payment really comes to $100.00.
        self.assertEqual((car.amount_cents, car.detail), (10000, "$100.00 · last payment $100.00"))
        self.assertEqual((view.totals.expenses, view.totals.end_checking), (10000, 90000))  # 100,000 − 10,000

    def test_same_name_rows_marked(self):
        data = budget([ent(1, 1, "Main", balance=0, balance_as_of="2026-01"),
                       ent(2, 4, "Rent", due_day=1, pay_from=1), ent(3, 4, " rent ", due_day=2, pay_from=1)],
                      {2: 100, 3: 200})
        rows = build_month(data, "2026-01").rows["spent_from_checking"]
        self.assertEqual([r.overlap_with for r in rows],
                         [(" rent  (Monthly Expense, from 2026-01)",), ("Rent (Monthly Expense, from 2026-01)",)])

    def test_input_not_changed(self):
        data = march()
        build_month(data, "2026-03")
        self.assertEqual(data, march())  # a fresh copy: nothing in the snapshot was changed


class MonthHelpers(unittest.TestCase):
    def test_card_charges_total_counts_shown_charges_only(self):
        data = budget([ent(1, 2, "Visa"), ent(2, 4, "A", pay_from=1), ent(3, 4, "B", pay_from=1),
                       ent(4, 6, "Yearly", due_month=7, pay_from=1), ent(5, 4, "Later", pay_from=1, start_month="2026-05")],
                      {2: 1000, 3: 250, 4: 9900, 5: 7})
        self.assertEqual(card_charges_total(data, 1, "2026-03"), 1250)  # A + B
        self.assertEqual(card_charges_total(data, 1, "2026-07"), 1000 + 250 + 9900 + 7)

    def test_status_text(self):
        data = march()
        rent = data.entities[3]
        self.assertEqual(status_text(data, rent, "2026-03", 80000), "✓ Paid")
        self.assertEqual(status_text(data, rent, "2026-04", 80000), "● Due")
        self.assertEqual(status_text(data, rent, "2026-04", 0), "—")
        self.assertEqual(status_text(data, data.entities[2], "2026-03", 1500), "On card")
        self.assertEqual(status_text(data, data.entities[5], "2026-03", 200000), "")

    def test_attach_kinds_copies(self):
        data = budget([ent(1, 2, "Visa"), ent(2, 4, "Netflix", pay_from=1)])
        bare = ent(2, 4, "Netflix", pay_from=1)
        attached = attach_kinds(data, bare)
        self.assertEqual(attached.extra["pay_from_kind"], "card")
        self.assertNotIn("pay_from_kind", bare.extra)
        self.assertEqual(section_key(attached), "charged_to_cards")
        self.assertEqual(section_key(bare), "spent_from_checking")  # no kind known: not a card charge

    def test_nearest_month_with_items(self):
        self.assertIsNone(nearest_month_with_items(budget([]), "2026-01"))
        data = budget([ent(1, 4, "A", start_month="2026-06"), ent(2, 4, "B", start_month="2025-01", end_month="2025-10")])
        self.assertIsNone(nearest_month_with_items(data, "2025-05"))  # B is in range
        self.assertEqual(nearest_month_with_items(data, "2026-01"), "2025-10")  # 3 back vs 5 ahead
        self.assertEqual(nearest_month_with_items(data, "2026-02"), "2026-06")  # 4 back vs 4 ahead: the later wins


class InlinePure(unittest.TestCase):
    def test_start_editor(self):
        data = march()
        visa, rent, main = data.entities[1], data.entities[3], data.entities[0]
        self.assertEqual(inline.start_editor(data, visa, "amount", "2026-03"), inline.Editor("", hint="auto $15.00"))
        self.assertEqual(inline.start_editor(data, rent, "amount", "2026-03").text, "$800.00")
        self.assertEqual(inline.start_editor(data, main, "amount", "2026-03").text, "$1,000.00")
        self.assertEqual(inline.start_editor(data, rent, "pay", "2026-03").text, "Main")
        self.assertEqual(inline.start_editor(data, rent, "day", "2026-03").text, "1")
        with self.assertRaises(ValidationError):
            inline.start_editor(data, main, "day", "2026-03")

    def test_categories_sorted_like_nocase(self):
        data = budget([ent(1, 4, "a", category="home"), ent(2, 4, "b", category="Auto"),
                       ent(3, 4, "c", category="home"), ent(4, 4, "d", category="")])
        self.assertEqual(inline.categories(data), ("Auto", "home"))

    def test_plan_edit(self):
        data = march()
        rent, visa, main = data.entities[3], data.entities[1], data.entities[0]
        self.assertEqual(inline.plan_edit(data, rent, "amount", " 800 ", "2026-03"), inline.NoChange())
        self.assertEqual(inline.plan_edit(data, rent, "amount", "$810.50", "2026-03"), inline.SetAmount(81050))
        self.assertEqual(inline.plan_edit(data, visa, "amount", "", "2026-03"), inline.NoChange())  # already Auto
        self.assertEqual(inline.plan_edit(data, main, "amount", "-5", "2026-03"),
                         inline.UpdateFields(MappingProxyType({"balance": -500, "balance_as_of": "2026-03"})))
        day = inline.plan_edit(data, rent, "day", "15", "2026-03")
        self.assertEqual((dict(day.fields), day.may_fork), ({"due_day": 15}, True))
        name = inline.plan_edit(data, rent, "name", " Lease ", "2026-03")
        self.assertEqual((dict(name.fields), name.warn_overlap), ({"name": "Lease"}, True))
        for column, text, message in (("day", "32", "Due day must be 1–31."), ("name", " ", "Name cannot be blank."),
                                      ("pay", "Nope", "Pick an account from the list."),
                                      ("amount", "", "Amount is required.")):
            with self.assertRaises(ValidationError) as cm:
                inline.plan_edit(data, rent, column, text, "2026-03")
            self.assertEqual(str(cm.exception), message)


class MoneyMath(unittest.TestCase):
    def test_interest_half_up(self):
        self.assertEqual(interest_cents(5050, "12"), 51)  # $50.50 × 1% = 50.5¢ -> 51¢
        self.assertEqual(interest_cents(5049, "12"), 50)  # 50.49¢ -> 50¢
        self.assertEqual(interest_cents(523456, "21.37"), 9322)  # $5,234.56 × 21.37% / 12 = $93.2188 -> $93.22
        self.assertEqual(interest_cents(0, "20"), 0)
        self.assertEqual(interest_cents(-100000, "20"), 0)  # a credit balance earns nothing

    def test_round_cents(self):
        self.assertEqual(round_cents(Decimal("2.675")), 268)  # float round() would give 2.67
        self.assertEqual(round_cents(Decimal("-0.005")), -1)  # half away from zero
        self.assertEqual(round_cents(Decimal("0.0049")), 0)

    def test_parse_money_edges(self):
        self.assertEqual(parse_money(" $ 1,234.5 "), 123450)
        self.assertEqual(parse_money("0.10"), 10)
        self.assertEqual(parse_money("-$5", allow_negative=True), -500)
        self.assertEqual(parse_money("-0", allow_negative=True), 0)
        for bad in ("1,23", "1234,567", "$-5", ".5", "5.", "1e3", "nan", "１２", "12 34"):
            with self.assertRaises(ValidationError, msg=bad):
                parse_money(bad, allow_negative=True)

    def test_format_money(self):
        self.assertEqual(format_money(0), "$0.00")
        self.assertEqual(format_money(-123456789), "-$1,234,567.89")
        self.assertEqual(format_money(99999999999), "$999,999,999.99")

    def test_parse_apr(self):
        self.assertEqual(parse_apr(" 7.5% "), "7.5")
        self.assertEqual(parse_apr(".5"), "0.5")
        self.assertEqual(parse_apr("5."), "5")
        self.assertEqual(parse_apr("100"), "100")
        for bad in ("1e1", "nan", "-1", "100.001"):
            with self.assertRaises(ValidationError, msg=bad):
                parse_apr(bad)


class MonthMath(unittest.TestCase):
    def test_year_boundaries(self):
        self.assertEqual(add_months("2026-01", -13), "2024-12")
        self.assertEqual(add_months("1999-12", 1), "2000-01")
        self.assertEqual(add_months("2026-03", 24), "2028-03")
        self.assertEqual(add_months("2026-06", 0), "2026-06")
        self.assertEqual(month_before("2027-01"), "2026-12")
        self.assertEqual(month_after("2026-12"), "2027-01")
        with self.assertRaises(ValidationError):
            add_months("1900-01", -1)

    def test_days(self):
        self.assertEqual(split_month("2026-09"), (2026, 9))
        self.assertEqual(last_day(2100, 2), 28)  # divisible by 100, not 400: not a leap year
        self.assertEqual(last_day(2000, 2), 29)  # divisible by 400: leap year
        self.assertEqual(clamp_day(2026, 4, 31), 30)
        self.assertEqual(clamp_day(2026, 4, 15), 15)

    def test_ranges(self):
        self.assertTrue(in_range("2026-01", "2026-01", "2026-01"))  # both ends count
        self.assertEqual(compare_months("2026-12", "2027-01"), -1)
        self.assertEqual(compare_months("2027-01", "2027-01"), 0)
        self.assertEqual(surrounding_months("2026-01", 1), ["2025-12", "2026-01", "2026-02"])
        self.assertEqual(surrounding_months("2999-12", 2), ["2999-10", "2999-11", "2999-12"])
        self.assertEqual(months_inclusive("2026-11", "2027-02"), 4)  # Nov, Dec, Jan, Feb


class LoanHelper(unittest.TestCase):
    def test_payment_to_finish_by_worked(self):
        # $1,000.00 at 12% (1% a month), paid off over 2026-01 and 2026-02.
        # P = 50,751: month 1 100,000 + 1,000 − 50,751 = 50,249; month 2 interest 502.49¢ -> 502,
        #   50,751 owed, paid in full -> 0. Reaches $0.
        # P = 50,750: month 1 -> 50,250; interest 502.50¢ -> 503 (half up); 50,753 − 50,750 = 3¢ left.
        self.assertEqual(payment_to_finish_by(100000, "12", "2026-01", "2026-02"), 50751)
        self.assertEqual(payment_to_finish_by(0, "12", "2026-01", "2026-02"), 0)
        self.assertEqual(payment_to_finish_by(-5, "12", "2026-01", "2026-02"), 0)

    def test_helper_view_worked(self):
        self.assertEqual(
            helper_view("$1,000.00", "12", "2026-01", "2026-02", "10"),
            # Floor: $1,000 × 1% = $10.00; a $10 payment is at the floor, so it warns.
            ("Interest-only floor: $10.00/month", "Payment to finish by 2026-02: $507.51/month", True, 50751),
        )
        self.assertEqual(helper_view("0", "12", "2026-01", "2026-02", ""), ("", "", False, None))
        self.assertEqual(
            helper_view("1000", "12", "2026-03", "2026-02", "11"),
            ("Interest-only floor: $10.00/month", "Pay off by (2026-02) is before Balance as of (2026-03).", False, None),
        )
        self.assertEqual(helper_view("1000", "12", "", "2026-02", "x"), ("Interest-only floor: $10.00/month", "", False, None))


if __name__ == "__main__":
    unittest.main()
