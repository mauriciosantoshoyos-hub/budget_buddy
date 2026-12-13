"""Read-only GnuCash access. Implemented in the GnuCash milestone."""

from __future__ import annotations

from pathlib import Path

from budgetbuddy.errors import BookError


def describe_unreadability(path: str | Path | None) -> str | None:
    if not path:
        return "No book path set."
    p = Path(path)
    if not p.exists():
        return "Book file is missing."
    return None


class Book:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        reason = describe_unreadability(self.path)
        if reason:
            raise BookError(reason)

    def close(self) -> None:
        return None
