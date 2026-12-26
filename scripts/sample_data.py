#!/usr/bin/env python3
"""Fill a database with made-up sample data (for screenshots and trying the app).

Every name and number here is invented. Run it with the XDG variables
pointing at a scratch folder so it never touches your real database::

    XDG_DATA_HOME=/tmp/bb/data XDG_CONFIG_HOME=/tmp/bb/config \\
    XDG_STATE_HOME=/tmp/bb/state python3 scripts/sample_data.py
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from budgetbuddy.db import create_new_db
from budgetbuddy.model import Store

MONTH = "2026-12"


def fill(store: Store, month: str = MONTH) -> None:
    """Add a small, believable made-up household budget starting in ``month``."""
    t = {x.name: x.id for x in store.types()}

    def add(type_name: str, name: str, **fields: object) -> int:
        return store.add_entity({"type_id": t[type_name], "name": name, "start_month": month, **fields}).id

    bank = add("Checking Account", "Main Bank", balance=420000, balance_as_of=month)
    visa = add("Credit Card", "Visa", balance=184050, balance_as_of=month, apr="22.9", due_day=12,
               pay_from=bank, amount=25000, card_limit=500000)
    store_card = add("Credit Card", "Store Card", balance=61200, balance_as_of=month, apr="26.5", due_day=20,
                     pay_from=bank, amount=8000, card_limit=150000)
    add("Loan", "Car Loan", balance=1240000, balance_as_of=month, apr="6.4", due_day=8, pay_from=bank,
        amount=34500)
    add("Loan", "Student Loan", balance=1890000, balance_as_of=month, apr="4.9", due_day=22, pay_from=bank,
        amount=21000)
    for name, amount, day, cat in (("Rent", 145000, 1, "Housing"), ("Groceries", 52000, 1, "Food"),
                                   ("Car Insurance", 11200, 4, "Transportation"), ("Internet", 6000, 5, "Utilities"),
                                   ("Power", 11840, 15, "Utilities"), ("Water", 4275, 24, "Utilities")):
        add("Monthly Expense", name, amount=amount, due_day=day, pay_from=bank, category=cat)
    for name, amount, day, cat, card in (("Gym", 2900, 3, "Health", store_card), ("Streaming", 1599, 9, "Media", visa),
                                         ("Phone", 3500, 18, "Utilities", visa)):
        add("Monthly Expense", name, amount=amount, due_day=day, pay_from=card, category=cat)
    add("Monthly Income", "Paycheck (1st)", amount=247500, deposit_day=1, deposit_to=bank)
    add("Monthly Income", "Paycheck (15th)", amount=247500, deposit_day=15, deposit_to=bank)
    paid = ("Rent", "Groceries", "Car Insurance", "Internet", "Visa", "Car Loan")
    for e in store.entities():
        if e.name in paid:
            store.toggle_paid(e.id, month)
    rent = next(e for e in store.entities() if e.name == "Rent")
    store.save_notes(rent.id, month, "Paid online, confirmation 0000-SAMPLE", "Landlord portal")


def main() -> int:
    conn: sqlite3.Connection = create_new_db()
    fill(Store(conn))
    conn.close()
    print(f"Sample data written; open the app on {MONTH}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
