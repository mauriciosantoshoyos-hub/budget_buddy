"""Pure snapshot helpers: inputs in, expected values out (no database)."""

import unittest
from types import MappingProxyType

from budgetbuddy.model import Entity
from budgetbuddy.snapshot import BudgetData, amount_in_effect, with_edits, with_kinds


def ent(eid: int, kind: str, **fields: object) -> Entity:
    return Entity(id=eid, type_id=1, name=f"E{eid}", start_month="2026-01", extra={"kind": kind}, **fields)


class SnapshotTests(unittest.TestCase):
    def test_amount_in_effect_takes_latest_row_not_after_month(self) -> None:
        history = (("2026-01", 100), ("2026-04", None), ("2026-07", 300))
        self.assertIsNone(amount_in_effect(history, "2025-12"))
        self.assertEqual(amount_in_effect(history, "2026-03"), 100)
        self.assertIsNone(amount_in_effect(history, "2026-05"))  # card on Auto
        self.assertEqual(amount_in_effect(history, "2030-01"), 300)
        self.assertIsNone(amount_in_effect((), "2026-01"))

    def test_with_kinds_copies_and_looks_up_account_kinds(self) -> None:
        card = ent(1, "card")
        bill = ent(2, "expense", pay_from=1)
        pay = ent(3, "income", deposit_to=9)  # unknown account
        out = with_kinds((card, bill, pay))
        self.assertEqual(out[1].extra["pay_from_kind"], "card")
        self.assertIsNone(out[2].extra["deposit_to_kind"])
        self.assertNotIn("pay_from_kind", bill.extra)  # input untouched

    def test_with_edits_acts_like_a_history_row(self) -> None:
        data = BudgetData(
            entities=(ent(1, "checking", balance=500), ent(2, "expense")),
            amounts=MappingProxyType({2: (("2026-01", 100), ("2026-03", 200), ("2026-06", 600))}),
        )
        out = with_edits(data, {2: ("2026-03", 250), 5: ("2026-02", 7)}, {1: -40})
        self.assertEqual(out.amounts[2], (("2026-01", 100), ("2026-03", 250), ("2026-06", 600)))
        self.assertEqual(out.amounts[5], (("2026-02", 7),))
        self.assertEqual(out.entities[0].balance, -40)
        self.assertEqual(data.amounts[2][1], ("2026-03", 200))  # original untouched
        self.assertEqual(data.entities[0].balance, 500)


if __name__ == "__main__":
    unittest.main()
