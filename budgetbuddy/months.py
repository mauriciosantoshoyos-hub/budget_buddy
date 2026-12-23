"""YYYY-MM months. Never uses the clock."""

from __future__ import annotations

import calendar
import re

from budgetbuddy.errors import ValidationError

MONTH_RE = re.compile(r"^([0-9]{4})-([0-9]{2})$")  # [0-9], not \d: \d also matches non-ASCII digits
YEAR_MIN = 1900
YEAR_MAX = 2999
FIRST_MONTH = f"{YEAR_MIN:04d}-01"
LAST_MONTH = f"{YEAR_MAX:04d}-12"


def parse_month(value: str, *, bounded: bool = True) -> str:
    """Validate a ``YYYY-MM`` month.

    Args:
        value: the month text.
        bounded: apply the §4.0d year limits (1900–2999), which cover entered months
            only; the simulation may read past 2999-12 (§7).

    Returns:
        ``value`` unchanged. Raises ValidationError when it is not a valid month.
    """
    if not isinstance(value, str) or not MONTH_RE.fullmatch(value):
        raise ValidationError("Month must be YYYY-MM.")
    year = int(value[:4])
    month = int(value[5:7])
    if month < 1 or month > 12:
        raise ValidationError("Month must be YYYY-MM.")
    if bounded and (year < YEAR_MIN or year > YEAR_MAX):
        raise ValidationError("Year must be 1900–2999.")
    return value


def split_month(value: str) -> tuple[int, int]:
    """Return a valid, in-limits ``YYYY-MM`` month as (year, month number)."""
    value = parse_month(value)
    return int(value[:4]), int(value[5:7])


def add_months(value: str, delta: int) -> str:
    """Return the month ``delta`` months after ``value`` (before it when negative).

    Args:
        value: the starting month, ``YYYY-MM``.
        delta: how many months to move.

    Returns:
        The new month. Raises ValidationError when it falls outside 1900–2999.
    """
    year, month = split_month(value)
    idx = year * 12 + (month - 1) + delta
    year, month0 = divmod(idx, 12)
    if year < YEAR_MIN or year > YEAR_MAX:
        raise ValidationError("Year must be 1900–2999.")
    return f"{year:04d}-{month0 + 1:02d}"


def month_before(value: str) -> str:
    """Return the month before ``value``."""
    return add_months(value, -1)


def month_after(value: str) -> str:
    """Return the month after ``value``."""
    return add_months(value, 1)


def clamp_day(year: int, month: int, day: int) -> int:
    """Return ``day``, or the month's last day when the month is shorter (31 -> 28 in Feb)."""
    last = calendar.monthrange(year, month)[1]
    return min(day, last)


def last_day(year: int, month: int) -> int:
    """Return the number of days in the month (leap years counted)."""
    return calendar.monthrange(year, month)[1]


def in_range(month: str, start_month: str, end_month: str | None) -> bool:
    """Return whether ``month`` lies from ``start_month`` through ``end_month`` (open when None).

    Raises ValidationError when any month is not a valid, in-limits month.
    """
    parse_month(month)
    parse_month(start_month)
    if end_month is not None:
        parse_month(end_month)
    if month < start_month:
        return False
    return not (end_month is not None and month > end_month)


def surrounding_months(center: str, radius: int = 12) -> list[str]:
    """Return the months from ``radius`` before ``center`` to ``radius`` after, oldest first.

    Months outside 1900–2999 are left out.
    """
    center = parse_month(center)
    out = []
    for delta in range(-radius, radius + 1):
        try:
            out.append(add_months(center, delta))
        except ValidationError:
            continue
    return out


def compare_months(a: str, b: str) -> int:
    """Return -1, 0 or 1 as month ``a`` is before, the same as or after ``b``."""
    parse_month(a)
    parse_month(b)
    if a < b:
        return -1
    if a > b:
        return 1
    return 0
