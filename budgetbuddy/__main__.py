"""Launch BudgetBuddy: umask, lock, prefs, database, window."""

from __future__ import annotations

import contextlib
import os
import sqlite3
import tkinter as tk
from tkinter import messagebox

from budgetbuddy import APP_NAME, SCHEMA_VERSION
from budgetbuddy.db import (
    BACKUP_COUNT,
    InstanceLock,
    LockHeld,
    backup_path,
    backup_to,
    connect,
    create_new_db,
    newest_good_backup,
    open_app_db,
    quick_check,
    schema_version,
)
from budgetbuddy.errors import BudgetError, SchemaTooNewError
from budgetbuddy.paths import data_dir, db_path
from budgetbuddy.prefs import load_prefs
from budgetbuddy.ui.main import run_app
from tkui import ensure_dpi_awareness


def _default_theme_dialog(message: str) -> None:
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror(APP_NAME, message, parent=root)
    root.destroy()


def _ask_restore() -> bool:
    root = tk.Tk()
    root.withdraw()
    try:
        return messagebox.askyesno(APP_NAME, "No database was found. Restore the newest backup?", parent=root)
    finally:
        root.destroy()


def _tell(message: str) -> None:
    root = tk.Tk()
    root.withdraw()
    try:
        messagebox.showinfo(APP_NAME, message, parent=root)
    finally:
        root.destroy()


def _newer_backups_exist() -> bool:
    for n in range(1, BACKUP_COUNT + 1):
        path = backup_path(n)
        if not path.exists():
            continue
        try:
            src = connect(path, readonly=True)
        except sqlite3.Error:
            continue
        try:
            if quick_check(src) and schema_version(src) > SCHEMA_VERSION:
                return True
        except sqlite3.Error:
            pass
        finally:
            src.close()
    return False


def open_database(ask_restore, tell) -> sqlite3.Connection:
    """Open the database, handling a missing one as §8 start-up says.

    Missing database + a good backup: offer to restore the newest (validated
    copy via ``Connection.backup`` into a temp file, then an atomic rename);
    declining creates a fresh schema. Only newer-schema backups: say so, leave
    them alone and create a fresh schema. No backups: first-run creation.
    """
    db = db_path()
    if db.exists():
        return open_app_db()
    backup = newest_good_backup()
    if backup is None:
        if _newer_backups_exist():
            tell("Backups from a newer version were found and left unchanged.")
        return create_new_db(db)
    if not ask_restore():
        return create_new_db(db)
    source = connect(backup, readonly=True)
    temp = db.with_suffix(db.suffix + ".restore.tmp")
    try:
        if not quick_check(source) or schema_version(source) > SCHEMA_VERSION:
            raise BudgetError("That backup is not valid for this version.")
        backup_to(source, temp)
    finally:
        source.close()
    os.replace(temp, db)
    return open_app_db(rotate=False)


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)
    ensure_dpi_awareness()
    data_dir().mkdir(parents=True, exist_ok=True)
    lock = InstanceLock()
    try:
        lock.acquire()
    except LockHeld as exc:
        _default_theme_dialog(str(exc))
        return 1

    conn = None
    try:
        prefs = load_prefs()
        conn = open_database(_ask_restore, _tell)
        run_app(conn=conn, prefs=prefs, lock=lock)
        return 0
    except SchemaTooNewError as exc:
        _default_theme_dialog(str(exc))
        return 1
    except Exception as exc:  # noqa: BLE001 - start-up failures are shown, not a traceback
        _default_theme_dialog(str(exc))
        return 1
    finally:
        if conn is not None:
            with contextlib.suppress(sqlite3.Error):
                conn.close()
        lock.release()


if __name__ == "__main__":
    raise SystemExit(main())
