import json
import tempfile
import unittest
from pathlib import Path

from budgetbuddy.prefs import clamp_text_size, load_prefs, save_prefs


class PrefsTests(unittest.TestCase):
    def test_missing_file_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefs = load_prefs(Path(tmp) / "missing.json")
        self.assertEqual(prefs["theme"], "light")
        self.assertEqual(prefs["text_size"], 11)
        self.assertEqual(prefs["horizon"], 12)
        self.assertIsNone(prefs["last_viewed_month"])

    def test_malformed_file_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "prefs.json"
            path.write_text("{not json", encoding="utf-8")
            prefs = load_prefs(path)
        self.assertEqual(prefs["text_size"], 11)

    def test_bad_values_in_valid_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "prefs.json"
            path.write_text(
                json.dumps(
                    {
                        "text_size": 40.0,
                        "theme": "neon",
                        "horizon": 5,
                        "last_viewed_month": "2026-13",
                    }
                ),
                encoding="utf-8",
            )
            prefs = load_prefs(path)
        self.assertEqual(prefs["text_size"], 32)
        self.assertEqual(prefs["theme"], "light")
        self.assertEqual(prefs["horizon"], 12)
        self.assertIsNone(prefs["last_viewed_month"])

    def test_half_up_text_size(self):
        self.assertEqual(clamp_text_size(12.5), 13)

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "prefs.json"
            save_prefs(
                {
                    "text_size": 14,
                    "theme": "dark",
                    "horizon": 6,
                    "last_viewed_month": "2026-04",
                    "sections_open": {
                        "checking": False,
                        "spent_from_checking": True,
                        "credit_cards": True,
                        "loans": True,
                        "charged_to_cards": True,
                        "income": True,
                    },
                },
                path,
            )
            prefs = load_prefs(path)
        self.assertEqual(prefs["text_size"], 14)
        self.assertEqual(prefs["theme"], "dark")
        self.assertEqual(prefs["horizon"], 6)
        self.assertEqual(prefs["last_viewed_month"], "2026-04")
        self.assertFalse(prefs["sections_open"]["checking"])

    def test_legacy_theme_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "prefs.json"
            path.write_text('{"theme": "nord"}', encoding="utf-8")
            prefs = load_prefs(path)
        self.assertEqual(prefs["theme"], "dark")
        for old, new in (("house-light", "light"), ("Solarized-Light", "light"), ("dusk", "dark")):
            path_text = f'{{"theme": "{old}"}}'
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "prefs.json"
                path.write_text(path_text, encoding="utf-8")
                self.assertEqual(load_prefs(path)["theme"], new, old)
