"""Read-only GnuCash SQLite books."""

from __future__ import annotations

import os
import sqlite3
import tempfile
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from budgetbuddy.errors import BookError
from budgetbuddy.money import round_cents

GNUCASH_TABLES = ("accounts", "splits", "transactions", "books")


def describe_unreadability(path: str | Path | None) -> str | None:
    if not path:
        return "No book path set."
    p = Path(path)
    if not p.exists():
        return "Book file is missing."
    return None


def _open_sqlite(path: Path) -> sqlite3.Connection:
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise BookError(f"Can't read book: {exc}") from exc
    conn.row_factory = sqlite3.Row
    names = {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    if not set(GNUCASH_TABLES).issubset(names):
        conn.close()
        raise BookError("Not a GnuCash book")
    return conn


@dataclass
class BookAccount:
    guid: str
    name: str
    account_type: str
    parent_guid: str | None
    hidden: bool
    placeholder: bool
    commodity_guid: str | None
    path: str = ""


class Book:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        reason = describe_unreadability(self.path)
        if reason:
            raise BookError(reason)
        header = self.path.read_bytes()[:16]
        if header.startswith(b"\x1f\x8b") or header[:5] == b"<?xml" or b"gnc-v2" in header:
            raise BookError("Not a GnuCash book")
        try:
            self.conn = _open_sqlite(self.path)
        except sqlite3.OperationalError as exc:
            msg = str(exc).lower()
            if "locked" in msg or "busy" in msg:
                self.conn = self._temp_copy()
            else:
                raise BookError("Not a GnuCash book") from exc
        except sqlite3.Error as exc:
            raise BookError("Not a GnuCash book") from exc
        self._accounts = self._load_accounts()

    def _temp_copy(self) -> sqlite3.Connection:
        fd, name = tempfile.mkstemp(prefix="budgetbuddy-book-")
        os.close(fd)
        tmp = Path(name)
        try:
            src = sqlite3.connect(self.path)
            dest = sqlite3.connect(tmp)
            src.backup(dest)
            src.close()
            dest.close()
            os.chmod(tmp, 0o600)
            conn = _open_sqlite(tmp)
            self._tmp = tmp
            return conn
        except Exception as exc:
            tmp.unlink(missing_ok=True)
            raise BookError(f"Can't read book: {exc}") from exc

    def close(self) -> None:
        try:
            self.conn.close()
        finally:
            tmp = getattr(self, "_tmp", None)
            if tmp:
                Path(tmp).unlink(missing_ok=True)

    def _load_accounts(self) -> dict[str, BookAccount]:
        rows = self.conn.execute(
            """SELECT guid, name, account_type, parent_guid, hidden, placeholder, commodity_guid
               FROM accounts"""
        ).fetchall()
        accounts = {
            r["guid"]: BookAccount(
                guid=r["guid"],
                name=r["name"],
                account_type=r["account_type"],
                parent_guid=r["parent_guid"],
                hidden=bool(r["hidden"]),
                placeholder=bool(r["placeholder"]),
                commodity_guid=r["commodity_guid"],
            )
            for r in rows
        }
        for acc in accounts.values():
            parts = []
            cur = acc
            seen = set()
            while cur and cur.guid not in seen:
                seen.add(cur.guid)
                parts.append(cur.name)
                cur = accounts.get(cur.parent_guid or "")
            acc.path = ":".join(reversed(parts))
        return accounts

    def accounts(self) -> list[BookAccount]:
        return list(self._accounts.values())

    def account(self, guid: str) -> BookAccount | None:
        return self._accounts.get(guid)

    def eligible(self, kind: str) -> list[BookAccount]:
        want = {
            "checking": {"BANK"},
            "loan": {"CREDIT", "LIABILITY"},
            "card": {"CREDIT", "LIABILITY"},
            "expense": {"EXPENSE"},
            "income": {"INCOME"},
        }[kind]
        return [
            a
            for a in self._accounts.values()
            if a.account_type in want and not a.hidden and not a.placeholder
        ]

    def quantity_cents(self, num: int, denom: int) -> int:
        if denom == 0:
            return 0
        return round_cents(Decimal(num) / Decimal(denom))

    def summed_quantity_cents(self, pairs: list[tuple[int, int]]) -> int:
        total = sum((Decimal(n) / Decimal(d) for n, d in pairs if d), Decimal(0))
        return round_cents(total)
