import os
import unittest

from budgetbuddy.ui.appearance import PALETTES, contrast_ratio


REQUIRED_PAIRS = (
    ("text", "bg"),
    ("text", "surface"),
    ("muted", "bg"),
    ("muted", "surface"),
    ("accent", "bg"),
    ("accent", "surface"),
    ("warn", "bg"),
    ("warn", "surface"),
    ("text", "selection"),
    ("text", "due"),
)


class AppearanceTests(unittest.TestCase):
    def test_text_contrast(self):
        for theme, pal in PALETTES.items():
            for fg, bg in REQUIRED_PAIRS:
                ratio = contrast_ratio(pal[fg], pal[bg])
                self.assertGreaterEqual(
                    ratio,
                    4.5,
                    f"{theme} {fg} on {bg} is {ratio:.2f}",
                )

    def test_series_contrast(self):
        for theme, pal in PALETTES.items():
            for i in range(1, 7):
                ratio = contrast_ratio(pal[f"series{i}"], pal["bg"])
                self.assertGreaterEqual(
                    ratio,
                    3.0,
                    f"{theme} series{i} on bg is {ratio:.2f}",
                )
