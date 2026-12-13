#!/usr/bin/env python3
"""Opt-in live check against a GnuCash SQLite book. Not part of unittest."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from budgetbuddy.errors import BookError
from budgetbuddy.gnucash import Book

DEFAULT = ROOT / "References" / "2026_Ledger.gnucash"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read a GnuCash book (read-only).")
    parser.add_argument(
        "path",
        nargs="?",
        default=os_env_or_default(),
        help="Path to a SQLite GnuCash book",
    )
    args = parser.parse_args(argv)
    path = Path(args.path)
    try:
        book = Book(path)
    except BookError as exc:
        print(exc)
        return 1
    try:
        accounts = book.accounts()
        print(f"book {path}")
        print(f"accounts {len(accounts)}")
        types = {}
        for a in accounts:
            types[a.account_type] = types.get(a.account_type, 0) + 1
        for k in sorted(types):
            print(f"  {k} {types[k]}")
        return 0
    finally:
        book.close()


def os_env_or_default() -> str:
    import os

    return os.environ.get("BUDGETBUDDY_BOOK", str(DEFAULT))


if __name__ == "__main__":
    raise SystemExit(main())
