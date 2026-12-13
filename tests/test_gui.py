import os
import unittest

from budgetbuddy.prefs import default_prefs


def _has_display() -> bool:
    if not os.environ.get("DISPLAY"):
        return False
    try:
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        root.update_idletasks()
        root.destroy()
        return True
    except Exception:
        return False


@unittest.skipUnless(_has_display(), "no display")
class GuiTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path

        from budgetbuddy.db import InstanceLock, create_new_db
        from budgetbuddy.ui.main import MainWindow
        import tkinter as tk

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["XDG_DATA_HOME"] = str(Path(self.tmp.name) / "data")
        os.environ["XDG_CONFIG_HOME"] = str(Path(self.tmp.name) / "config")
        os.environ["XDG_STATE_HOME"] = str(Path(self.tmp.name) / "state")
        self.conn = create_new_db()
        self.lock = InstanceLock()
        self.lock.acquire()
        self.root = tk.Tk()
        prefs = default_prefs()
        prefs["last_viewed_month"] = "2026-01"
        self.win = MainWindow(self.root, self.conn, prefs, self.lock)
        self.root.update_idletasks()

    def tearDown(self):
        try:
            self.win.close()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def test_tabs(self):
        tabs = [self.win.notebook.tab(i, "text") for i in range(len(self.win.notebook.tabs()))]
        self.assertEqual(tabs, ["Month", "Projections", "Settings"])
        self.assertEqual(self.root.title(), "BudgetBuddy")

    def test_theme_toggle(self):
        self.win.appearance.set_theme("dark")
        self.root.update_idletasks()
        self.assertEqual(self.win.appearance.theme, "dark")
        self.win.appearance.bump(1)
        self.assertEqual(self.win.appearance.text_size, 12)
        self.win.appearance.reset_text_size()
        self.assertEqual(self.win.appearance.text_size, 11)
