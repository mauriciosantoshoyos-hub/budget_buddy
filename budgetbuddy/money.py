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
    """Return ``value`` dollars as whole cents, rounded half up (half away from zero).

    Args:
        value: an amount in dollars.

    Returns:
        Cents, e.g. 0.005 -> 1 and -0.005 -> -1.
    """
    quantized = value.quantize(CENT, rounding=ROUND_HALF_UP)
    return int((quantized * 100).to_integral_value(rounding=ROUND_HALF_UP))


def cents_to_decimal(cents: int) -> Decimal:
    """Return ``cents`` as an exact Decimal number of dollars."""
    return Decimal(cents) / 100


def format_money(cents: int) -> str:
    """Return ``cents`` as shown everywhere in the app, e.g. ``-$1,234.50``."""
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
    """Parse a typed dollar amount into cents (§4.0d).

    Args:
        text: what was typed: an optional ``-`` and ``$``, digits with optional
            thousands commas, and at most 2 decimals.
        allow_negative: accept a leading ``-`` (balances); otherwise it is refused.
        allow_blank: return None for blank text instead of refusing it.

    Returns:
        Cents (exact: no rounding happens at 2 decimals), or None for allowed blank
        text. Raises ValidationError with the user-facing message when refused.
    """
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
    """Validate a typed APR: 0–100 with at most 3 decimals, an optional trailing ``%``.

    Args:
        text: what was typed.

    Returns:
        The number as stored, e.g. "7.5". Raises ValidationError when refused.
    """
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
    """Validate a typed percent (e.g. a match tolerance): 0–100, an optional trailing ``%``.

    Args:
        text: what was typed.
        max_decimals: the most decimals accepted.

    Returns:
        The number as stored. Raises ValidationError when refused.
    """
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
    """Return one month's interest on a balance: ``B × (APR / 100) / 12``, half up to the cent.

    Args:
        balance_cents: the balance owed, in cents; ≤ 0 owes no interest.
        apr_percent: the APR in percent, as stored (e.g. "21.37").

    Returns:
        Cents of interest for the month.
    """
    if balance_cents <= 0:
        return 0
    apr = Decimal(apr_percent) / Decimal(100)
    monthly = (Decimal(balance_cents) / 100) * (apr / Decimal(12))
    return round_cents(monthly)
