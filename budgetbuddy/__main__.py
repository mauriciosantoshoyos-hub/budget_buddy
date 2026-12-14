"""Launch BudgetBuddy: umask, lock, prefs, database, window."""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import messagebox

from budgetbuddy import APP_NAME
from budgetbuddy.db import (
    InstanceLock,
    LockHeld,
    newest_good_backup,
    open_app_db,
)
from budgetbuddy.errors import SchemaTooNewError
from budgetbuddy.paths import data_dir
from budgetbuddy.prefs import load_prefs
from budgetbuddy.ui.main import run_app
from tkui import ensure_dpi_awareness


def _default_theme_dialog(message: str) -> None:
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror(APP_NAME, message, parent=root)
    root.destroy()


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
    prefs = load_prefs()

    from budgetbuddy.paths import db_path

    db = db_path()
    if not db.exists():
        backup = newest_good_backup()
        if backup is not None:
            root = tk.Tk()
            root.withdraw()
            restore = messagebox.askyesno(
                APP_NAME,
                "No database was found. Restore the newest backup?",
                parent=root,
            )
            root.destroy()
            if restore:
                import shutil

                shutil.copy2(backup, db)
                os.chmod(db, 0o600)
    try:
        conn = open_app_db()
    except SchemaTooNewError as exc:
        lock.release()
        _default_theme_dialog(str(exc))
        return 1
    except Exception as exc:  # noqa: BLE001 - any start-up failure is shown, not a traceback
        lock.release()
        _default_theme_dialog(str(exc))
        return 1
    run_app(conn=conn, prefs=prefs, lock=lock)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
