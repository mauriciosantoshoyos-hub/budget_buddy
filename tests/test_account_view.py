"""Hand-checked tests of Group by Account, the Type column and the button and chip colors (§5.1, §5.1a).

The data is the worked March 2026 example of ``test_pure_month``: Main checking holds
$1,000.00; Rent $800.00 (paid), Gym $0, the Car loan $250.00 and the Visa card (Auto,
$15.00 = its Netflix charge) are paid from Main; Pay $2,000.00 goes into Main.
"""

import unittest

from budgetbuddy.monthview import (
    NO_ACCOUNT_KEY,
    account_groups,
    account_of,
    all_rows,
    build_month,
    signed_amount,
    type_names,
    with_type,
)
from budgetbuddy.ui.logic import (
    COLUMN_INDEX,
    group_cells,
    row_sort_keys,
    row_texts,
    signed_money,
)
from budgetbuddy.ui.palette import (
    CHIP_KINDS,
    DARK,
    LIGHT,
    contrast,
    kind_chip,
    mix,
    stylesheet,
)
from tests.test_pure_month import budget, ent, march


def march_rows():
    return all_rows(build_month(march(), "2026-03"))


def names(rows):
    return [r.entity.name for r in rows]


class AccountGroups(unittest.TestCase):
    def test_one_group_per_account(self):
        groups = account_groups(march(), march_rows())
        # Checking accounts come first, then cards; each entity is in exactly one group.
        self.assertEqual([(g.key, g.title, g.account_kind) for g in groups],
                         [("account:1", "Main", "checking"), ("account:2", "Visa", "card")])
        main, visa = groups
        # Main's own row first, then rows in section order (sorting by Day is the table's job).
        self.assertEqual(names(main.rows), ["Main", "Rent", "Gym", "Visa", "Car", "Pay"])
        self.assertEqual(names(visa.rows), ["Netflix"])  # the card's own payment is in Main

    def test_money_in_out_and_balances(self):
        main, visa = account_groups(march(), march_rows())
        self.assertEqual(main.money_in, 200000)  # Pay
        self.assertEqual(main.money_out, 106500)  # Rent 80,000 + Visa 1,500 + Car 25,000 (Gym is $0)
        self.assertEqual(main.net, 93500)
        # Start = day-1 balance; end = 100,000 + 200,000 − 106,500, the same as End checking.
        self.assertEqual((main.start_balance, main.end_balance), (100000, 193500))
        self.assertEqual(build_month(march(), "2026-03").totals.end_checking, main.end_balance)
        self.assertEqual((visa.money_in, visa.money_out, visa.net), (0, 1500, -1500))
        self.assertEqual((visa.start_balance, visa.end_balance), (None, None))  # not a checking account

    def test_rows_without_an_account_go_last(self):
        data = budget([ent(1, 1, "Main", balance=0, balance_as_of="2026-01"),
                       ent(2, 4, "Cash lunch", due_day=2),  # no Pay from
                       ent(3, 4, "Old bill", due_day=4, pay_from=99)],  # account not in the data
                      {2: 1000, 3: 500})
        rows = all_rows(build_month(data, "2026-01"))
        groups = account_groups(data, rows)
        self.assertEqual([g.key for g in groups], ["account:1", NO_ACCOUNT_KEY])
        self.assertEqual(groups[1].title, "No account")
        self.assertEqual(names(groups[1].rows), ["Cash lunch", "Old bill"])
        self.assertEqual(groups[1].money_out, 1500)

    def test_account_of_and_signed_amount(self):
        by_name = {r.entity.name: r for r in march_rows()}
        self.assertEqual([account_of(by_name[n]) for n in ("Main", "Rent", "Pay", "Netflix")], [1, 1, 1, 2])
        self.assertEqual([signed_amount(by_name[n]) for n in ("Main", "Rent", "Pay", "Netflix", "Gym")],
                         [100000, -80000, 200000, -1500, 0])

    def test_type_filter(self):
        rows = march_rows()
        self.assertEqual(type_names(rows),
                         ("Checking Account", "Credit Card", "Loan", "Monthly Expense", "Monthly Income"))
        self.assertEqual(names(with_type(rows, "Monthly Expense")), ["Rent", "Gym", "Netflix"])
        self.assertEqual(with_type(rows, ""), rows)
        # Filtered groups only hold (and total) what is left.
        main, visa = account_groups(march(), with_type(rows, "Monthly Expense"))
        self.assertEqual((names(main.rows), main.money_out, main.start_balance), (["Rent", "Gym"], 80000, None))
        self.assertEqual(names(visa.rows), ["Netflix"])

    def test_input_not_changed(self):
        rows = march_rows()
        before = tuple(rows)
        account_groups(march(), rows)
        self.assertEqual(rows, before)


class AccountTexts(unittest.TestCase):
    def test_signed_amounts(self):
        by_name = {r.entity.name: r for r in march_rows()}
        amount = COLUMN_INDEX["amount"]
        cells = {n: row_texts(by_name[n], False, "", "account").cells for n in ("Main", "Rent", "Pay", "Gym")}
        self.assertEqual([cells[n][amount] for n in ("Main", "Rent", "Pay", "Gym")],
                         ["$1,000.00", "−$800.00", "+$2,000.00", "$0.00"])
        self.assertEqual(cells["Rent"][COLUMN_INDEX["type"]], "Monthly Expense")
        # Group by Section keeps amounts as entered.
        self.assertEqual(row_texts(by_name["Rent"], False, "", "section").cells[amount], "$800.00")
        self.assertEqual([signed_money(c) for c in (1, 0, -1)], ["+$0.01", "$0.00", "−$0.01"])

    def test_group_cells(self):
        main, visa = account_groups(march(), march_rows())
        self.assertEqual(group_cells(main), (
            "Main", "", "+$935.00", "", "", "", "in $2,000.00 · out $1,065.00 · $1,000.00 → $1,935.00", ""))
        self.assertEqual(group_cells(visa), ("Visa", "", "−$15.00", "", "", "", "out $15.00", ""))

    def test_sort_keys(self):
        main = account_groups(march(), march_rows())[0]

        def order(column, grouping="account"):
            col = COLUMN_INDEX[column]
            return names(sorted(main.rows, key=lambda r: row_sort_keys(r, "2026-03", grouping)[col]))

        # By Day the checking row leads (its balance is on day 1), then 1, 3, 10, 15, 20.
        self.assertEqual(order("day"), ["Main", "Rent", "Gym", "Car", "Pay", "Visa"])
        # By Amount: most money out first, money in last.
        self.assertEqual(order("amount"), ["Rent", "Car", "Visa", "Gym", "Main", "Pay"])
        self.assertEqual(order("amount", "section"), ["Gym", "Visa", "Car", "Rent", "Main", "Pay"])
        self.assertEqual(order("name"), ["Car", "Gym", "Main", "Pay", "Rent", "Visa"])
        # By Type, then Day within a type.
        self.assertEqual(order("type"), ["Main", "Visa", "Car", "Rent", "Gym", "Pay"])


class Colors(unittest.TestCase):
    def test_chips_meet_4_5_to_1(self):
        for p in (LIGHT, DARK):
            for kind in CHIP_KINDS:
                fg, bg = kind_chip(p, kind)
                self.assertGreaterEqual(contrast(fg, bg), 4.5, (p.dark, kind))
            self.assertEqual(kind_chip(p, "other"), (p.muted, p.surface_alt))

    def test_button_tones_differ(self):
        for p in (LIGHT, DARK):
            fills = {p.accent, p.edit_bg, p.tool_bg, p.danger_bg, p.surface}
            self.assertEqual(len(fills), 5, p.dark)  # primary, edit, tool, danger and plain look different
            sheet = stylesheet(p, 11)
            for selector in ('[tone="edit"]', '[tone="tool"]', '[danger="true"]', '[primary="true"]'):
                self.assertIn(selector, sheet)

    def test_mix(self):
        self.assertEqual(mix("#000000", "#ffffff", 0.5), "#808080")
        self.assertEqual(mix("#102030", "#102030", 0.3), "#102030")
        self.assertEqual(mix("#ff0000", "#0000ff", 0.0), "#ff0000")


if __name__ == "__main__":
    unittest.main()
