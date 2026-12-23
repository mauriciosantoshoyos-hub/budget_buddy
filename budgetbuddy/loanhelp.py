"""Loan payment helpers shown in the loan Edit dialog (§4.2). No Tk, no clock."""

from __future__ import annotations

from collections.abc import Callable
from decimal import ROUND_CEILING, Decimal
from typing import TypeVar

from budgetbuddy.errors import ValidationError
from budgetbuddy.money import (
    MONEY_MAX,
    format_money,
    interest_cents,
    parse_apr,
    parse_money,
)
from budgetbuddy.months import parse_month, split_month

T = TypeVar("T")

MAX_CENTS = int(MONEY_MAX * 100)


def interest_only_floor(balance: int, apr: str) -> int:
    """Return the interest-only floor ``B × (APR / 100) / 12``, rounded half up to the cent.

    Args:
        balance: the loan balance in cents (a negative balance counts as 0).
        apr: the APR in percent, as stored (e.g. "7.5").

    Returns:
        Cents: one month's interest; a payment at or below it never pays the loan down.
    """
    return interest_cents(max(balance, 0), apr)


def months_inclusive(as_of: str, target: str) -> int:
    """Return how many monthly payments fall from ``as_of`` through ``target``, both counted.

    Args:
        as_of: the Balance as of month, ``YYYY-MM``.
        target: the Pay off by month, ``YYYY-MM``.

    Returns:
        The month count (1 when they are the same month).
    """
    ay, am = split_month(as_of)
    ty, tm = split_month(target)
    return (ty - ay) * 12 + (tm - am) + 1


def _reaches_zero(balance: int, apr: str, payment: int, n: int) -> bool:
    """Return whether paying ``payment`` a month brings ``balance`` to ≤ 0 within ``n`` months.

    Each month adds interest (half up) and then pays, capped at what is owed, as
    Projections does.
    """
    bal = balance
    for _ in range(n):
        if bal <= 0:
            return True
        bal += interest_cents(max(bal, 0), apr)
        pay = max(0, min(payment, bal))
        bal -= pay
    return bal <= 0


def payment_to_finish_by(balance: int, apr: str, as_of: str, target: str) -> int | None:
    """Return the smallest whole-cent payment that brings ``balance`` to ≤ $0 by ``target``.

    Args:
        balance: the loan balance in cents at ``as_of``.
        apr: the APR in percent, as stored.
        as_of: the Balance as of month; its payment is the first one.
        target: the Pay off by month; its payment is the last one.

    Returns:
        Cents; 0 when the balance is already ≤ 0; None when it would exceed the money
        limit (not reachable). Raises ValueError when ``target`` is before ``as_of``.
    """
    if target < as_of:
        raise ValueError("Pay off by is before Balance as of.")
    if balance <= 0:
        return 0
    n = months_inclusive(as_of, target)
    rate = Decimal(apr) / Decimal(100) / Decimal(12)
    bal = Decimal(balance)
    if rate == 0:
        guess = bal / n
    else:
        guess = bal * rate / (1 - (1 + rate) ** -n)
    guess_c = int(guess.to_integral_value(rounding=ROUND_CEILING))
    if guess_c > MAX_CENTS:
        return None
    # The closed form is close; settle the exact smallest cent with the
    # projection's own monthly loop (interest rounded half up, then cap).
    lo, hi = max(0, guess_c - 500), guess_c
    while not _reaches_zero(balance, apr, hi, n):
        lo = hi
        hi = hi * 2 + 1
        if hi > MAX_CENTS:
            if _reaches_zero(balance, apr, MAX_CENTS, n):
                hi = MAX_CENTS
                break
            return None
    if _reaches_zero(balance, apr, lo, n):
        lo = 0
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if _reaches_zero(balance, apr, mid, n):
            hi = mid
        else:
            lo = mid
    return hi


def _parsed(parse: Callable[[str], T | None], text: str) -> T | None:
    """Return ``parse`` of the stripped ``text``; None when blank or refused."""
    raw = str(text).strip()
    if not raw:
        return None
    try:
        return parse(raw)
    except (ValidationError, ValueError):
        return None


def helper_view(balance: str, apr: str, as_of: str, target: str, payment: str) -> tuple[str, str, bool, int | None]:
    """Return what the loan Edit dialog's helpers show (§4.2), from the raw field texts.

    Args:
        balance: the Balance field text.
        apr: the APR field text.
        as_of: the Balance as of field text.
        target: the Pay off by field text.
        payment: the Payment field text.

    Returns:
        ``(floor_text, finish_text, floor_warn, suggestion)``; a text is ``""`` when that
        helper is hidden. Each helper needs only its own fields (floor: balance, APR;
        finish-by: balance, APR, as-of, target); both hide when the balance is ≤ $0.
        ``floor_warn`` is True when the payment field parses and is at or below the
        floor. ``suggestion`` is the Use-this amount or None.
    """
    bal = _parsed(lambda t: parse_money(t, allow_negative=True), balance)
    rate = _parsed(parse_apr, apr)
    if bal is None or rate is None or bal <= 0:
        return "", "", False, None
    floor = interest_only_floor(bal, rate)
    pay = _parsed(parse_money, payment)
    floor_text = f"Interest-only floor: {format_money(floor)}/month"
    warn = pay is not None and pay <= floor
    start = _parsed(parse_month, as_of)
    end = _parsed(parse_month, target)
    if start is None or end is None:
        return floor_text, "", warn, None
    if end < start:
        return floor_text, f"Pay off by ({end}) is before Balance as of ({start}).", warn, None
    cents = payment_to_finish_by(bal, rate, start, end)
    if cents is None:
        return floor_text, f"Payment to finish by {end}: not reachable by the target month.", warn, None
    return floor_text, f"Payment to finish by {end}: {format_money(cents)}/month", warn, cents
