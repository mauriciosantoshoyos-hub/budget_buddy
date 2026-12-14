import os
import tempfile
import unittest
from pathlib import Path

from budgetbuddy.paths import (
    config_dir,
    data_dir,
    db_path,
    log_path,
    prefs_path,
    state_dir,
)


class PathTests(unittest.TestCase):
    def test_xdg_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["XDG_DATA_HOME"] = str(Path(tmp) / "d")
            os.environ["XDG_CONFIG_HOME"] = str(Path(tmp) / "c")
            os.environ["XDG_STATE_HOME"] = str(Path(tmp) / "s")
            self.assertEqual(data_dir(), Path(tmp) / "d" / "budgetbuddy")
            self.assertEqual(config_dir(), Path(tmp) / "c" / "budgetbuddy")
            self.assertEqual(state_dir(), Path(tmp) / "s" / "budgetbuddy")
            self.assertEqual(db_path().name, "budgetbuddy.db")
            self.assertEqual(prefs_path().name, "prefs.json")
            self.assertEqual(log_path().name, "budgetbuddy.log")
