"""Loan payment helpers shown in the loan Edit dialog (§4.2). No Tk, no clock."""

from __future__ import annotations

from decimal import ROUND_CEILING, Decimal

from budgetbuddy.money import MONEY_MAX, interest_cents
from budgetbuddy.months import split_month

MAX_CENTS = int(MONEY_MAX * 100)


def interest_only_floor(balance: int, apr: str) -> int:
    """``B × (APR / 100) / 12`` rounded half up to the cent."""
    return interest_cents(max(balance, 0), apr)


def months_inclusive(as_of: str, target: str) -> int:
    ay, am = split_month(as_of)
    ty, tm = split_month(target)
    return (ty - ay) * 12 + (tm - am) + 1


def _reaches_zero(balance: int, apr: str, payment: int, n: int) -> bool:
    bal = balance
    for _ in range(n):
        if bal <= 0:
            return True
        bal += interest_cents(max(bal, 0), apr)
        pay = max(0, min(payment, bal))
        bal -= pay
    return bal <= 0


def payment_to_finish_by(balance: int, apr: str, as_of: str, target: str) -> int | None:
    """Smallest whole-cent payment that brings ``balance`` to ≤ $0 by ``target``.

    Returns ``None`` when it would exceed the money limit (not reachable).
    Raises ``ValueError`` when ``target`` is before ``as_of``.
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
