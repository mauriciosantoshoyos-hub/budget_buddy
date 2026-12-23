"""Read-only GnuCash SQLite books."""

from __future__ import annotations

import os
import sqlite3
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from budgetbuddy.errors import BookError
from budgetbuddy.money import round_cents

GNUCASH_TABLES = ("accounts", "splits", "transactions", "books")


def describe_unreadability(path: str | Path | None) -> str | None:
    """The §6.1 message for a book path that can't be opened at all, or None.

    path: the configured book path (may be empty).
    Returns "No book set", "Book not found at <path>", "Can't read book: <reason>" or None.
    """
    if path is None or not str(path).strip():
        return "No book set"
    p = Path(path)
    try:
        if not p.exists():
            return f"Book not found at {p}"
    except OSError as exc:
        return f"Can't read book: {exc}"
    return None


def _is_busy(exc: sqlite3.Error) -> bool:
    """SQLITE_BUSY / SQLITE_LOCKED: GnuCash has the book open; read a copy instead (§6.1)."""
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def default_currency(accounts: list[BookAccount], root: BookAccount | None) -> str | None:
    """The book's currency (§6.1): the root account's commodity.

    accounts: the book's real (non-template) accounts.
    root: the root account, if any.
    Returns that commodity GUID; a root without one falls back to the most
    common commodity of the ordinary accounts (None if there are none), so
    the wizard, the audit and the Book account picker all agree.
    """
    if root is not None and root.commodity_guid:
        return root.commodity_guid
    counts = Counter(
        a.commodity_guid
        for a in accounts
        if a.commodity_guid and a.account_type not in ("ROOT", "STOCK", "MUTUAL", "TRADING")
    )
    return counts.most_common(1)[0][0] if counts else None


def local_date(post_date: str | None) -> str | None:
    """A book ``post_date`` (stored in UTC) as the local ``YYYY-MM-DD`` (§6.1).

    GnuCash writes ``YYYY-MM-DD HH:MM:SS`` in UTC (older books may append a
    ``+0000``-style offset, or use ``YYYYMMDDHHMMSS``); a bare date is taken
    as already local.
    """
    if not post_date:
        return None
    raw = str(post_date).strip()
    if len(raw) == 14 and raw.isdigit():
        # Older GnuCash SQL books: YYYYMMDDHHMMSS, in UTC.
        try:
            moment = datetime.strptime(raw + "+0000", "%Y%m%d%H%M%S%z")
        except ValueError:
            return None
        return moment.astimezone().strftime("%Y-%m-%d")
    if len(raw) <= 10:
        return raw[:10]
    try:
        # Parsed as UTC, then re-zoned below if the text carries its own offset.
        moment = datetime.strptime(raw[:19].replace("T", " ") + " +0000", "%Y-%m-%d %H:%M:%S %z")
    except ValueError:
        return raw[:10]
    offset = raw[19:].strip()
    tz = UTC
    if len(offset) == 5 and offset[0] in "+-" and offset[1:].isdigit():
        sign = -1 if offset[0] == "-" else 1
        tz = timezone(sign * timedelta(hours=int(offset[1:3]), minutes=int(offset[3:5])))
    return moment.replace(tzinfo=tz).astimezone().strftime("%Y-%m-%d")


def _open_sqlite(path: Path) -> sqlite3.Connection:
    try:
        # as_uri escapes #, ? and % so a book path containing them still opens.
        conn =sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise BookError(f"Can't read book: {exc}") from exc
    conn.row_factory = sqlite3.Row
    conn.create_function("local_date", 1, local_date, deterministic=True)
    try:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    except sqlite3.Error:
        conn.close()
        raise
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
        """Open ``path`` read-only; every failure is a ``BookError`` with the §6.1 message.

        path: the configured book path.
        """
        reason = describe_unreadability(path)
        if reason:
            raise BookError(reason)
        self.path = Path(path)
        try:
            with open(self.path, "rb") as fh:
                header = fh.read(64)
        except OSError as exc:  # a directory, permission denied, …
            raise BookError(f"Can't read book: {exc}") from exc
        if header.startswith(b"\x1f\x8b") or header.lstrip().startswith(b"<?xml") or b"gnc-v2" in header:
            raise BookError("This book is XML; in GnuCash use File › Save As… › sqlite3")
        if not header.startswith(b"SQLite format 3\x00"):
            raise BookError("Not a SQLite book")
        try:
            self._read(_open_sqlite(self.path))
        except sqlite3.Error as exc:
            if not _is_busy(exc):
                raise BookError(f"Can't read book: {exc}") from exc
            conn = self._temp_copy()
            try:
                self._read(conn)
            except sqlite3.Error as again:
                self.close()
                raise BookError(f"Can't read book: {again}") from again
        except OSError as exc:
            raise BookError(f"Can't read book: {exc}") from exc

    def _read(self, conn: sqlite3.Connection) -> None:
        """Take ``conn`` and load the accounts, roots and currency; ``conn`` is closed on failure."""
        self.conn = conn
        try:
            self._accounts = self._load_accounts()
            self.root_guid = self._root("root_account_guid")
            self.template_root_guid = self._root("root_template_guid")
        except Exception:
            conn.close()
            raise
        self.currency = default_currency(self.accounts(), self._accounts.get(self.root_guid or ""))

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
            while cur and cur.guid not in seen and cur.account_type != "ROOT":
                seen.add(cur.guid)
                parts.append(cur.name)
                cur = accounts.get(cur.parent_guid or "")
            acc.path = ":".join(reversed(parts))
        return accounts

    def _root(self, col: str) -> str | None:
        try:
            row = self.conn.execute(f"SELECT {col} FROM books LIMIT 1").fetchone()
        except sqlite3.Error:
            return None
        return row[0] if row else None

    def is_template(self, guid: str) -> bool:
        """True for scheduled-transaction template accounts (ignored everywhere, §6.1)."""
        root = getattr(self, "template_root_guid", None)
        if not root:
            return False
        cur = self._accounts.get(guid)
        seen: set[str] = set()
        while cur is not None and cur.guid not in seen:
            if cur.guid == root:
                return True
            seen.add(cur.guid)
            cur = self._accounts.get(cur.parent_guid or "")
        return guid == root

    def accounts(self) -> list[BookAccount]:
        """Real accounts: no template (scheduled-transaction) accounts."""
        return [a for a in self._accounts.values() if not self.is_template(a.guid)]

    def account(self, guid: str) -> BookAccount | None:
        return self._accounts.get(guid)

    def is_foreign(self, acc: BookAccount) -> bool:
        """True if ``acc`` is in a commodity other than the book's currency (§6.1)."""
        return bool(self.currency and acc.commodity_guid and acc.commodity_guid != self.currency)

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
            for a in self.accounts()
            if a.account_type in want and not a.hidden and not a.placeholder and not self.is_foreign(a)
        ]

    def step1_accounts(self) -> list[BookAccount]:
        return [
            a
            for a in self.accounts()
            if a.account_type in {"BANK", "CREDIT", "LIABILITY"}
            and not a.hidden
            and not a.placeholder
            and not self.is_foreign(a)
        ]

    def balance_on(self, guid: str, month: str) -> int:
        """Signed app cents on day 1 of ``month`` (CREDIT/LIABILITY flipped)."""
        year, mon = month.split("-")
        cutoff = f"{year}{mon}01"
        rows = self.conn.execute(
            """SELECT s.quantity_num, s.quantity_denom
               FROM splits s JOIN transactions t ON t.guid = s.tx_guid
               WHERE s.account_guid = ?
                 AND replace(local_date(t.post_date), '-', '') < ?""",
            (guid, cutoff),
        ).fetchall()
        cents = self.summed_quantity_cents([(r[0], r[1]) for r in rows])
        acc = self._accounts.get(guid)
        if acc is not None and acc.account_type in {"CREDIT", "LIABILITY"}:
            return -cents
        return cents

    def quantity_cents(self, num: int, denom: int) -> int:
        if denom == 0:
            return 0
        return round_cents(Decimal(num) / Decimal(denom))

    def summed_quantity_cents(self, pairs: list[tuple[int, int]]) -> int:
        total = sum((Decimal(n) / Decimal(d) for n, d in pairs if d), Decimal(0))
        return round_cents(total)
