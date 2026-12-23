"""Integer cents. Half-up rounding. Never Python round()."""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from budgetbuddy.errors import ValidationError

CENT = Decimal("0.01")
MONEY_MAX = Decimal("999999999.99")
_MONEY_RE = re.compile(
    r"^\s*(-)?\s*\$?\s*([0-9]{1,3}(?:,[0-9]{3})*|[0-9]+)(?:\.([0-9]+))?\s*$"
)
# Plain decimal only: Decimal() alone would also take "nan", "inf", "1e1",
# signs and underscores, which either crash comparisons or store as "1E+1".
_PERCENT_RE = re.compile(r"^(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)$")


def round_cents(value: Decimal) -> int:
    quantized = value.quantize(CENT, rounding=ROUND_HALF_UP)
    return int((quantized * 100).to_integral_value(rounding=ROUND_HALF_UP))


def cents_to_decimal(cents: int) -> Decimal:
    return Decimal(cents) / 100


def format_money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    abs_cents = abs(cents)
    dollars, rem = divmod(abs_cents, 100)
    return f"{sign}${dollars:,}.{rem:02d}"


def parse_money(
    text: str,
    *,
    allow_negative: bool = False,
    allow_blank: bool = False,
) -> int | None:
    if text is None:
        raise ValidationError("Enter an amount.")
    raw = str(text).strip()
    if raw == "":
        if allow_blank:
            return None
        raise ValidationError("Enter an amount.")
    match = _MONEY_RE.fullmatch(raw)
    if not match:
        raise ValidationError("Enter a dollar amount with at most 2 decimals.")
    negative, whole, frac = match.group(1), match.group(2), match.group(3)
    if frac is not None and len(frac) > 2:
        raise ValidationError("Enter a dollar amount with at most 2 decimals.")
    if negative and not allow_negative:
        raise ValidationError("Amount cannot be negative.")
    whole = whole.replace(",", "")
    try:
        value = Decimal(whole + ("." + frac if frac is not None else ""))
    except InvalidOperation as exc:
        raise ValidationError("Enter a dollar amount with at most 2 decimals.") from exc
    if negative:
        value = -value
    if abs(value) > MONEY_MAX:
        raise ValidationError("Amount must be at most $999,999,999.99.")
    return round_cents(value)


def _plain_decimal(raw: str, message: str) -> Decimal:
    """Parse a non-negative plain decimal (digits and one optional point).

    raw: the text, already stripped of spaces and a trailing ``%``.
    message: the ValidationError text used when ``raw`` is not such a number.
    Returns the finite Decimal value.
    """
    if not _PERCENT_RE.fullmatch(raw):
        raise ValidationError(message)
    try:
        return Decimal(raw)
    except InvalidOperation as exc:
        raise ValidationError(message) from exc


def parse_apr(text: str) -> str:
    raw = str(text).strip()
    if raw.endswith("%"):
        raw = raw[:-1].strip()
    value = _plain_decimal(raw, "APR must be 0–100% with at most 3 decimals.")
    if value < 0 or value > 100:
        raise ValidationError("APR must be 0–100% with at most 3 decimals.")
    exp = value.as_tuple().exponent
    if not isinstance(exp, int) or exp < -3:
        raise ValidationError("APR must be 0–100% with at most 3 decimals.")
    return format(value)


def parse_pct(text: str, *, max_decimals: int = 2) -> str:
    raw = str(text).strip()
    if raw.endswith("%"):
        raw = raw[:-1].strip()
    value = _plain_decimal(raw, "Percent must be 0–100 with at most 2 decimals.")
    if value < 0 or value > 100:
        raise ValidationError("Percent must be 0–100 with at most 2 decimals.")
    exp = value.as_tuple().exponent
    if not isinstance(exp, int) or exp < -max_decimals:
        raise ValidationError("Percent must be 0–100 with at most 2 decimals.")
    return format(value)


def interest_cents(balance_cents: int, apr_percent: str) -> int:
    if balance_cents <= 0:
        return 0
    apr = Decimal(apr_percent) / Decimal(100)
    monthly = (Decimal(balance_cents) / 100) * (apr / Decimal(12))
    return round_cents(monthly)
