import os
import tempfile
import unittest
from pathlib import Path

from budgetbuddy.errors import ValidationError
from budgetbuddy.loanhelp import helper_view
from tests.test_gui import _has_display


def _xdg(test):
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    for k in ("DATA", "CONFIG", "STATE"):
        os.environ[f"XDG_{k}_HOME"] = str(Path(tmp.name) / k.lower())
    return Path(tmp.name)


class LoanHelperViewTests(unittest.TestCase):
    def test_floor_needs_only_balance_and_apr(self):
        floor, finish, warn, cents = helper_view("12000", "12", "", "", "")
        self.assertEqual(floor, "Interest-only floor: $120.00/month")
        self.assertEqual((finish, warn, cents), ("", False, None))

    def test_both_hidden_at_or_below_zero_balance_or_bad_input(self):
        for bal, apr in (("0", "12"), ("-5", "12"), ("abc", "12"), ("100", ""), ("100", "x")):
            self.assertEqual(helper_view(bal, apr, "2026-01", "2026-12", "50")[:2], ("", ""), (bal, apr))

    def test_warn_when_payment_at_or_below_floor(self):
        self.assertTrue(helper_view("12000", "12", "", "", "120")[2])
        self.assertTrue(helper_view("12000", "12", "", "", "100")[2])
        self.assertFalse(helper_view("12000", "12", "", "", "120.01")[2])
        self.assertFalse(helper_view("12000", "12", "", "", "")[2])
        self.assertFalse(helper_view("12000", "12", "", "", "junk")[2])

    def test_finish_by_and_target_before_as_of(self):
        _f, finish, _w, cents = helper_view("1200", "0", "2026-01", "2026-12", "")
        self.assertEqual((finish, cents), ("Payment to finish by 2026-12: $100.00/month", 10000))
        _f, finish, _w, cents = helper_view("1200", "0", "2026-05", "2026-03", "")
        self.assertIn("before", finish)
        self.assertIsNone(cents)

    def test_not_reachable(self):
        _f, finish, _w, cents = helper_view("999999999.99", "30", "2026-01", "2026-01", "")
        self.assertIn("not reachable by the target month", finish)
        self.assertIsNone(cents)


class TypeCasefoldTests(unittest.TestCase):
    def test_unicode_casefold_duplicates_rejected_on_add_and_rename(self):
        from budgetbuddy.db import create_new_db
        from budgetbuddy.model import Store

        _xdg(self)
        conn = create_new_db()
        self.addCleanup(conn.close)
        store = Store(conn)
        store.add_type("Straße", "expense", "monthly")
        with self.assertRaises(ValidationError):
            store.add_type("STRASSE", "expense", "monthly")  # NOCASE alone would allow this
        other = store.add_type("Other", "expense", "monthly")
        with self.assertRaises(ValidationError):
            store.update_type(other.id, name="strasse")
        store.update_type(other.id, name="OTHER")  # renaming to itself in another case is fine


class StartupDatabaseTests(unittest.TestCase):
    def setUp(self):
        _xdg(self)
        from budgetbuddy.paths import data_dir

        data_dir().mkdir(parents=True, exist_ok=True)

    def _make_backup(self, version=None):
        from budgetbuddy.db import backup_path, backup_to, create_new_db
        from budgetbuddy.model import Store
        from budgetbuddy.paths import db_path

        conn = create_new_db()
        Store(conn).add_type("FromBackup", "expense", "monthly")
        if version is not None:
            conn.execute("UPDATE settings SET schema_version = ?", (version,))
            conn.commit()
        backup_to(conn, backup_path(1))
        conn.close()
        db_path().unlink()

    def test_restore_accepted_copies_newest_backup(self):
        from budgetbuddy.__main__ import open_database
        from budgetbuddy.model import Store

        self._make_backup()
        conn = open_database(lambda: True, lambda m: self.fail(m))
        self.addCleanup(conn.close)
        self.assertIn("FromBackup", [t.name for t in Store(conn).types()])

    def test_restore_declined_creates_defaults(self):
        from budgetbuddy.__main__ import open_database
        from budgetbuddy.model import Store

        self._make_backup()
        conn = open_database(lambda: False, lambda m: self.fail(m))
        self.addCleanup(conn.close)
        names = [t.name for t in Store(conn).types()]
        self.assertNotIn("FromBackup", names)
        self.assertEqual(len(names), 7)

    def test_only_newer_backups_are_reported_and_left_alone(self):
        from budgetbuddy import SCHEMA_VERSION
        from budgetbuddy.__main__ import open_database
        from budgetbuddy.db import backup_path

        self._make_backup(version=SCHEMA_VERSION + 1)
        before = backup_path(1).read_bytes()
        told = []
        conn = open_database(lambda: self.fail("must not offer"), told.append)
        self.addCleanup(conn.close)
        self.assertEqual(told, ["Backups from a newer version were found and left unchanged."])
        self.assertEqual(backup_path(1).read_bytes(), before)


@unittest.skipUnless(_has_display(), "no display")
class SizeButtonTests(unittest.TestCase):
    def test_buttons_disable_at_bounds(self):
        import contextlib
        import tkinter as tk

        from budgetbuddy.db import InstanceLock, create_new_db
        from budgetbuddy.prefs import default_prefs
        from budgetbuddy.ui.main import MainWindow

        _xdg(self)
        conn = create_new_db()
        lock = InstanceLock()
        lock.acquire()
        root = tk.Tk()
        prefs = default_prefs()
        prefs["last_viewed_month"] = "2026-01"
        prefs["text_size"] = 32
        win = MainWindow(root, conn, prefs, lock)
        try:
            self.assertEqual(win.appearance.text_size, 32)  # tkui's own ceiling is lower
            self.assertTrue(win.size_btns.larger.instate(["disabled"]))
            self.assertFalse(win.size_btns.smaller.instate(["disabled"]))
            win.size_btns.smaller.invoke()  # the button path, not the shortcut
            self.assertEqual(win.appearance.text_size, 31)
            self.assertFalse(win.size_btns.larger.instate(["disabled"]))
            for _ in range(30):
                win._bump_text(-1)
            self.assertTrue(win.size_btns.smaller.instate(["disabled"]))
            self.assertFalse(win.size_btns.larger.instate(["disabled"]))
        finally:
            with contextlib.suppress(tk.TclError):
                win.close()
            with contextlib.suppress(tk.TclError):
                root.destroy()


if __name__ == "__main__":
    unittest.main()
