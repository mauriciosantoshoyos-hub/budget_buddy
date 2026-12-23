import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from budgetbuddy.db import create_new_db
from budgetbuddy.model import Store
from budgetbuddy.monthview import build_month
from budgetbuddy.sheet_import import apply_plan, norm, plan_from_file
from budgetbuddy.snapshot import load

HEAD = ["Name", "Amount", "Pay From", "Status", "Category", "Due Date", "Note"]


def _cell(v):
    if isinstance(v, (int, float)):
        return (f'<table:table-cell office:value-type="currency" office:value="{v}">'
                f"<text:p>${v}</text:p></table:table-cell>")
    return f"<table:table-cell><text:p>{escape(v)}</text:p></table:table-cell>" if v else "<table:table-cell/>"


def _ods(path, sheets):
    body = ""
    for name, rows in sheets.items():
        body += f'<table:table table:name="{name}">'
        for r in rows:
            body += "<table:table-row>" + "".join(_cell(v) for v in r) + "</table:table-row>"
        body += "</table:table>"
    xml = (
        '<?xml version="1.0"?><office:document-content '
        'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
        f"<office:body><office:spreadsheet>{body}</office:spreadsheet></office:body></office:document-content>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("content.xml", xml)


def _month(rent, paid="Paid", extra=(), income=(), autopay=()):
    rows = [["Total", 1], ["", "Expenses"], HEAD,
            ["Mortgage", 1000, "Bank", paid, "Housing", 1, "5.5% Conf: 123"],
            ["Power", rent, "Bank", "Due", "Utilities", 15, ""],
            ["Visa CC", 50, "Bank", "Paid", "Debt", 6, "29.99%"],
            *extra]
    if income:
        rows += [["", "Income"], ["", "Amount", "Date"], *income]
    rows += [["", "List of CC Auto Payments (Determine Min Monthly Payments)"], *autopay, ["CC Auto Pay Totals"]]
    return rows


class SheetImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for var, sub in (("XDG_DATA_HOME", "d"), ("XDG_CONFIG_HOME", "c"), ("XDG_STATE_HOME", "s")):
            os.environ[var] = str(Path(self.tmp.name) / sub)
        self.path = Path(self.tmp.name) / "2026_budget.ods"
        pay = [["Pay", 2000, 11], ["Pay", 2000, 25]]
        _ods(self.path, {
            "January": _month(80, autopay=[["Netflix", 15, "Visa", "", "Media", 9, "Auto pay"]]),
            "February": _month(95, extra=[["Gym", 30, "Bank", "Paid", "Health", 3, ""]], income=pay,
                               autopay=[["Netflix", 15, "Visa", "", "Media", 9, "Auto pay"]]),
            "March": _month(95, paid="Due", income=pay + [["Pay", 2000, 30]],
                            autopay=[["Netflix", 17, "Visa", "", "Media", 9, "Auto pay"]]),
            "Projections": [["Income", "x"]],
        })
        self.store = Store(create_new_db())
        self.addCleanup(self.store.conn.close)

    def by_name(self):
        return {e.name: e for e in self.store.entities()}

    def test_norm_matches_card_names(self):
        self.assertEqual(norm("BlueBird CC"), norm("Blue Bird"))
        self.assertEqual(norm("Amazon CC"), norm("Amazon CC"))

    def test_import_matches_spreadsheet(self):
        plan = plan_from_file(self.path, self.store)
        self.assertEqual((plan.first, plan.last), ("2026-01", "2026-03"))
        counts = apply_plan(self.store, plan)
        e = self.by_name()
        self.assertEqual({k: e[k].kind for k in ("Bank", "Visa CC", "Mortgage", "Power", "Netflix", "Pay", "Pay 2")},
                         {"Bank": "checking", "Visa CC": "card", "Mortgage": "loan", "Power": "expense",
                          "Netflix": "expense", "Pay": "income", "Pay 2": "income"})
        self.assertEqual(e["Netflix"].pay_from, e["Visa CC"].id)
        self.assertEqual(e["Mortgage"].apr, "5.5")
        self.assertEqual((e["Gym"].start_month, e["Gym"].end_month), ("2026-02", "2026-02"))
        self.assertEqual((e["Pay 3"].start_month, e["Pay 3"].end_month), ("2026-03", None))  # last month: continues
        self.assertEqual(e["Pay 2"].deposit_day, 25)
        self.assertEqual([self.store.amount_in_effect(e["Power"].id, m) for m in ("2026-01", "2026-02", "2026-03")],
                         [8000, 9500, 9500])
        self.assertEqual(self.store.amount_in_effect(e["Netflix"].id, "2026-03"), 1700)
        self.assertEqual(counts["created"], len(self.store.entities()))
        feb = build_month(load(self.store), "2026-02").totals
        # Mortgage keeps its $1,000 (balance not entered yet); Visa CC owes only its $15 Netflix.
        self.assertEqual(feb.expenses, 100000 + 9500 + 1500 + 3000)
        self.assertEqual(feb.paid, 100000 + 1500 + 3000)
        self.assertEqual(feb.income, 400000)
        mar = build_month(load(self.store), "2026-03")
        self.assertEqual(mar.totals.income, 600000)
        self.assertEqual(mar.totals.paid, 1700)  # Visa CC: its $17 Netflix charge
        note = self.store.conn.execute(
            "SELECT note FROM month_entries WHERE entity_id=? AND month='2026-01'", (e["Mortgage"].id,)
        ).fetchone()[0]
        self.assertEqual(note, "5.5% Conf: 123")
        self.assertEqual(e["Netflix"].notes, "Auto pay")

    def test_reset_to_empty_dump_clears_everything(self):
        from budgetbuddy.db import load_app_data_into
        from budgetbuddy.importdata import empty_dump

        apply_plan(self.store, plan_from_file(self.path, self.store))
        load_app_data_into(self.store.conn, empty_dump())
        self.store.conn.commit()
        self.assertEqual(self.store.entities(), [])
        for table in ("amount_history", "month_entries"):
            self.assertEqual(self.store.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)
        self.assertTrue(self.store.types())  # default types come back

    def test_reimport_does_not_duplicate(self):
        apply_plan(self.store, plan_from_file(self.path, self.store))
        n = len(self.store.entities())
        counts = apply_plan(self.store, plan_from_file(self.path, self.store))
        self.assertEqual(counts["created"], 0)
        self.assertEqual(len(self.store.entities()), n)

    def test_nearest_month_with_items(self):
        from budgetbuddy.monthview import nearest_month_with_items

        self.assertIsNone(nearest_month_with_items(load(self.store), "2027-01"))  # no items at all
        apply_plan(self.store, plan_from_file(self.path, self.store))
        self.assertIsNone(nearest_month_with_items(load(self.store), "2026-02"))  # items are in range
        self.assertEqual(nearest_month_with_items(load(self.store), "2025-06"), "2026-01")  # before: first start
        for ent in self.store.entities():  # after: every item ended -> latest end month
            if ent.end_month is None:
                self.store.conn.execute("UPDATE entities SET end_month='2026-05' WHERE id=?", (ent.id,))
        self.assertEqual(nearest_month_with_items(load(self.store), "2026-09"), "2026-05")
        self.assertEqual(nearest_month_with_items(load(self.store), "2025-12"), "2026-01")


if __name__ == "__main__":
    unittest.main()
