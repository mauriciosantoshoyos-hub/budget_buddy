"""Session-only undo stack. Last 20 actions. One step each.

Most actions are recorded with :meth:`UndoStack.action`: a snapshot of every
user-data table (not Settings, which aren't undoable, §5.2). The data set is
small (hundreds of rows), so a whole-table snapshot is cheap and restores
*exactly* what was there before, whatever the action touched.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

UNDO_LIMIT = 20

# Parent tables first (insert order); reversed for deletes.
DATA_TABLES = ("entity_types", "entities", "amount_history", "rules", "month_entries", "ignored")

Snapshot = dict[str, tuple[list[str], list[tuple[Any, ...]]]]


def capture(conn: sqlite3.Connection) -> Snapshot:
    snap: Snapshot = {}
    for table in DATA_TABLES:
        cur = conn.execute(f"SELECT * FROM {table} ORDER BY rowid")
        cols = [d[0] for d in cur.description]
        snap[table] = (cols, [tuple(r) for r in cur.fetchall()])
    return snap


def restore(conn: sqlite3.Connection, snap: Snapshot) -> None:
    """Put every data table back to ``snap`` in one transaction."""
    try:
        conn.execute("PRAGMA defer_foreign_keys = ON")
        for table in reversed(DATA_TABLES):
            conn.execute(f"DELETE FROM {table}")
        for table in DATA_TABLES:
            cols, rows = snap[table]
            if not rows:
                continue
            marks = ", ".join("?" for _ in cols)
            conn.executemany(
                f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({marks})", rows
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


class UndoStack:
    def __init__(self) -> None:
        self._items: list[Callable[[], None]] = []

    def push(self, undo_fn: Callable[[], None]) -> None:
        self._items.append(undo_fn)
        if len(self._items) > UNDO_LIMIT:
            self._items.pop(0)

    def push_snapshot(self, conn: sqlite3.Connection, snap: Snapshot) -> None:
        self.push(lambda: restore(conn, snap))

    @contextmanager
    def action(self, conn: sqlite3.Connection) -> Iterator[None]:
        """Record one undo step around a block that changes data.

        The step is pushed only when the block finishes without raising and
        changed something. On an exception, data is put back to the snapshot
        so a half-done action never sticks, and the exception propagates.
        """
        before = capture(conn)
        try:
            yield
        except BaseException:
            conn.rollback()
            if capture(conn) != before:
                restore(conn, before)
            raise
        if capture(conn) != before:
            self.push_snapshot(conn, before)

    def can_undo(self) -> bool:
        return bool(self._items)

    def undo(self) -> bool:
        if not self._items:
            return False
        fn = self._items.pop()
        fn()
        return True

    def clear(self) -> None:
        self._items.clear()
