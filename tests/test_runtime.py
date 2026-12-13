import os
import tempfile
import unittest
from pathlib import Path

from budgetbuddy.applog import LOG_MAX, append_log
from budgetbuddy.db import InstanceLock, LockHeld
from budgetbuddy.paths import lock_path, log_path
from budgetbuddy.undo import UNDO_LIMIT, UndoStack


class LockLogUndoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["XDG_DATA_HOME"] = str(Path(self.tmp.name) / "data")
        os.environ["XDG_CONFIG_HOME"] = str(Path(self.tmp.name) / "config")
        os.environ["XDG_STATE_HOME"] = str(Path(self.tmp.name) / "state")

    def test_second_lock_fails(self):
        a = InstanceLock()
        b = InstanceLock()
        a.acquire()
        self.addCleanup(a.release)
        with self.assertRaises(LockHeld) as ctx:
            b.acquire()
        self.assertIn("BudgetBuddy is already open", str(ctx.exception))
        self.assertTrue(lock_path().exists())

    def test_log_trimmed_to_1mb(self):
        append_log("hello")
        append_log("x" * (LOG_MAX + 50))
        size = log_path().stat().st_size
        self.assertLessEqual(size, LOG_MAX)

    def test_undo_limit_20(self):
        stack = UndoStack()
        calls = []
        for i in range(25):
            stack.push(lambda i=i: calls.append(i))
        self.assertTrue(stack.can_undo())
        while stack.undo():
            pass
        self.assertEqual(len(calls), UNDO_LIMIT)
        self.assertEqual(calls[0], 24)
