"""Pure UI helpers: palettes, style sheet, wording and enabling rules (no Qt needed)."""

from __future__ import annotations

import unittest

from budgetbuddy.monthview import MonthTotals
from budgetbuddy.ui import logic
from budgetbuddy.ui.palette import (
    DARK,
    LIGHT,
    contrast,
    other_theme,
    palette_for,
    stylesheet,
    text_pairs,
)


class PaletteTests(unittest.TestCase):
    def test_text_pairs_meet_4_5_to_1(self):
        for p in (LIGHT, DARK):
            for name, fg, bg in text_pairs(p):
                self.assertGreaterEqual(contrast(fg, bg), 4.5, f"{'dark' if p.dark else 'light'}: {name}")

    def test_series_meet_3_to_1_on_backgrounds(self):
        for p in (LIGHT, DARK):
            for color in p.series:
                for bg in (p.bg, p.surface):
                    self.assertGreaterEqual(contrast(color, bg), 3.0, color)

    def test_contrast_extremes(self):
        self.assertAlmostEqual(contrast("#000000", "#ffffff"), 21.0, places=1)
        self.assertAlmostEqual(contrast("#777777", "#777777"), 1.0)

    def test_theme_choice(self):
        self.assertIs(palette_for("dark"), DARK)
        self.assertIs(palette_for("light"), LIGHT)
        self.assertIs(palette_for("anything"), LIGHT)
        self.assertEqual(other_theme("light"), "dark")
        self.assertEqual(other_theme("dark"), "light")

    def test_stylesheet_uses_palette_size_and_tick(self):
        css = stylesheet(DARK, 14, "/icons")
        self.assertIn(DARK.bg, css)
        self.assertIn("font-size: 14pt", css)
        self.assertIn("/icons/check-dark.svg", css)
        self.assertNotIn("url(", stylesheet(LIGHT, 11))


class WordingTests(unittest.TestCase):
    def test_month_title_and_money(self):
        self.assertEqual(logic.month_title("2026-12"), "December 2026")
        self.assertEqual(logic.display_money(-1250), "−$12.50")
        self.assertEqual(logic.plain_money(123456), "1,234.56")
        self.assertEqual(logic.plain_money(None), "")
        self.assertEqual(logic.compact_money(95000), "$950")
        self.assertEqual(logic.compact_money(1_240_000), "$12k")
        self.assertEqual(logic.compact_money(250_000), "$2.5k")
        self.assertEqual(logic.compact_money(-120_000_000), "−$1.2M")

    def test_month_stats_and_paid_share(self):
        t = MonthTotals(income=500000, expenses=300000, paid=75000, due=225000, left_over=200000,
                        checking=-1000, end_checking=199000, sections={})
        stats = {s.key: s for s in logic.month_stats(t)}
        self.assertEqual(stats["checking"].tone, "warn")
        self.assertEqual(stats["left_over"].tone, "good")
        self.assertEqual(stats["income"].value, "$5,000.00")
        self.assertEqual(logic.paid_share(t), (250, "Paid $750.00 · Due $2,250.00"))
        empty = MonthTotals(0, 0, 0, 0, 0, 0, 0, {})
        self.assertEqual(logic.paid_share(empty), (0, "No bills this month"))
        self.assertTrue(logic.totals_line(t).startswith("Checking -$10.00   Income $5,000.00"))

    def test_empty_month_hint(self):
        self.assertEqual(logic.empty_month_hint("2026-01", "2026-05"),
                         ("Nothing in 2026-01. Your items start in 2026-05.", "Go to 2026-05"))
        self.assertIn("end in 2025-03", logic.empty_month_hint("2026-01", "2025-03")[0])
        self.assertIsNone(logic.empty_month_hint("2026-01", None))

    def test_unique_names(self):
        self.assertEqual(logic.unique_names({1: "Bank", 2: "bank", 3: "Ally"}),
                         {1: "Bank (#1)", 2: "bank (#2)", 3: "Ally"})

    def test_audit_buttons(self):
        b = logic.audit_buttons("amount_drift", False, True, False)
        self.assertTrue(b.update)
        self.assertFalse(b.add)
        self.assertFalse(logic.audit_buttons("amount_drift", False, True, True).update)  # out of date
        self.assertFalse(logic.audit_buttons("book_error", False, False, False).ignore)
        self.assertEqual(logic.audit_buttons("stale", True, False, False).ignore_label, "Unignore")
        self.assertFalse(logic.audit_buttons(None, False, False, False).ignore)

    def test_audit_status(self):
        self.assertEqual(logic.audit_status(None, 0, 0, 0, False), ("Audit", ""))
        title, status = logic.audit_status("2026-01", 3, 1, 2, True)
        self.assertEqual(title, "Audit 2026-01: 3 finding(s)")
        self.assertEqual(status, "2 entities not linked (not audited) · 1 ignored · out of date — run again")

    def test_finding_cells(self):
        self.assertEqual(logic.finding_detail("Power: drift $5.00", True), "drift $5.00")
        self.assertEqual(logic.finding_detail("Untracked: x", False), "Untracked: x")
        self.assertEqual(logic.finding_item("", None, "NETFLIX"), "NETFLIX")

    def test_shortcuts_cover_the_spec_keys(self):
        keys = " ".join(k for k, _v in logic.SHORTCUTS)
        for key in ("Ctrl+Z", "Ctrl+T", "Ctrl+N", "F2", "Ctrl+Shift+A", "Ctrl+Enter", "Escape"):
            self.assertIn(key, keys)


class ChartHelperTests(unittest.TestCase):
    def test_nice_bounds_include_zero(self):
        try:
            from budgetbuddy.ui.charts import month_ticks, nice_bounds
        except ImportError:
            self.skipTest("PySide6 is not installed")
        lo, hi, step = nice_bounds(120_000, 2_480_000)
        self.assertEqual(lo, 0)
        self.assertGreaterEqual(hi, 2_480_000)
        self.assertEqual((hi - lo) % step, 0)
        lo, hi, _ = nice_bounds(-50_000, 10_000)
        self.assertLessEqual(lo, -50_000)
        self.assertEqual(nice_bounds(0, 0)[1], 10_000)
        labels = [f"2026-{m:02d}-{d:02d}" for m in (1, 2, 3) for d in (1, 15)]
        self.assertEqual(month_ticks(labels), [(0, "Jan 2026"), (2, "Feb"), (4, "Mar")])


if __name__ == "__main__":
    unittest.main()
