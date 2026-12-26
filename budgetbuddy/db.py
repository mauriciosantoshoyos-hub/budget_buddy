"""Schema, migrations, lock, backups, JSON dump, start-up order."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TextIO

from budgetbuddy import APP_NAME, SCHEMA_VERSION
from budgetbuddy.applog import ensure_private_dir, ensure_private_file
from budgetbuddy.errors import (
    BudgetError,
    DatabaseDamagedError,
    SchemaTooNewError,
    ValidationError,
)
from budgetbuddy.paths import (
    BACKUP_COUNT,
    backup_path,
    db_path,
    lock_path,
)

DEFAULT_TYPES = (
    ("Checking Account", "checking", None),
    ("Loan", "loan", None),
    ("Credit Card", "card", None),
    ("Monthly Expense", "expense", "monthly"),
    ("Yearly Expense", "expense", "yearly"),
    ("Monthly Income", "income", "monthly"),
    ("Yearly Income", "income", "yearly"),
)

DEFAULT_SETTINGS = {
    "gnucash_book": "",
    "match_window_days": 5,
    "tolerance_pct": "10",
    "tolerance_abs": 500,
    "stale_months": 3,
}

SCHEMA_SQL = """
CREATE TABLE entity_types (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE,
    kind TEXT NOT NULL,
    frequency TEXT,
    UNIQUE(name)
);
CREATE TABLE entities (
    id INTEGER PRIMARY KEY,
    type_id INTEGER NOT NULL REFERENCES entity_types(id),
    name TEXT NOT NULL,
    start_month TEXT NOT NULL,
    end_month TEXT,
    notes TEXT,
    gnucash_account TEXT,
    balance INTEGER,
    balance_as_of TEXT,
    apr TEXT,
    card_limit INTEGER,
    due_day INTEGER,
    due_month INTEGER,
    deposit_day INTEGER,
    deposit_month INTEGER,
    pay_from INTEGER REFERENCES entities(id),
    deposit_to INTEGER REFERENCES entities(id),
    category TEXT,
    target_month TEXT
);
CREATE TABLE amount_history (
    entity_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    effective_month TEXT NOT NULL,
    amount INTEGER,
    PRIMARY KEY (entity_id, effective_month)
);
CREATE TABLE rules (
    entity_id INTEGER PRIMARY KEY REFERENCES entities(id) ON DELETE CASCADE,
    description_contains TEXT,
    tolerance_pct TEXT,
    tolerance_abs INTEGER
);
CREATE TABLE month_entries (
    entity_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    month TEXT NOT NULL,
    paid INTEGER,
    note TEXT,
    PRIMARY KEY (entity_id, month)
);
CREATE TABLE ignored (
    finding_type TEXT NOT NULL,
    entity_id INTEGER REFERENCES entities(id) ON DELETE CASCADE,
    description TEXT,
    book_account TEXT,
    month TEXT
);
CREATE TABLE settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    gnucash_book TEXT NOT NULL DEFAULT '',
    match_window_days INTEGER NOT NULL,
    tolerance_pct TEXT NOT NULL,
    tolerance_abs INTEGER NOT NULL,
    stale_months INTEGER NOT NULL,
    schema_version INTEGER NOT NULL
);
CREATE INDEX idx_entities_type ON entities(type_id);
CREATE INDEX idx_amount_history_month ON amount_history(effective_month);
"""

MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {}


class LockHeld(BudgetError):
    pass


class InstanceLock:
    """One copy of the app at a time: an exclusive lock on the lock file (§8 Single instance).

    Unix (Linux, macOS) uses ``fcntl.flock``; Windows uses ``msvcrt.locking`` on the
    file's first byte. Either way the system lets go when the process ends, even
    after a crash, so a lock is never left stale.
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or lock_path()
        self._fh: TextIO | None = None

    def acquire(self) -> None:
        """Take the lock and write this process id into the file; LockHeld if another copy has it."""
        ensure_private_dir(self.path.parent)
        fh = open(self.path, "a+", encoding="utf-8")  # noqa: SIM115 - held open for the lock's lifetime
        os.chmod(self.path, stat.S_IRUSR | stat.S_IWUSR)
        try:
            _lock_file(fh)
        except OSError as exc:
            fh.close()
            raise LockHeld(f"{APP_NAME} is already open") from exc
        self._fh = fh
        if sys.platform != "win32":
            # On Windows the locked first byte can't be rewritten through this
            # handle's buffer reliably, and the id is for information only.
            fh.seek(0)
            fh.truncate()
            fh.write(str(os.getpid()))
            fh.flush()

    def release(self) -> None:
        """Let go of the lock (safe to call twice)."""
        fh, self._fh = self._fh, None
        if fh is None:
            return
        try:
            _unlock_file(fh)
        finally:
            fh.close()


def _lock_file(fh: TextIO) -> None:
    """Lock ``fh`` exclusively without waiting; OSError when another process holds it."""
    if sys.platform == "win32":
        import msvcrt

        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_file(fh: TextIO) -> None:
    """Undo :func:`_lock_file`."""
    if sys.platform == "win32":
        import msvcrt

        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def connect(path: Path | None = None, *, readonly: bool = False) -> sqlite3.Connection:
    target = path or db_path()
    if readonly:
        # as_uri() percent-encodes the path, so "#", "?" or "%" in it can't
        # be read as URI syntax.
        uri = Path(target).resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
    else:
        conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _apply_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)
    for name, kind, frequency in DEFAULT_TYPES:
        conn.execute(
            "INSERT INTO entity_types (name, kind, frequency) VALUES (?, ?, ?)",
            (name, kind, frequency),
        )
    conn.execute(
        """INSERT INTO settings (
            id, gnucash_book, match_window_days, tolerance_pct,
            tolerance_abs, stale_months, schema_version
        ) VALUES (1, ?, ?, ?, ?, ?, ?)""",
        (
            DEFAULT_SETTINGS["gnucash_book"],
            DEFAULT_SETTINGS["match_window_days"],
            DEFAULT_SETTINGS["tolerance_pct"],
            DEFAULT_SETTINGS["tolerance_abs"],
            DEFAULT_SETTINGS["stale_months"],
            SCHEMA_VERSION,
        ),
    )


def create_new_db(path: Path | None = None) -> sqlite3.Connection:
    target = path or db_path()
    ensure_private_dir(target.parent)
    if target.exists():
        target.unlink()
    conn = connect(target)
    _apply_schema(conn)
    conn.commit()
    ensure_private_file(target)
    return conn


def quick_check(conn: sqlite3.Connection) -> bool:
    row = conn.execute("PRAGMA quick_check").fetchone()
    return row is not None and str(row[0]).lower() == "ok"


def has_app_schema(conn: sqlite3.Connection) -> bool:
    """True if ``conn`` holds this app's schema (a settings row, version ≥ 1).

    conn: the database to look at.
    Returns False for an empty or foreign SQLite file, which must never be
    rotated into a backup, counted as a good backup or migrated.
    """
    return schema_version(conn) >= 1


def schema_version(conn: sqlite3.Connection) -> int:
    try:
        row = conn.execute("SELECT schema_version FROM settings WHERE id = 1").fetchone()
    except sqlite3.DatabaseError:
        return 0
    if row is None:
        return 0
    return int(row[0])


def migrate(conn: sqlite3.Connection, target: int = SCHEMA_VERSION) -> None:
    version = schema_version(conn)
    if version < 1:
        # A real database always starts at a numbered schema (§8); version 0
        # means no settings table, so there is nothing to migrate.
        raise BudgetError(f"This is not a {APP_NAME} database.")
    if version > target:
        raise SchemaTooNewError(
            f"This database is from a newer {APP_NAME} (schema {version})."
        )
    while version < target:
        step = version + 1
        fn = MIGRATIONS.get(step)
        if fn is None:
            raise BudgetError(f"No migration to schema {step}.")
        fn(conn)
        conn.execute("UPDATE settings SET schema_version = ? WHERE id = 1", (step,))
        version = step
    conn.commit()


def backup_to(src: sqlite3.Connection, dest_path: Path) -> None:
    ensure_private_dir(dest_path.parent)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest = sqlite3.connect(dest_path)
    try:
        src.backup(dest)
    finally:
        dest.close()
    ensure_private_file(dest_path)


def rotate_backups(src: sqlite3.Connection) -> None:
    if not quick_check(src):
        raise BudgetError("Database failed an integrity check; it was not backed up.")
    third = backup_path(3)
    second = backup_path(2)
    first = backup_path(1)
    if third.exists():
        third.unlink()
    if second.exists():
        second.replace(third)
        ensure_private_file(third)
    if first.exists():
        first.replace(second)
        ensure_private_file(second)
    backup_to(src, first)


def newest_good_backup(max_schema: int = SCHEMA_VERSION) -> Path | None:
    for n in range(1, BACKUP_COUNT + 1):
        path = backup_path(n)
        if not path.exists():
            continue
        try:
            conn = connect(path, readonly=True)
        except sqlite3.Error:
            continue
        try:
            if not quick_check(conn) or not has_app_schema(conn):
                continue
            ver = schema_version(conn)
            if ver > max_schema:
                continue
            return path
        except sqlite3.DatabaseError:
            # Not an SQLite file at all ("file is not a database").
            continue
        finally:
            conn.close()
    return None


def list_backups() -> list[dict[str, Any]]:
    items = []
    for n in range(1, BACKUP_COUNT + 1):
        path = backup_path(n)
        if not path.exists():
            continue
        info: dict[str, Any] = {
            "n": n,
            "path": path,
            "mtime": path.stat().st_mtime,
            "usable": True,
            "reason": "",
            "entity_count": 0,
            "schema_version": None,
        }
        try:
            conn = connect(path, readonly=True)
            try:
                if not quick_check(conn):
                    info["usable"] = False
                    info["reason"] = "Failed integrity check"
                elif not has_app_schema(conn):
                    info["usable"] = False
                    info["reason"] = f"Not a {APP_NAME} database"
                else:
                    ver = schema_version(conn)
                    info["schema_version"] = ver
                    if ver > SCHEMA_VERSION:
                        info["usable"] = False
                        info["reason"] = f"Newer schema ({ver})"
                    info["entity_count"] = conn.execute(
                        "SELECT COUNT(*) FROM entities"
                    ).fetchone()[0]
            finally:
                conn.close()
        except sqlite3.Error as exc:
            info["usable"] = False
            info["reason"] = str(exc)
        items.append(info)
    return items


def dump_app_data(conn: sqlite3.Connection) -> dict[str, Any]:
    def rows(sql: str) -> list[dict[str, Any]]:
        return [dict(r) for r in conn.execute(sql)]

    settings = dict(conn.execute("SELECT * FROM settings WHERE id = 1").fetchone())
    return {
        "schema_version": settings["schema_version"],
        "settings": {
            "gnucash_book": settings["gnucash_book"],
            "match_window_days": settings["match_window_days"],
            "tolerance_pct": settings["tolerance_pct"],
            "tolerance_abs": settings["tolerance_abs"],
            "stale_months": settings["stale_months"],
        },
        "entity_types": rows("SELECT * FROM entity_types ORDER BY id"),
        "entities": rows("SELECT * FROM entities ORDER BY id"),
        "amount_history": rows(
            "SELECT * FROM amount_history ORDER BY entity_id, effective_month"
        ),
        "rules": rows("SELECT * FROM rules ORDER BY entity_id"),
        "month_entries": rows(
            "SELECT * FROM month_entries ORDER BY entity_id, month"
        ),
        "ignored": rows("SELECT * FROM ignored ORDER BY rowid"),
    }


def export_json(conn: sqlite3.Connection, path: Path) -> None:
    data = dump_app_data(conn)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
    tmp.replace(path)


TABLES = (
    "ignored",
    "month_entries",
    "rules",
    "amount_history",
    "entities",
    "entity_types",
)


def _insert_row(conn: sqlite3.Connection, table: str, row: dict[str, Any]) -> None:
    cols = list(row.keys())
    placeholders = ", ".join("?" for _ in cols)
    colnames = ", ".join(cols)
    conn.execute(
        f"INSERT INTO {table} ({colnames}) VALUES ({placeholders})",
        [row[c] for c in cols],
    )


def load_app_data_into(conn: sqlite3.Connection, data: dict[str, Any]) -> None:
    # Rows go in by table and id, so an entity may point (pay_from /
    # deposit_to) at a later id; check references at commit, as undo does.
    conn.execute("PRAGMA defer_foreign_keys = ON")
    for table in TABLES:
        conn.execute(f"DELETE FROM {table}")
    settings = data["settings"]
    conn.execute(
        """UPDATE settings SET
            gnucash_book = ?, match_window_days = ?, tolerance_pct = ?,
            tolerance_abs = ?, stale_months = ?, schema_version = ? WHERE id = 1""",
        (
            settings.get("gnucash_book", ""),
            settings["match_window_days"],
            settings["tolerance_pct"],
            settings["tolerance_abs"],
            settings["stale_months"],
            data["schema_version"],
        ),
    )
    for table in (
        "entity_types",
        "entities",
        "amount_history",
        "rules",
        "month_entries",
        "ignored",
    ):
        for row in data.get(table, []):
            _insert_row(conn, table, row)


def parse_export(text: str) -> dict[str, Any]:
    data = json.loads(text)
    if not isinstance(data, dict):
        raise BudgetError("Not a BudgetBuddy export.")
    if "schema_version" not in data or "settings" not in data:
        raise BudgetError("Not a BudgetBuddy export.")
    version = data["schema_version"]
    if type(version) is not int or version < 1:
        raise ValidationError("Not a BudgetBuddy export (bad schema_version).")
    if version > SCHEMA_VERSION:
        raise BudgetError(
            f"This export is from a newer {APP_NAME} (schema {data['schema_version']})."
        )
    return data


def db_file_present(path: Path) -> bool:
    """True if a database file with content exists at ``path``.

    path: where the database lives.
    A zero-length file (e.g. left by a crash during first-run creation) holds
    no data, so start-up treats it like a missing database.
    """
    return path.exists() and path.stat().st_size > 0


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def open_app_db(
    *,
    path: Path | None = None,
    rotate: bool = True,
) -> sqlite3.Connection:
    """Open or create the database after lock/prefs (caller handles those)."""
    target = path or db_path()
    ensure_private_dir(target.parent)
    if not db_file_present(target):
        backup = newest_good_backup()
        if backup is not None:
            raise FileNotFoundError(str(backup))
        return create_new_db(target)
    conn = connect(target)
    try:
        healthy = quick_check(conn)
        is_app = healthy and has_app_schema(conn)
    except sqlite3.DatabaseError:
        healthy = is_app = False
    if not healthy:
        conn.close()
        raise DatabaseDamagedError("The database failed an integrity check.")
    if not is_app:
        conn.close()
        raise DatabaseDamagedError(f"The database file is not a {APP_NAME} database.")
    ver = schema_version(conn)
    if ver > SCHEMA_VERSION:
        conn.close()
        raise SchemaTooNewError(
            f"This database is from a newer {APP_NAME} (schema {ver})."
        )
    if rotate:
        rotate_backups(conn)
    if ver < SCHEMA_VERSION:
        migrate(conn)
    ensure_private_file(target)
    return conn
