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


class AppDirsTests(unittest.TestCase):
    """The folders per operating system (§8), worked out without touching the real ones."""

    def test_linux_uses_xdg_folders(self):
        from budgetbuddy.paths import app_dirs

        home = Path("/home/m")
        got = app_dirs("linux", {}, home)
        self.assertEqual((got.data, got.config, got.state),
                         (home / ".local/share/budgetbuddy", home / ".config/budgetbuddy",
                          home / ".local/state/budgetbuddy"))

    def test_macos_uses_library(self):
        from budgetbuddy.paths import app_dirs

        home = Path("/Users/m")
        got = app_dirs("darwin", {}, home)
        support = home / "Library" / "Application Support" / "BudgetBuddy"
        self.assertEqual((got.data, got.config, got.state), (support, support, home / "Library/Logs/BudgetBuddy"))

    def test_windows_uses_appdata(self):
        from budgetbuddy.paths import app_dirs

        env = {"APPDATA": "C:/Users/m/AppData/Roaming", "LOCALAPPDATA": "C:/Users/m/AppData/Local"}
        got = app_dirs("win32", env, Path("C:/Users/m"))
        self.assertEqual(got.data, Path("C:/Users/m/AppData/Roaming/BudgetBuddy"))
        self.assertEqual(got.config, got.data)
        self.assertEqual(got.state, Path("C:/Users/m/AppData/Local/BudgetBuddy/Logs"))
        # Without the variables, the usual folders under the home folder.
        bare = app_dirs("win32", {}, Path("C:/Users/m"))
        self.assertEqual(bare.data, Path("C:/Users/m/AppData/Roaming/BudgetBuddy"))

    def test_xdg_variables_win_everywhere(self):
        from budgetbuddy.paths import app_dirs

        env = {"XDG_DATA_HOME": "/x/d", "XDG_STATE_HOME": "/x/s"}
        for platform in ("linux", "darwin", "win32"):
            got = app_dirs(platform, env, Path("/h"))
            self.assertEqual((got.data, got.state), (Path("/x/d/budgetbuddy"), Path("/x/s/budgetbuddy")), platform)
        self.assertEqual(app_dirs("darwin", env, Path("/h")).config,
                         Path("/h/Library/Application Support/BudgetBuddy"))
