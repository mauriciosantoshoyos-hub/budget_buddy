"""Read-only GnuCash SQLite books.

Shell: :class:`Book` opens a book and :func:`load_book_data` reads the
transactions of a date window into a frozen :class:`BookData`. Everything else
here is pure: it works from a :class:`BookChart` (the accounts) or a
:class:`BookData` and never touches the file, so the audit, detection and
wizard calculations can run on hand-built data (spec §1.1, §9).
"""

from __future__ import annotations

import dataclasses
import os
import sqlite3
import tempfile
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType

from budgetbuddy.errors import BookError
from budgetbuddy.money import round_cents

GNUCASH_TABLES = ("accounts", "splits", "transactions", "books")
DEBT_TYPES = ("CREDIT", "LIABILITY")
_ELIGIBLE = {
    "checking": frozenset({"BANK"}),
    "loan": frozenset(DEBT_TYPES),
    "card": frozenset(DEBT_TYPES),
    "expense": frozenset({"EXPENSE"}),
    "income": frozenset({"INCOME"}),
}


def describe_unreadability(path: str | Path | None) -> str | None:
    """The §6.1 message for a book path that can't be opened at all, or None.

    Args:
        path: the configured book path (may be empty).

    Returns:
        "No book set", "Book not found at <path>", "Can't read book: <reason>" or None.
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


@dataclass(frozen=True, slots=True)
class BookAccount:
    """One row of the book's ``accounts`` table, with its full colon path."""

    guid: str
    name: str
    account_type: str
    parent_guid: str | None
    hidden: bool
    placeholder: bool
    commodity_guid: str | None
    path: str = ""


@dataclass(frozen=True, slots=True)
class BookChart:
    """The book's accounts, frozen (no transactions).

    accounts: every account by GUID, scheduled-transaction template ones included.
    root_guid: the root account's GUID, if the book names one.
    template_root_guid: the template root's GUID, if the book names one.
    currency: the book's currency commodity GUID (§6.1), see :func:`default_currency`.
    """

    accounts: Mapping[str, BookAccount] = field(default_factory=lambda: MappingProxyType({}))
    root_guid: str | None = None
    template_root_guid: str | None = None
    currency: str | None = None


@dataclass(frozen=True, slots=True)
class BookSplit:
    """One split of a book transaction; the quantity is exact (num / denom)."""

    guid: str
    account_guid: str
    quantity_num: int
    quantity_denom: int


@dataclass(frozen=True, slots=True)
class BookTx:
    """One book transaction with all of its splits (none left out).

    post_date: the posting day as the local ``YYYY-MM-DD`` (§6.1), None if unreadable.
    stamp: ``post_date`` as the book stores it, so lists can be ordered the
        way the book orders them (same day, earlier time first).
    enter_date: when it was entered, as stored ("" if blank).
    description: the description, as stored ("" if blank).
    """

    guid: str
    post_date: str | None
    stamp: str | None
    enter_date: str
    description: str
    splits: tuple[BookSplit, ...]


@dataclass(frozen=True, slots=True)
class BookProblem:
    """A book transaction the app can't read correctly (shown as a Book error, §6.4).

    tx_guid: the transaction's GUID.
    description: its description (payee), as stored.
    post_date: its stored post date text, as stored ("" when blank).
    reason: what's wrong, in plain words.
    """

    tx_guid: str
    description: str
    post_date: str
    reason: str


@dataclass(frozen=True)
class BookData:
    """A read-only snapshot of a book for one date window.

    chart: the accounts.
    first_month, last_month: the window (``YYYY-MM``); ``transactions`` holds every
        transaction posted on a local day from ``first_month``-01 through the end
        of ``last_month``.
    transactions: those transactions, in the book's own read order.
    opening: account GUID -> exact sum of its split quantities posted before the window.
    active: GUIDs of accounts with at least one non-zero split anywhere in the book.
    problems: transactions anywhere in the book that can't be read correctly (a
        split with no amount, or a date that can't be read). Their unreadable parts
        count as $0 / outside the window, so the audit shows them instead (§6.4).
    """

    chart: BookChart
    first_month: str
    last_month: str
    transactions: tuple[BookTx, ...] = ()
    opening: Mapping[str, Decimal] = field(default_factory=lambda: MappingProxyType({}))
    active: frozenset[str] = frozenset()
    problems: tuple[BookProblem, ...] = ()


def split_problem(num: int | None, denom: int | None) -> str | None:
    """Return what's wrong with a split's stored amount ``num / denom``, or None if it reads.

    Args:
        num: the stored quantity numerator (None when blank).
        denom: the stored quantity denominator (None when blank).

    Returns:
        "a split has no amount" for a blank part, "a split's amount can't be read"
        for a zero denominator under a non-zero numerator, else None.
    """
    if num is None or denom is None:
        return "a split has no amount"
    if denom == 0 and num != 0:
        return "a split's amount can't be read"
    return None


def date_problem(local_day: str | None) -> str | None:
    """Return what's wrong with a transaction's date as read, or None when it's a real day.

    Args:
        local_day: the post date as :func:`local_date` read it (None when blank).

    Returns:
        "its date can't be read" unless ``local_day`` is a valid ``YYYY-MM-DD``.
    """
    if local_day is None:
        return "its date can't be read"
    try:
        date.fromisoformat(local_day)
    except ValueError:
        return "its date can't be read"
    return None


def default_currency(accounts: Iterable[BookAccount], root: BookAccount | None) -> str | None:
    """The book's currency (§6.1): the root account's commodity.

    Args:
        accounts: the book's real (non-template) accounts.
        root: the root account, if any.

    Returns:
        That commodity GUID; a root without one falls back to the most common
        commodity of the ordinary accounts (None if there are none), so the
        wizard, the audit and the Book account picker all agree.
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

    Reads the computer's time zone, so it belongs to the shell's book read.

    Args:
        post_date: the stored text. GnuCash writes ``YYYY-MM-DD HH:MM:SS`` in
            UTC (older books may append a ``+0000``-style offset, or use
            ``YYYYMMDDHHMMSS``); a bare date is taken as already local.

    Returns:
        The local day, or None for a blank value.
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
    tz: timezone = UTC
    if len(offset) == 5 and offset[0] in "+-" and offset[1:].isdigit():
        sign = -1 if offset[0] == "-" else 1
        tz = timezone(sign * timedelta(hours=int(offset[1:3]), minutes=int(offset[3:5])))
    return moment.replace(tzinfo=tz).astimezone().strftime("%Y-%m-%d")


# -- pure helpers on the accounts ---------------------------------------------


def account_paths(accounts: Mapping[str, BookAccount]) -> dict[str, BookAccount]:
    """Return copies of ``accounts`` with ``path`` set to the colon path below the root.

    Args:
        accounts: every account by GUID, ``path`` not yet set.

    Returns:
        New accounts by GUID; a loop in the parent links stops the path there.
    """

    def path_of(acc: BookAccount) -> str:
        parts: list[str] = []
        seen: set[str] = set()
        cur: BookAccount | None = acc
        while cur is not None and cur.guid not in seen and cur.account_type != "ROOT":
            seen.add(cur.guid)
            parts.append(cur.name)
            cur = accounts.get(cur.parent_guid or "")
        return ":".join(reversed(parts))

    return {guid: dataclasses.replace(acc, path=path_of(acc)) for guid, acc in accounts.items()}


def is_template(chart: BookChart, guid: str) -> bool:
    """True for scheduled-transaction template accounts (ignored everywhere, §6.1).

    Args:
        chart: the book's accounts.
        guid: the account asked about (it need not exist).

    Returns:
        Whether ``guid`` is the template root or below it.
    """
    root = chart.template_root_guid
    if not root:
        return False
    cur = chart.accounts.get(guid)
    seen: set[str] = set()
    while cur is not None and cur.guid not in seen:
        if cur.guid == root:
            return True
        seen.add(cur.guid)
        cur = chart.accounts.get(cur.parent_guid or "")
    return guid == root


def real_accounts(chart: BookChart) -> tuple[BookAccount, ...]:
    """The book's real accounts: no template (scheduled-transaction) accounts, in book order."""
    return tuple(a for a in chart.accounts.values() if not is_template(chart, a.guid))


def is_foreign(chart: BookChart, acc: BookAccount) -> bool:
    """True if ``acc`` is in a commodity other than the book's currency (§6.1)."""
    return bool(chart.currency and acc.commodity_guid and acc.commodity_guid != chart.currency)


def _usable(chart: BookChart, acc: BookAccount, types: frozenset[str]) -> bool:
    return acc.account_type in types and not acc.hidden and not acc.placeholder and not is_foreign(chart, acc)


def eligible(chart: BookChart, kind: str) -> tuple[BookAccount, ...]:
    """Book accounts an entity of ``kind`` may link to (§5.2): right type, shown, own currency."""
    return tuple(a for a in real_accounts(chart) if _usable(chart, a, _ELIGIBLE[kind]))


def step1_accounts(chart: BookChart) -> tuple[BookAccount, ...]:
    """Accounts the wizard's step 1 offers (§6.2): usable BANK, CREDIT and LIABILITY accounts."""
    return tuple(a for a in real_accounts(chart) if _usable(chart, a, frozenset({"BANK", *DEBT_TYPES})))


# -- pure helpers on amounts ---------------------------------------------------


def quantity_cents(num: int, denom: int) -> int:
    """One quantity ``num / denom`` in cents, rounded half up; 0 when ``denom`` is 0."""
    if denom == 0:
        return 0
    return round_cents(Decimal(num) / Decimal(denom))


def summed_quantity_cents(pairs: Iterable[tuple[int, int]]) -> int:
    """The sum of ``(num, denom)`` quantities in cents, rounded once at the end (§4.0b)."""
    return round_cents(_exact_sum(pairs))


def _exact_sum(pairs: Iterable[tuple[int, int]]) -> Decimal:
    return sum((Decimal(n) / Decimal(d) for n, d in pairs if d), Decimal(0))


def split_cents(split: BookSplit) -> int:
    """``split``'s signed quantity in cents (book sign, before any flip)."""
    return quantity_cents(split.quantity_num, split.quantity_denom)


def splits_cents(splits: Iterable[BookSplit]) -> int:
    """The summed signed quantity of ``splits`` in cents, rounded once."""
    return summed_quantity_cents((s.quantity_num, s.quantity_denom) for s in splits)


def app_sign(chart: BookChart, guid: str, cents: int) -> int:
    """Book cents as app cents: CREDIT / LIABILITY balances are flipped so a debt reads positive."""
    acc = chart.accounts.get(guid)
    return -cents if acc is not None and acc.account_type in DEBT_TYPES else cents


def day_key(post_date: str | None) -> str | None:
    """A local ``YYYY-MM-DD`` as ``YYYYMMDD`` for window tests (None stays None)."""
    return None if post_date is None else post_date.replace("-", "")


def in_days(tx: BookTx, first_day: str, last_day: str) -> bool:
    """True if ``tx`` is posted from ``first_day`` through ``last_day`` (``YYYYMMDD`` text compare, as the book read does)."""
    key = day_key(tx.post_date)
    return key is not None and first_day <= key <= last_day


def month_day1(month: str) -> str:
    """``YYYY-MM`` as the ``YYYYMMDD`` of its first day."""
    return month.replace("-", "") + "01"


def balance_on(data: BookData, guid: str, month: str) -> int | None:
    """Signed app cents of book account ``guid`` on day 1 of ``month`` (§6.0).

    Args:
        data: the book snapshot; its window must reach from ``month`` back to
            its first month (or ``month`` may be the month just after the window).
        guid: the book account.
        month: the month whose day 1 is asked about, ``YYYY-MM``.

    Returns:
        The balance (transactions dated before day 1, CREDIT / LIABILITY
        flipped), or None when the snapshot's window doesn't cover ``month``.
    """
    if not data.first_month <= month <= _next_month(data.last_month):
        return None
    cutoff = month_day1(month)
    total = data.opening.get(guid, Decimal(0)) + _exact_sum(
        (s.quantity_num, s.quantity_denom)
        for tx in data.transactions
        if (key := day_key(tx.post_date)) is not None and key < cutoff
        for s in tx.splits
        if s.account_guid == guid
    )
    return app_sign(data.chart, guid, round_cents(total))


def _next_month(month: str) -> str:
    year, mon = int(month[:4]), int(month[5:7])
    return f"{year + mon // 12:04d}-{mon % 12 + 1:02d}"


# -- shell ---------------------------------------------------------------------


def _open_sqlite(path: Path) -> sqlite3.Connection:
    try:
        # as_uri escapes #, ? and % so a book path containing them still opens.
        conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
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


class Book:
    """An open, read-only GnuCash SQLite book (shell)."""

    conn: sqlite3.Connection
    chart: BookChart

    def __init__(self, path: str | Path) -> None:
        """Open ``path`` read-only; every failure is a ``BookError`` with the §6.1 message.

        Args:
            path: the configured book path.
        """
        reason = describe_unreadability(path)
        if reason:
            raise BookError(reason)
        self.path = Path(path)
        self._tmp: Path | None = None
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

    @property
    def root_guid(self) -> str | None:
        return self.chart.root_guid

    @property
    def template_root_guid(self) -> str | None:
        return self.chart.template_root_guid

    @property
    def currency(self) -> str | None:
        return self.chart.currency

    def _read(self, conn: sqlite3.Connection) -> None:
        """Take ``conn`` and load the accounts, roots and currency; ``conn`` is closed on failure."""
        self.conn = conn
        try:
            accounts = account_paths(self._load_accounts())
            root = self._root("root_account_guid")
            template_root = self._root("root_template_guid")
        except Exception:
            conn.close()
            raise
        bare = BookChart(MappingProxyType(accounts), root, template_root, None)
        currency = default_currency(real_accounts(bare), accounts.get(root or ""))
        self.chart = BookChart(MappingProxyType(accounts), root, template_root, currency)

    def _temp_copy(self) -> sqlite3.Connection:
        fd, name = tempfile.mkstemp(prefix="budgetbuddy-book-")
        os.close(fd)
        tmp = Path(name)
        try:
            src = sqlite3.connect(self.path)
            try:
                dest = sqlite3.connect(tmp)
                try:
                    src.backup(dest)
                finally:
                    dest.close()  # closed before any unlink: Windows can't delete an open file
            finally:
                src.close()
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
            if self._tmp:
                Path(self._tmp).unlink(missing_ok=True)

    def _load_accounts(self) -> dict[str, BookAccount]:
        rows = self.conn.execute(
            """SELECT guid, name, account_type, parent_guid, hidden, placeholder, commodity_guid
               FROM accounts"""
        ).fetchall()
        return {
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

    def _root(self, col: str) -> str | None:
        try:
            row = self.conn.execute(f"SELECT {col} FROM books LIMIT 1").fetchone()
        except sqlite3.Error:
            return None
        return row[0] if row else None

    def is_template(self, guid: str) -> bool:
        """True for scheduled-transaction template accounts (ignored everywhere, §6.1)."""
        return is_template(self.chart, guid)

    def accounts(self) -> list[BookAccount]:
        """Real accounts: no template (scheduled-transaction) accounts."""
        return list(real_accounts(self.chart))

    def account(self, guid: str) -> BookAccount | None:
        return self.chart.accounts.get(guid)

    def is_foreign(self, acc: BookAccount) -> bool:
        """True if ``acc`` is in a commodity other than the book's currency (§6.1)."""
        return is_foreign(self.chart, acc)

    def eligible(self, kind: str) -> list[BookAccount]:
        return list(eligible(self.chart, kind))

    def step1_accounts(self) -> list[BookAccount]:
        return list(step1_accounts(self.chart))

    def balance_on(self, guid: str, month: str) -> int:
        """Signed app cents on day 1 of ``month`` (CREDIT/LIABILITY flipped)."""
        rows = self.conn.execute(
            """SELECT s.quantity_num, s.quantity_denom
               FROM splits s JOIN transactions t ON t.guid = s.tx_guid
               WHERE s.account_guid = ?
                 AND replace(local_date(t.post_date), '-', '') < ?""",
            (guid, month_day1(month)),
        ).fetchall()
        return app_sign(self.chart, guid, summed_quantity_cents((r[0], r[1]) for r in rows))

    def quantity_cents(self, num: int, denom: int) -> int:
        return quantity_cents(num, denom)

    def summed_quantity_cents(self, pairs: Sequence[tuple[int, int]]) -> int:
        return summed_quantity_cents(pairs)


def load_book_data(book: Book, first_month: str, last_month: str) -> BookData:
    """Read the transactions of a window into a :class:`BookData` (shell).

    Args:
        book: the open book.
        first_month: the window's first month, ``YYYY-MM``.
        last_month: the window's last month, ``YYYY-MM``.

    Returns:
        The frozen snapshot: every transaction posted (local day) from
        ``first_month``-01 through the end of ``last_month`` with all of its
        splits, each account's quantity before the window, and the accounts
        that have any non-zero split.
    """
    first_day, last_day = month_day1(first_month), last_month.replace("-", "") + "31"
    # No ORDER BY: transactions keep the book's own read order, which the
    # detection lists have always shown.
    rows = book.conn.execute(
        """SELECT t.guid AS tx, t.post_date AS stamp, local_date(t.post_date) AS post_date,
                  t.enter_date, t.description, s.guid AS split_guid, s.account_guid,
                  s.quantity_num, s.quantity_denom
           FROM transactions t JOIN splits s ON s.tx_guid = t.guid
           WHERE replace(local_date(t.post_date), '-', '') BETWEEN ? AND ?""",
        (first_day, last_day),
    ).fetchall()
    heads: dict[str, sqlite3.Row] = {}
    splits: dict[str, list[BookSplit]] = {}
    for r in rows:
        heads.setdefault(r["tx"], r)
        splits.setdefault(r["tx"], []).append(
            BookSplit(r["split_guid"], r["account_guid"], int(r["quantity_num"] or 0), int(r["quantity_denom"] or 0))
        )
    txs = tuple(
        BookTx(
            guid=tx,
            post_date=h["post_date"],
            stamp=None if h["stamp"] is None else str(h["stamp"]),
            enter_date=str(h["enter_date"] or ""),
            description=str(h["description"] or ""),
            splits=tuple(splits[tx]),
        )
        for tx, h in heads.items()
    )
    before: dict[str, list[tuple[int, int]]] = {}
    for r in book.conn.execute(
        """SELECT s.account_guid, s.quantity_num, s.quantity_denom
           FROM splits s JOIN transactions t ON t.guid = s.tx_guid
           WHERE replace(local_date(t.post_date), '-', '') < ?""",
        (first_day,),
    ):
        before.setdefault(r[0], []).append((int(r[1] or 0), int(r[2] or 0)))
    active = frozenset(
        r[0] for r in book.conn.execute("SELECT DISTINCT account_guid FROM splits WHERE quantity_num != 0")
    )
    return BookData(
        chart=book.chart,
        first_month=first_month,
        last_month=last_month,
        transactions=txs,
        opening=MappingProxyType({guid: _exact_sum(pairs) for guid, pairs in before.items()}),
        active=active,
        problems=read_problems(book),
    )


def read_problems(book: Book) -> tuple[BookProblem, ...]:
    """Read every transaction in the book that can't be read correctly (shell).

    Args:
        book: the open book.

    Returns:
        One problem per broken transaction (template transactions left out), the
        first reason found, ordered by description then GUID.
    """
    reasons: dict[str, tuple[str, str, str]] = {}
    for r in book.conn.execute(
        """SELECT t.guid, t.description, t.post_date, s.account_guid, s.quantity_num, s.quantity_denom
           FROM transactions t JOIN splits s ON s.tx_guid = t.guid"""
    ):
        if r[0] in reasons or is_template(book.chart, r[3]):
            continue
        why = date_problem(local_date(r[2])) or split_problem(r[4], r[5])
        if why is not None:
            reasons[r[0]] = (str(r[1] or ""), str(r[2] or ""), why)
    return tuple(
        BookProblem(guid, desc, stamp, why)
        for guid, (desc, stamp, why) in sorted(reasons.items(), key=lambda kv: (kv[1][0].casefold(), kv[0]))
    )
