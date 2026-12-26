"""Launch BudgetBuddy: umask, lock, prefs, database, window."""

from __future__ import annotations

import contextlib
import os
import sqlite3
from collections.abc import Callable
from pathlib import Path

from budgetbuddy import SCHEMA_VERSION
from budgetbuddy.applog import log_exception
from budgetbuddy.db import (
    BACKUP_COUNT,
    InstanceLock,
    LockHeld,
    backup_path,
    backup_to,
    connect,
    create_new_db,
    db_file_present,
    newest_good_backup,
    open_app_db,
    quick_check,
    schema_version,
)
from budgetbuddy.errors import BudgetError, DatabaseDamagedError, SchemaTooNewError
from budgetbuddy.paths import data_dir, db_path
from budgetbuddy.prefs import load_prefs


def _show_error(message: str) -> None:
    from budgetbuddy.ui.app import message as show

    show(message, warn=True)


def _ask_restore() -> bool:
    from budgetbuddy.ui.app import message as show

    return show("No database was found. Restore the newest backup?", question=True)


def _ask_restore_damaged(message: str) -> bool:
    from budgetbuddy.ui.app import message as show

    return show(f"{message}\n\nRestore the newest good backup?", question=True, warn=True)


def _never_restore(message: str) -> bool:
    return False


def _tell(message: str) -> None:
    from budgetbuddy.ui.app import message as show

    show(message)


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


def _restore_newest(backup: Path, db: Path) -> sqlite3.Connection:
    """Put ``backup`` in place of the database file and open it (§8).

    backup: the good backup to restore (from ``newest_good_backup``).
    db: the database path; an existing (failing) file there is overwritten,
        never rotated into the backups.
    Returns the open database; start-up resumes at "read schema_version"
    with no backup rotation, migrating if the backup is older.
    """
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


def open_database(
    ask_restore: Callable[[], bool],
    tell: Callable[[str], None],
    ask_restore_damaged: Callable[[str], bool] = _never_restore,
) -> sqlite3.Connection:
    """Open the database, handling a missing or failing one as §8 start-up says.

    ask_restore: asks whether to restore the newest backup when no database
        file exists; True means restore.
    tell: shows an informational message.
    ask_restore_damaged: given the failure message, asks whether to restore
        the newest good backup over a database that failed its integrity
        check (or isn't an app database); True means restore.

    Missing database + a good backup: offer to restore the newest (validated
    copy via ``Connection.backup`` into a temp file, then an atomic rename);
    declining creates a fresh schema. Only newer-schema backups: say so, leave
    them alone and create a fresh schema. No backups: first-run creation.
    Failing database: never rotated; offer the same restore, overwriting it.
    With no good backup, or if declined, raise so start-up shows the message
    and exits without writing.
    Returns the open database connection.
    """
    db = db_path()
    if db_file_present(db):
        try:
            return open_app_db()
        except DatabaseDamagedError as exc:
            backup = newest_good_backup()
            if backup is None:
                raise DatabaseDamagedError(f"{exc} No good backup was found.") from exc
            if not ask_restore_damaged(str(exc)):
                raise
            return _restore_newest(backup, db)
    backup = newest_good_backup()
    if backup is None:
        if _newer_backups_exist():
            tell("Backups from a newer version were found and left unchanged.")
        return create_new_db(db)
    if not ask_restore():
        return create_new_db(db)
    return _restore_newest(backup, db)


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)
    data_dir().mkdir(parents=True, exist_ok=True)
    lock = InstanceLock()
    try:
        lock.acquire()
    except LockHeld as exc:
        _show_error(str(exc))
        return 1

    conn = None
    try:
        prefs = load_prefs()
        from budgetbuddy.ui.app import startup_theme

        startup_theme(prefs)  # restore / integrity messages use the saved look (§8)
        conn = open_database(_ask_restore, _tell, _ask_restore_damaged)
        from budgetbuddy.ui.app import run_app

        return run_app(conn=conn, prefs=prefs, lock=lock)
    except (SchemaTooNewError, DatabaseDamagedError) as exc:
        _show_error(str(exc))
        return 1
    except Exception as exc:  # noqa: BLE001 - start-up failures are shown, not a traceback
        with contextlib.suppress(OSError):
            log_exception(exc)
        _show_error(str(exc))
        return 1
    finally:
        if conn is not None:
            with contextlib.suppress(sqlite3.Error):
                conn.close()
        lock.release()


if __name__ == "__main__":
    raise SystemExit(main())
