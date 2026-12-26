"""Review fixes: Month/Settings helpers and the spreadsheet import."""

import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from budgetbuddy.db import create_new_db
from budgetbuddy.errors import ValidationError
from budgetbuddy.model import Store
from budgetbuddy.sheet_import import (
    _day,
    amount_problem,
    apply_plan,
    parse_sheet,
    plan_from_file,
    read_ods,
    year_from_name,
)
from budgetbuddy.ui.logic import (
    audit_setting_texts,
    parse_year,
    sections_with,
    skipped_text,
    step_buttons_enabled,
)
from tests.test_sheet_import import HEAD, _cell, _month, _ods

_XML_HEAD = (
    '<?xml version="1.0"?><office:document-content '
    'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
    "<office:body><office:spreadsheet>"
)
_XML_TAIL = "</office:spreadsheet></office:body></office:document-content>"


def _row(cells, repeat=1):
    attr = f' table:number-rows-repeated="{repeat}"' if repeat > 1 else ""
    return f"<table:table-row{attr}>" + "".join(_cell(v) for v in cells) + "</table:table-row>"


def _raw_ods(path, sheet, rows_xml):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("content.xml", f'{_XML_HEAD}<table:table table:name="{sheet}">{rows_xml}</table:table>{_XML_TAIL}')


class _Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        old = {k: os.environ.get(k) for k in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME")}

        def put_back():
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

        self.addCleanup(put_back)
        for var, sub in (("XDG_DATA_HOME", "d"), ("XDG_CONFIG_HOME", "c"), ("XDG_STATE_HOME", "s")):
            os.environ[var] = str(Path(self.tmp.name) / sub)


class PureHelperTests(unittest.TestCase):
    def test_step_buttons_at_year_bounds(self):
        self.assertEqual(step_buttons_enabled("1900-01"), (False, True))
        self.assertEqual(step_buttons_enabled("2999-12"), (True, False))
        self.assertEqual(step_buttons_enabled("2026-05"), (True, True))
        self.assertEqual(step_buttons_enabled(None), (False, False))

    def test_sections_with_copies_and_defaults_open(self):
        saved = {"checking": False, "bogus": False}
        out = sections_with(saved, {"loans": False, "nope": True})
        self.assertEqual(saved, {"checking": False, "bogus": False})  # input untouched
        self.assertFalse(out["checking"])
        self.assertFalse(out["loans"])
        self.assertTrue(out["income"])
        self.assertNotIn("bogus", out)
        self.assertNotIn("nope", out)
        self.assertTrue(all(sections_with(None, {}).values()))

    def test_skipped_text(self):
        self.assertEqual(skipped_text(()), "")
        text = skipped_text(tuple(f"row {i}" for i in range(10)), limit=3)
        self.assertIn("Not added (10 rows)", text)
        self.assertIn("• row 2", text)
        self.assertNotIn("row 3\n", text)
        self.assertIn("7 more", text)

    def test_audit_setting_texts(self):
        texts = audit_setting_texts(
            {"match_window_days": 5, "tolerance_pct": "10", "tolerance_abs": 250, "stale_months": 3}
        )
        self.assertEqual(texts, {"match_window_days": "5", "tolerance_pct": "10",
                                 "tolerance_abs": "2.50", "stale_months": "3"})

    def test_parse_year(self):
        self.assertEqual(parse_year(" 2026 "), 2026)
        for bad in ("", "26", "1899", "3000", "20x6", "-2026"):
            self.assertIsNone(parse_year(bad), bad)

    def test_year_from_name(self):
        self.assertEqual(year_from_name("2026_budget.ods"), 2026)
        self.assertEqual(year_from_name("/x/budget-1999.ods"), 1999)
        self.assertIsNone(year_from_name("budget.ods"))
        self.assertIsNone(year_from_name("budget_123456.ods"))

    def test_amount_problem(self):
        self.assertIsNone(amount_problem(0))
        self.assertIsNone(amount_problem(99_999_999_999))
        self.assertIn("negative", amount_problem(-2000))
        self.assertIn("over", amount_problem(100_000_000_000))

    def test_day_reads_iso_dates(self):
        self.assertEqual(_day("2026-01-15"), 15)
        self.assertEqual(_day("2026-01-07T00:00:00"), 7)
        self.assertEqual(_day("9"), 9)
        self.assertIsNone(_day("Monday"))


class SheetImportReviewTests(_Env):
    def setUp(self):
        super().setUp()
        self.store = Store(create_new_db())
        self.addCleanup(self.store.conn.close)

    def by_name(self):
        return {e.name: e for e in self.store.entities()}

    def test_repeated_identical_rows_are_all_read(self):
        path = Path(self.tmp.name) / "2026_b.ods"
        rows = _row(HEAD) + _row(["Coffee", 5, "Bank", "Paid", "Food", 3, ""], repeat=2)
        _raw_ods(path, "January", rows)
        self.assertEqual(len(read_ods(path)["January"]), 3)
        apply_plan(self.store, plan_from_file(path, self.store))
        names = sorted(e.name for e in self.store.entities() if e.kind == "expense")
        self.assertEqual(names, ["Coffee", "Coffee 2"])

    def test_negative_and_huge_amounts_are_skipped_with_reason(self):
        rows, skipped = parse_sheet([HEAD, ["Refund", "-20", "Bank"], ["Huge", "1000000000", "Bank"],
                                     ["Ok", "3", "Bank"]])
        self.assertEqual([r.name for r in rows], ["Ok"])
        self.assertEqual(len(skipped), 2)
        self.assertTrue(skipped[0].startswith("Refund: "))
        path = Path(self.tmp.name) / "2026_b.ods"
        _ods(path, {"January": _month(80, extra=[["Refund", -20, "Bank", "", "", 1, ""]])})
        plan = plan_from_file(path, self.store)
        self.assertEqual(plan.skipped, ("January: Refund: -$20.00 is negative (amounts are $0 or more)",))
        apply_plan(self.store, plan)
        self.assertNotIn("Refund", self.by_name())

    def test_card_named_only_in_pay_from_is_not_also_checking(self):
        path = Path(self.tmp.name) / "2026_b.ods"
        _ods(path, {"January": _month(80, extra=[["Netflix", 15, "Visa CC", "", "Media", 9, ""]])})
        apply_plan(self.store, plan_from_file(path, self.store))
        e = self.by_name()
        self.assertEqual([x.kind for x in self.store.entities() if x.name == "Visa CC"], ["card"])
        self.assertEqual(e["Netflix"].pay_from, e["Visa CC"].id)

    def test_loan_with_a_zero_month_stays_one_loan(self):
        path = Path(self.tmp.name) / "2026_b.ods"
        loan = ["Car", 0, "Bank", "Paid", "Debt", 4, "6%"]
        _ods(path, {
            "January": _month(80, extra=[["Car", 300, "Bank", "Paid", "Debt", 4, "6%"]]),
            "February": _month(80, extra=[loan]),
            "March": _month(80, extra=[["Car", 300, "Bank", "Due", "Debt", 4, "6%"]]),
            "April": _month(80, extra=[loan]),  # paid off: ends in March
        })
        apply_plan(self.store, plan_from_file(path, self.store))
        cars = [x for x in self.store.entities() if x.name.startswith("Car")]
        self.assertEqual(len(cars), 1)
        car = cars[0]
        self.assertEqual((car.kind, car.start_month, car.end_month), ("loan", "2026-01", "2026-03"))
        self.assertEqual([self.store.amount_in_effect(car.id, m) for m in ("2026-01", "2026-02", "2026-03")],
                         [30000, 0, 30000])

    def test_no_year_in_name_is_refused_without_reading_the_clock(self):
        path = Path(self.tmp.name) / "budget.ods"
        _ods(path, {"March": _month(80)})
        with self.assertRaises(ValidationError):
            plan_from_file(path, self.store)
        self.assertEqual(plan_from_file(path, self.store, 2031).first, "2031-03")

    def test_date_typed_due_date_gives_its_day(self):
        path = Path(self.tmp.name) / "2026_b.ods"
        date_cell = ('<table:table-cell office:value-type="date" office:date-value="2026-01-17">'
                     "<text:p>Jan 17</text:p></table:table-cell>")
        row = ("<table:table-row>" + "".join(_cell(v) for v in ["Water", 40, "Bank", "Due", "Utilities"])
               + date_cell + "</table:table-row>")
        _raw_ods(path, "January", _row(HEAD) + row)
        apply_plan(self.store, plan_from_file(path, self.store))
        self.assertEqual(self.by_name()["Water"].due_day, 17)

    def test_failed_apply_keeps_nothing(self):
        path = Path(self.tmp.name) / "2026_b.ods"
        _ods(path, {"January": _month(80)})
        plan = plan_from_file(path, self.store)
        real = self.store.add_entity
        calls = []

        def flaky(fields):
            calls.append(fields["name"])
            if len(calls) == 3:
                raise ValidationError("boom")
            return real(fields)

        with mock.patch.object(self.store, "add_entity", side_effect=flaky), self.assertRaises(ValidationError):
            apply_plan(self.store, plan)
        self.assertEqual(self.store.entities(), [])
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM amount_history").fetchone()[0], 0)




if __name__ == "__main__":
    unittest.main()
