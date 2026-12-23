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
    """Validate ``YYYY-MM``. ``bounded`` applies the §4.0d year limits, which
    cover entered months only; the simulation may read past 2999-12 (§7)."""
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
    value = parse_month(value)
    return int(value[:4]), int(value[5:7])


def add_months(value: str, delta: int) -> str:
    year, month = split_month(value)
    idx = year * 12 + (month - 1) + delta
    year, month0 = divmod(idx, 12)
    if year < YEAR_MIN or year > YEAR_MAX:
        raise ValidationError("Year must be 1900–2999.")
    return f"{year:04d}-{month0 + 1:02d}"


def month_before(value: str) -> str:
    return add_months(value, -1)


def month_after(value: str) -> str:
    return add_months(value, 1)


def clamp_day(year: int, month: int, day: int) -> int:
    last = calendar.monthrange(year, month)[1]
    return min(day, last)


def last_day(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def in_range(month: str, start_month: str, end_month: str | None) -> bool:
    parse_month(month)
    parse_month(start_month)
    if end_month is not None:
        parse_month(end_month)
    if month < start_month:
        return False
    return not (end_month is not None and month > end_month)


def surrounding_months(center: str, radius: int = 12) -> list[str]:
    center = parse_month(center)
    out = []
    for delta in range(-radius, radius + 1):
        try:
            out.append(add_months(center, delta))
        except ValidationError:
            continue
    return out


def compare_months(a: str, b: str) -> int:
    parse_month(a)
    parse_month(b)
    if a < b:
        return -1
    if a > b:
        return 1
    return 0
