"""Hand-checked tests of the pure planners (slice: plans).

No database: each test builds a BudgetData (or the parsed sheet) directly and
checks exact values worked out by hand in the comments.
"""

import io
import unittest
import zipfile
from dataclasses import replace
from datetime import date
from types import MappingProxyType

from budgetbuddy.errors import ValidationError
from budgetbuddy.importdata import (
    check_amounts,
    check_entries,
    check_ignored,
    check_months,
    check_types,
)
from budgetbuddy.model import Entity, EntityType
from budgetbuddy.paychecks import (
    CarriedNote,
    Plan,
    base_name_of,
    days_by_month,
    describe_plan,
    plan_defaults,
    plan_rows,
)
from budgetbuddy.prefs import default_prefs, prefs_from_json, prefs_payload
from budgetbuddy.sheet_import import MonthMark, build_plan, parse_ods, parse_sheet
from budgetbuddy.snapshot import BudgetData, MonthEntry

PAY = {"kind": "income", "frequency": "monthly"}


def _pay(eid, name, start, day, end=None, **kw):
    return Entity(id=eid, type_id=5, name=name, start_month=start, end_month=end, deposit_day=day,
                  deposit_to=1, extra=dict(PAY), **kw)


CHECKING = Entity(id=1, type_id=1, name="Checking", start_month="2026-01", balance=0, balance_as_of="2026-01",
                  extra={"kind": "checking", "frequency": None})


class PaycheckDaysTests(unittest.TestCase):
    def test_every_14_days_from_jan_2_2027(self):
        days = days_by_month(date(2027, 1, 2), "2027-12", every=14)
        # Jan 2, 16, 30; 30 + 14 = 44 - 31 = Feb 13, 27; 27 + 14 = 41 - 28 = Mar 13, 27;
        # 41 - 31 = Apr 10, 24; 38 - 30 = May 8, 22; 36 - 31 = Jun 5, 19; 33 - 30 = Jul 3, 17, 31;
        # 45 - 31 = Aug 14, 28; 42 - 31 = Sep 11, 25; 39 - 30 = Oct 9, 23; 37 - 31 = Nov 6, 20;
        # 34 - 30 = Dec 4, 18.
        self.assertEqual(dict(days), {
            "2027-01": (2, 16, 30), "2027-02": (13, 27), "2027-03": (13, 27), "2027-04": (10, 24),
            "2027-05": (8, 22), "2027-06": (5, 19), "2027-07": (3, 17, 31), "2027-08": (14, 28),
            "2027-09": (11, 25), "2027-10": (9, 23), "2027-11": (6, 20), "2027-12": (4, 18),
        })
        # 26 paychecks a year: only January and July get three.
        self.assertEqual(sum(len(d) for d in days.values()), 26)
        self.assertEqual([m for m, d in days.items() if len(d) == 3], ["2027-01", "2027-07"])

    def test_february_in_a_leap_year(self):
        # 2028 is a leap year: Feb 1, 15, 29; 29 + 14 = 43 - 29 = Mar 14, 28.
        self.assertEqual(dict(days_by_month(date(2028, 2, 1), "2028-03", every=14)),
                         {"2028-02": (1, 15, 29), "2028-03": (14, 28)})
        # 2027 isn't: Feb 1, 15; 15 + 14 = 29 - 28 = Mar 1, 15, 29.
        self.assertEqual(dict(days_by_month(date(2027, 2, 1), "2027-03", every=14)),
                         {"2027-02": (1, 15), "2027-03": (1, 15, 29)})

    def test_15_day_default(self):
        # Jan 10, 25; 25 + 15 = 40 - 31 = Feb 9, 24; 24 + 15 = 39 - 28 = Mar 11, 26; 41 - 31 = Apr 10, 25.
        self.assertEqual(dict(days_by_month(date(2027, 1, 10), "2027-04")),
                         {"2027-01": (10, 25), "2027-02": (9, 24), "2027-03": (11, 26), "2027-04": (10, 25)})

    def test_a_month_with_no_paycheck_is_listed_empty(self):
        # Every 40 days from Jan 31: Mar 12 (31 + 40 = 71 - 31 - 28); February gets none.
        self.assertEqual(dict(days_by_month(date(2027, 1, 31), "2027-03", every=40)),
                         {"2027-01": (31,), "2027-02": (), "2027-03": (12,)})

    def test_bad_days(self):
        with self.assertRaises(ValidationError):
            days_by_month(date(2027, 1, 1), "2027-02", every=0)
        with self.assertRaises(ValidationError):
            days_by_month(date(2027, 1, 1), "2026-12")


class PaycheckPlanTests(unittest.TestCase):
    def setUp(self):
        self.data = BudgetData(
            entities=(
                CHECKING,
                _pay(2, "Paycheck", "2026-06", 1, category="Salary", gnucash_account="g-pay", notes="work"),
                _pay(3, "Paycheck 2", "2026-06", 15),  # old slot 2, still running: ended, then rebuilt
                _pay(4, "Paycheck 3", "2027-03", 30, notes="third"),  # starts after the first month: deleted
                _pay(5, "Paycheck 4", "2026-06", 28),  # extra slot still running: ended, nothing new
                _pay(6, "Paycheck 5", "2026-06", 29, end="2026-10"),  # already over: untouched
            ),
            amounts=MappingProxyType({2: (("2026-06", 100000),), 3: (("2026-06", 100000),)}),
            month_entries=MappingProxyType({
                (2, "2026-12"): MonthEntry(1, "before the first month"),  # kept where it is
                (2, "2027-02"): MonthEntry(None, "late"),
                (3, "2027-01"): MonthEntry(1, None),
                (4, "2027-03"): MonthEntry(None, "x"),  # slot 3 has no March row: dropped
            }),
        )
        # First paycheck Jan 2, every 14 days, to March:
        # Jan (2, 16, 30), Feb (13, 27), Mar (13, 27) -> 3 slots.
        self.plan = Plan(base="Paycheck", first=date(2027, 1, 2), amount=120000, every=14, final="2027-03",
                         type_id=5, deposit_to=1, category="Salary")

    def test_rows_to_end_delete_and_create(self):
        rows = plan_rows(self.data, self.plan)
        self.assertEqual((rows.start, rows.need, rows.amount), ("2027-01", 3, 120000))
        self.assertEqual([s.name for s in rows.slots], ["Paycheck", "Paycheck 2", "Paycheck 3", "Paycheck 4"])
        self.assertEqual([(s.delete, s.end) for s in rows.slots], [((), (2,)), ((), (3,)), ((4,), ()), ((), (5,))])

        def spans(slot):
            return [(r.fields["start_month"], r.fields["deposit_day"], r.end_month) for r in slot.create]

        # Slot 1: Jan 2, then Feb 13 and Mar 13 (same day: one row that carries on).
        self.assertEqual(spans(rows.slots[0]), [("2027-01", 2, "2027-01"), ("2027-02", 13, None)])
        # Slot 2: Jan 16, then Feb 27 and Mar 27.
        self.assertEqual(spans(rows.slots[1]), [("2027-01", 16, "2027-01"), ("2027-02", 27, None)])
        # Slot 3: only January has a third paycheck (30th).
        self.assertEqual(spans(rows.slots[2]), [("2027-01", 30, "2027-01")])
        self.assertEqual(spans(rows.slots[3]), [])
        self.assertEqual(rows.created, 5)
        # 3 x $1,200 in January, 2 x $1,200 after.
        self.assertEqual(dict(rows.totals), {"2027-01": 360000, "2027-02": 240000, "2027-03": 240000})

    def test_new_rows_copy_the_old_row_of_their_slot(self):
        rows = plan_rows(self.data, self.plan)
        self.assertEqual(dict(rows.slots[0].create[0].fields), {
            "type_id": 5, "name": "Paycheck", "amount": 120000, "deposit_to": 1, "category": "Salary",
            "gnucash_account": "g-pay", "notes": "work", "start_month": "2027-01", "deposit_day": 2,
        })
        # Slot 3's old row starts after the first month; its notes are still the ones copied.
        self.assertEqual(rows.slots[2].create[0].fields["notes"], "third")

    def test_notes_carry_to_the_new_row_covering_their_month(self):
        rows = plan_rows(self.data, self.plan)
        self.assertEqual(rows.slots[0].notes, (CarriedNote(1, "2027-02", None, "late"),))  # Feb on: row 1
        self.assertEqual(rows.slots[1].notes, (CarriedNote(0, "2027-01", 1, None),))
        self.assertEqual(rows.slots[2].notes, ())  # March: no third paycheck

    def test_slot_reuse_of_paycheck_2_keeps_the_month_before(self):
        # Rebuilding from March: Paycheck 2 (id 3, from 2026-06) is ended, not deleted.
        rows = plan_rows(self.data, replace(self.plan, first=date(2027, 3, 13)))
        # Mar 13, 27 -> 2 slots; Paycheck 3 (starts 2027-03) and Paycheck 4 (running) are touched too.
        self.assertEqual([(s.name, s.delete, s.end, len(s.create)) for s in rows.slots],
                         [("Paycheck", (), (2,), 1), ("Paycheck 2", (), (3,), 1),
                          ("Paycheck 3", (4,), (), 0), ("Paycheck 4", (), (5,), 0)])
        self.assertEqual(rows.slots[1].create[0].fields["deposit_day"], 27)

    def test_refused_above_nine_slots(self):
        # Every 3 days from Jan 7: 7, 10, …, 31 = (31 - 7) / 3 + 1 = 9 paychecks: allowed.
        ok = replace(self.plan, first=date(2027, 1, 7), every=3, final="2027-01")
        self.assertEqual(plan_rows(self.data, ok).need, 9)
        # From Jan 4: (31 - 4) / 3 + 1 = 10: refused.
        with self.assertRaises(ValidationError) as ctx:
            plan_rows(self.data, replace(ok, first=date(2027, 1, 4)))
        self.assertIn("would get 10 (at most 9)", str(ctx.exception))

    def test_bad_input_is_refused(self):
        for kw, text in (({"base": " "}, "Name cannot be blank"), ({"amount": 0}, "greater than $0"),
                         ({"amount": None}, "greater than $0"), ({"deposit_to": None}, "Deposit to"),
                         ({"final": "2027-13"}, "YYYY-MM"), ({"final": "2026-12"}, "before the first")):
            with self.assertRaises(ValidationError) as ctx:
                plan_rows(self.data, replace(self.plan, **kw))
            self.assertIn(text, str(ctx.exception))

    def test_defaults_and_base_name(self):
        slot2 = self.data.entities[2]
        self.assertEqual(base_name_of(self.data, slot2), "Paycheck")
        self.assertEqual(base_name_of(self.data, replace(slot2, name="Bonus 2")), "Bonus 2")  # no "Bonus" row
        d = plan_defaults(self.data, slot2, "2027-01")
        # Paycheck (id 2) is the slot-1 row in 2027-01: its day 1 and $1,000; 2027-01 + 11 = 2027-12.
        self.assertEqual(d, Plan(base="Paycheck", first=date(2027, 1, 1), amount=100000, every=15,
                                 final="2027-12", type_id=5, deposit_to=1, category="Salary"))
        # A built row starting later than 11 months on stretches the final month.
        later = replace(self.data, entities=self.data.entities + (_pay(7, "Paycheck 2", "2028-02", 3),))
        self.assertEqual(plan_defaults(later, slot2, "2027-01").final, "2028-02")

    def test_describe(self):
        text = describe_plan(self.data, self.plan)
        self.assertEqual(text.splitlines(), [
            "2027-01 to 2027-03: 7 paychecks of $1,200.00 in rows Paycheck, Paycheck 2, Paycheck 3.",
            "Three paychecks in 2027-01 (2, 16, 30).",
            ("Rows are rebuilt from 2027-01 on (earlier months are kept). After 2027-03 they carry on with "
             "2027-03's days."),
            "Paycheck 4 and up end after 2026-12.",
        ])


TYPES = (
    EntityType(1, "Checking Account", "checking", None),
    EntityType(2, "Credit Card", "card", None),
    EntityType(3, "Loan", "loan", None),
    EntityType(4, "Yearly Expense", "expense", "yearly"),  # skipped: imports use the monthly type
    EntityType(5, "Monthly Expense", "expense", "monthly"),
    EntityType(6, "Monthly Income", "income", "monthly"),
)
HEAD = ("Name", "Amount", "Pay From", "Status", "Category", "Due Date", "Note")
AUTOPAY = ("", "List of CC Auto Payments")


def _ods_bytes(xml_rows: str) -> bytes:
    content = (
        '<?xml version="1.0"?><office:document-content '
        'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
        '<office:body><office:spreadsheet><table:table table:name="January">'
        f"{xml_rows}</table:table></office:spreadsheet></office:body></office:document-content>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("content.xml", content)
    return buf.getvalue()


class OdsParseTests(unittest.TestCase):
    def test_repeats_numbers_and_date_cells(self):
        text = "<table:table-cell><text:p>{}</text:p></table:table-cell>".format
        money = '<table:table-cell office:value-type="currency" office:value="5.5"><text:p>$5.50</text:p></table:table-cell>'
        due = ('<table:table-cell office:value-type="date" office:date-value="2026-01-17">'
               "<text:p>Jan 17</text:p></table:table-cell>")
        rows = (
            f"<table:table-row>{text('Name')}{text('Amount')}</table:table-row>"
            # Stored once, repeated twice; two blank cells written as one repeated cell, then dropped as trailing.
            f'<table:table-row table:number-rows-repeated="2">{text("Coffee")}{money}{due}'
            '<table:table-cell table:number-columns-repeated="2"/></table:table-row>'
            '<table:table-row table:number-rows-repeated="1000"><table:table-cell/></table:table-row>'
        )
        sheets = parse_ods(_ods_bytes(rows))
        self.assertEqual(dict(sheets), {"January": (("Name", "Amount"),
                                                    ("Coffee", "5.5", "2026-01-17"),
                                                    ("Coffee", "5.5", "2026-01-17"))})

    def test_not_an_ods(self):
        with self.assertRaises(ValidationError):
            parse_ods(b"not a zip")

    def test_parse_sheet_days_and_skips(self):
        rows, skipped = parse_sheet([HEAD, ("Water", "40", "Bank", "Due", "Utilities", "2026-01-17"),
                                     ("Refund", "-20", "Bank"), ("Pay day", "7.5", "Bank", "", "", "31")])
        self.assertEqual([(r.name, r.amount, r.day) for r in rows], [("Water", 4000, 17), ("Pay day", 750, 31)])
        self.assertEqual(skipped, ("Refund: -$20.00 is negative (amounts are $0 or more)",))


class SheetPlanTests(unittest.TestCase):
    def setUp(self):
        self.sheets = {
            "January": (HEAD,
                        ("Coffee", "5", "Bank", "Paid", "Food", "3", ""),
                        ("Coffee", "5", "Bank", "Paid", "Food", "3", ""),  # repeated row: "Coffee 2"
                        ("Car", "300", "Bank", "Paid", "Debt", "4", "6%"),
                        ("Visa CC", "50", "Bank", "Paid", "Debt", "6", "29.99%"),
                        AUTOPAY,
                        ("Netflix", "15", "Discover", "", "Media", "9", "Auto pay")),
            "February": (HEAD, ("Car", "0", "Bank", "Paid", "Debt", "4", "6%")),  # $0 month in between
            "March": (HEAD, ("Car", "300", "Bank", "Due", "Debt", "4", "6% Conf: 77")),
            "April": (HEAD, ("Car", "0", "Bank", "", "Debt", "4", "6%")),  # paid off: left out
            "Notes": (("anything",),),
        }
        self.data = BudgetData(entities=(), types=TYPES)

    def test_items_in_creation_order(self):
        plan = build_plan(self.sheets, 2026, self.data)
        self.assertEqual((plan.first, plan.last, plan.skipped), ("2026-01", "2026-04", ()))
        # Accounts first (checking, then cards: paid ones, then the autopay-only Discover), then the rest.
        self.assertEqual([(i.kind, i.name) for i in plan.items], [
            ("checking", "Bank"), ("card", "Visa CC"), ("card", "Discover"), ("expense", "Coffee"),
            ("expense", "Coffee 2"), ("loan", "Car"), ("expense", "Netflix"),
        ])
        self.assertTrue(all(i.reuse_id is None for i in plan.items))

    def test_fields_links_and_marks(self):
        bank, visa, discover, coffee, coffee2, _car, netflix = build_plan(self.sheets, 2026, self.data).items
        self.assertEqual(dict(bank.fields), {"type_id": 1, "name": "Bank", "start_month": "2026-01",
                                             "end_month": None, "balance": "0", "balance_as_of": "2026-01"})
        self.assertEqual(dict(visa.fields), {
            "type_id": 2, "name": "Visa CC", "start_month": "2026-01", "end_month": None, "notes": "29.99%",
            "balance": "0", "balance_as_of": "2026-01", "apr": "29.99", "due_day": 6, "amount": 5000})
        self.assertEqual(dict(visa.refs), {"pay_from": 0})  # Bank is item 0
        # Only billed to: no row, so APR 0, due day 1, blank (Auto) payment, paid from the first checking.
        self.assertEqual((discover.fields["apr"], discover.fields["due_day"], discover.fields["amount"]),
                         ("0", 1, None))
        self.assertEqual(dict(discover.refs), {"pay_from": 0})
        # Coffee is only in January, which isn't the last month: it ends there.
        self.assertEqual((coffee.fields["end_month"], coffee2.name, coffee2.fields["amount"]),
                         ("2026-01", "Coffee 2", 500))
        self.assertEqual(coffee.marks, (MonthMark("2026-01", 1, None),))
        # Netflix is paid from the Discover card (item 2).
        self.assertEqual((dict(netflix.refs), netflix.fields["category"], netflix.marks), ({"pay_from": 2}, "Media", ()))

    def test_loan_keeps_its_zero_month_and_drops_the_paid_off_one(self):
        car = build_plan(self.sheets, 2026, self.data).items[5]
        # Paid Jan and Mar: one loan Jan–Mar, $300 then $0 in Feb then $300; April's $0 is after payoff.
        self.assertEqual((car.fields["start_month"], car.fields["end_month"], car.fields["amount"]),
                         ("2026-01", "2026-03", 30000))
        self.assertEqual(car.amounts, (("2026-02", 0), ("2026-03", 30000)))
        # APR from the latest note with one (March's "6% …"); that note has "Conf", so it isn't the entity's note.
        self.assertEqual(car.fields["apr"], "6")
        self.assertNotIn("notes", car.fields)
        # Paid, Paid, Due; March's confirmation note goes on that month.
        self.assertEqual(car.marks, (MonthMark("2026-01", 1, None), MonthMark("2026-02", 1, None),
                                     MonthMark("2026-03", 0, "6% Conf: 77")))

    def test_existing_names_are_reused(self):
        data = replace(self.data, entities=(
            Entity(id=40, type_id=5, name="coffee", start_month="2025-01", due_day=1, pay_from=41,
                   extra={"kind": "expense", "frequency": "monthly"}),
            Entity(id=41, type_id=1, name="BANK", start_month="2025-01", balance=0, balance_as_of="2025-01",
                   extra={"kind": "checking", "frequency": None}),
            Entity(id=42, type_id=3, name="Coffee 2", start_month="2025-01",  # a loan: kind differs, not reused
                   extra={"kind": "loan", "frequency": None}),
        ))
        items = build_plan(self.sheets, 2026, data).items
        self.assertEqual([i.reuse_id for i in items], [41, None, None, 40, None, None, None])
        self.assertEqual((dict(items[0].fields), dict(items[3].fields)), ({}, {}))
        self.assertEqual(items[3].marks, (MonthMark("2026-01", 1, None),))  # marks still go on the reused row
        self.assertEqual(dict(items[1].refs), {"pay_from": 0})  # links point at the reused Bank's item

    def test_card_names(self):
        sheets = {"January": (HEAD,
                              ("BlueBird CC", "40", "Bank", "Paid", "Debt", "8", ""),
                              ("Gas", "20", "BlueBird CC", "", "Auto", "5", ""),  # paid from the card
                              ("Amex CC", "25", "Bank", "Paid", "Debt", "2", ""),  # " CC": a card
                              ("Boat", "90", "Bank", "Paid", "Debt", "3", ""),  # debt, no card name: a loan
                              AUTOPAY,
                              ("Hulu", "10", "Blue Bird", "", "Media", "2", ""))}  # same card as BlueBird CC
        items = build_plan(sheets, 2026, self.data).items
        self.assertEqual([(i.kind, i.name) for i in items], [
            ("checking", "Bank"), ("card", "BlueBird CC"), ("card", "Amex CC"), ("expense", "Gas"),
            ("loan", "Boat"), ("expense", "Hulu")])
        self.assertEqual([dict(i.refs) for i in items[3:]], [{"pay_from": 1}, {"pay_from": 0}, {"pay_from": 1}])

    def test_no_checking_named_gives_one(self):
        items = build_plan({"May": (HEAD, ("Rent", "900", "", "", "", "1", ""))}, 2027, self.data).items
        self.assertEqual([(i.kind, i.name) for i in items], [("checking", "Checking"), ("expense", "Rent")])
        self.assertEqual(items[1].fields["start_month"], "2027-05")

    def test_refusals(self):
        with self.assertRaises(ValidationError):
            build_plan({"Notes": (HEAD,), "January": (HEAD,)}, 2026, self.data)  # no rows in a month sheet
        no_loan_type = replace(self.data, types=tuple(t for t in TYPES if t.kind != "loan"))
        with self.assertRaises(ValidationError):
            build_plan(self.sheets, 2026, no_loan_type)


ALL_TYPES = TYPES + (EntityType(7, "Yearly Income", "income", "yearly"),)


class ImportCheckTests(unittest.TestCase):
    def refused(self, fn, *args):
        with self.assertRaises(ValidationError) as ctx:
            fn(*args)
        return str(ctx.exception)

    def test_types(self):
        self.assertEqual(dict(check_types(ALL_TYPES)), {t.id: t for t in ALL_TYPES})
        self.assertEqual(self.refused(check_types, ()), "Export has no types.")
        dup = ALL_TYPES + (EntityType(8, "LOAN", "loan", None),)
        self.assertEqual(self.refused(check_types, dup), "A type with that name already exists.")
        self.assertEqual(self.refused(check_types, TYPES), "Can't remove the last type of this kind.")  # no yearly income
        bad = ALL_TYPES + (EntityType(8, "Odd", "loan", "monthly"),)
        self.assertEqual(self.refused(check_types, bad), "This kind cannot have a frequency.")

    def test_amounts(self):
        check_amounts("Rent", "expense", "2026-03", (("2026-03", 0), ("2026-05", 99_999_999_999)))
        check_amounts("Visa", "card", "2026-03", (("2026-01", None),))  # a card may be on Auto
        self.assertEqual(self.refused(check_amounts, "Rent", "expense", "2026-03", (("2026-04", 100),)),
                         "Every amount needs a history row at start month.")
        self.assertEqual(self.refused(check_amounts, "Rent", "expense", "2026-03", (("2026-03", None),)),
                         "Only cards may have a blank payment.")
        for bad in (1.5, -1, 100_000_000_000, True, "5"):
            self.assertEqual(self.refused(check_amounts, "Rent", "expense", "2026-03", (("2026-03", bad),)),
                             "Rent: an amount is not valid.")
        check_amounts("Bank", "checking", "2026-03", ())
        self.assertEqual(self.refused(check_amounts, "Bank", "checking", "2026-03", (("2026-03", 1),)),
                         "Checking entities have no amount history.")

    def test_entries(self):
        check_entries(True, (0, 1, 1))
        check_entries(False, (None, None))
        self.assertEqual(self.refused(check_entries, False, (None, 1)), "Non-bills cannot have Paid/Due.")
        self.assertEqual(self.refused(check_entries, True, (2,)), "Bills must be Due or Paid.")

    def test_months(self):
        check_months((("amount_history", "effective_month", "2026-01"), ("month_entries", "month", "2999-12")))
        self.assertEqual(self.refused(check_months, (("month_entries", "month", "2026-1"),)),
                         "month_entries.month: Month must be YYYY-MM.")
        self.assertEqual(self.refused(check_months, (("amount_history", "effective_month", "1899-12"),)),
                         "amount_history.effective_month: Year must be 1900–2999.")

    def test_ignored(self):
        def row(ftype, entity_id=None, description=None, book_account=None, month=None):
            return {"finding_type": ftype, "entity_id": entity_id, "description": description,
                    "book_account": book_account, "month": month}

        ok = (row("untracked", description="acme cable"), row("untracked", book_account="g1"),
              row("missing", entity_id=3, month="2026-02"))
        check_ignored(ok)
        self.assertEqual(self.refused(check_ignored, ok + (ok[2],)), "Duplicate ignored missing row.")
        self.assertEqual(self.refused(check_ignored, (row("missing", entity_id=3),)),
                         "Ignored missing row sets the wrong columns.")
        self.assertEqual(self.refused(check_ignored, (row("untracked", description="Acme Cable"),)),
                         "Ignored description must be non-empty, trimmed and casefolded.")
        self.assertEqual(self.refused(check_ignored, (row("nope", entity_id=1),)),
                         "Ignored row has an unknown finding type (nope).")


class PrefsTests(unittest.TestCase):
    def test_from_json_cleans_each_value(self):
        self.assertEqual(prefs_from_json([1, 2]), default_prefs())
        prefs = prefs_from_json({
            "text_size": 40.4,  # clamped to 32
            "theme": "Dark",  # legacy name, any case
            "horizon": 12.0,  # not a real int: default
            "sections_open": {"loans": False, "nope": False, "income": "no"},
            "last_viewed_month": "2027-13",
        })
        self.assertEqual((prefs["text_size"], prefs["theme"], prefs["horizon"], prefs["last_viewed_month"]),
                         (32, "dark", 12, None))
        self.assertEqual(prefs["sections_open"], {**default_prefs()["sections_open"], "loans": False})
        # 8.5 rounds half up to 9; "7" is below the minimum 8; a bool or an overflowing string gets the default 11.
        self.assertEqual([prefs_from_json({"text_size": v})["text_size"] for v in (8.5, "7", True, "1e400")],
                         [9, 8, 11, 11])
        self.assertEqual(prefs_from_json({"horizon": 24, "last_viewed_month": "2026-02"})["horizon"], 24)

    def test_payload_falls_back_to_defaults(self):
        given = {"theme": "nope", "horizon": 5, "text_size": "20", "sections_open": {}, "last_viewed_month": "2026-01",
                 "extra": 1}
        self.assertEqual(prefs_payload(given), {
            "text_size": 20, "theme": "light", "sections_open": default_prefs()["sections_open"],
            "last_viewed_month": "2026-01", "horizon": 12, "month_group": "account", "groups_open": {},
        })
        self.assertEqual(given["text_size"], "20")  # the input is not changed

    def test_month_group_and_groups_open(self):
        # Group by Account is the default; only "account" / "section" are kept.
        self.assertEqual(default_prefs()["month_group"], "account")
        self.assertEqual([prefs_from_json({"month_group": v})["month_group"] for v in ("section", "account", "x", 3)],
                         ["section", "account", "account", "account"])
        # Only string keys with true/false survive; anything else is dropped.
        got = prefs_from_json({"groups_open": {"account:1": False, "none": True, "account:2": "no"}})
        self.assertEqual(got["groups_open"], {"account:1": False, "none": True})
        self.assertEqual(prefs_from_json({"groups_open": [1]})["groups_open"], {})
        saved = prefs_payload({"month_group": "section", "groups_open": {"account:3": False}})
        self.assertEqual((saved["month_group"], saved["groups_open"]), ("section", {"account:3": False}))


if __name__ == "__main__":
    unittest.main()
