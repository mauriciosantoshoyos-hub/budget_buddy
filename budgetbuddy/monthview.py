"""Month tab rows and totals. No Tk."""

from __future__ import annotations

from dataclasses import dataclass

from budgetbuddy.errors import ValidationError
from budgetbuddy.model import Entity, Store
from budgetbuddy.money import format_money

SECTIONS = (
    "checking",
    "spent_from_checking",
    "credit_cards",
    "loans",
    "charged_to_cards",
    "income",
)

SECTION_TITLES = {
    "checking": "Checking",
    "spent_from_checking": "Spent from Checking",
    "credit_cards": "Credit Cards",
    "loans": "Loans",
    "charged_to_cards": "Charged to Cards",
    "income": "Income",
}


def is_bill(entity: Entity) -> bool:
    if entity.kind in ("loan", "card"):
        return True
    if entity.kind == "expense" and entity.pay_from is not None:
        pay = entity.extra.get("pay_from_kind")
        return pay == "checking"
    return False


def is_card_charge(entity: Entity) -> bool:
    return entity.kind == "expense" and entity.extra.get("pay_from_kind") == "card"


def nearest_month_with_items(store: Store, month: str) -> str | None:
    """When no item is in range in `month`, the closest month that has one (None otherwise)."""
    entities = store.entities()
    if not entities or any(e.is_in_range(month) for e in entities):
        return None
    later = [e.start_month for e in entities if e.start_month > month]
    earlier = [e.end_month for e in entities if e.end_month and e.end_month < month]
    after = min(later) if later else None
    before = max(earlier) if earlier else None
    if after is None or before is None:
        return after or before

    def distance(m: str) -> int:
        (ya, ma), (yb, mb) = (int(x) for x in m.split("-")), (int(x) for x in month.split("-"))
        return abs((ya - yb) * 12 + ma - mb)

    return after if distance(after) <= distance(before) else before


def attach_kinds(store: Store, entity: Entity) -> Entity:
    if entity.pay_from is not None and "pay_from_kind" not in entity.extra:
        entity.extra["pay_from_kind"] = _kind_of(store, entity.pay_from)
    if entity.deposit_to is not None and "deposit_to_kind" not in entity.extra:
        entity.extra["deposit_to_kind"] = _kind_of(store, entity.deposit_to)
    return entity


def section_key(entity: Entity, store: Store | None = None) -> str | None:
    if store is not None:
        attach_kinds(store, entity)
    kind = entity.kind
    if kind == "checking":
        return "checking"
    if kind == "card":
        return "credit_cards"
    if kind == "loan":
        return "loans"
    if kind == "income":
        return "income"
    if kind == "expense":
        if is_card_charge(entity):
            return "charged_to_cards"
        return "spent_from_checking"
    return None


@dataclass
class MonthRow:
    entity: Entity
    section: str
    amount_cents: int | None
    auto_cents: int | None
    status: str
    detail: str
    pay_label: str
    day: int | None
    notes_glyph: str
    overlap: bool
    overlap_with: tuple[str, ...] = ()


def _kind_of(store: Store, entity_id: int | None) -> str | None:
    if entity_id is None:
        return None
    try:
        return store.entity(entity_id).kind
    except ValidationError:
        return None


def _name_of(store: Store, entity_id: int | None) -> str:
    if entity_id is None:
        return ""
    try:
        return store.entity(entity_id).name
    except ValidationError:
        return ""


def card_charges_total(store: Store, card_id: int, month: str) -> int:
    total = 0
    for ent in store.entities():
        if not ent.is_shown(month):
            continue
        if ent.kind != "expense":
            continue
        if ent.pay_from == card_id:
            amt = store.amount_in_effect(ent.id, month) or 0
            total += amt
    return total


def amount_for(store: Store, ent: Entity, month: str) -> int | None:
    if ent.kind == "checking":
        from budgetbuddy.projection import balance_at
        from budgetbuddy.snapshot import load

        return balance_at(load(store), ent, month)
    if ent.kind == "card":
        stored = store.amount_in_effect(ent.id, month)
        if stored is None:
            return card_charges_total(store, ent.id, month)
        return stored
    return store.amount_in_effect(ent.id, month)


def _balance_detail(ent: Entity, month: str, carried: bool) -> str:
    if not ent.balance_as_of:
        return ""
    return f"carried from {ent.balance_as_of}" if carried else f"as of {ent.balance_as_of}"


def type_label(store: Store, ent: Entity) -> str:
    return store.type_by_id(ent.type_id).name


def month_entry(store: Store, entity_id: int, month: str):
    row = store.conn.execute(
        "SELECT paid, note FROM month_entries WHERE entity_id = ? AND month = ?",
        (entity_id, month),
    ).fetchone()
    return row


def status_text(store: Store, ent: Entity, month: str, amount: int | None) -> str:
    if is_card_charge(ent):
        return "On card"
    if not is_bill(ent):
        return ""
    if amount == 0:
        return "—"
    entry = month_entry(store, ent.id, month)
    if entry is None or entry["paid"] in (None, 0):
        return "● Due"
    return "✓ Paid"


def build_month(store: Store, month: str) -> dict:
    from budgetbuddy.projection import payments_made, rolled_balances
    from budgetbuddy.snapshot import load

    data = load(store)
    rolled = rolled_balances(data, month)  # account balances carried forward to this month
    capped = payments_made(data, month)  # loan/card payments bigger than what's owed
    entities = store.entities()
    for ent in entities:
        attach_kinds(store, ent)
    shown = [e for e in entities if e.is_shown(month)]
    by_name: dict[str, list[Entity]] = {}
    for e in shown:
        by_name.setdefault(e.name.strip().casefold(), []).append(e)
    rows: list[MonthRow] = []
    for ent in shown:
        section = section_key(ent)
        if section is None:
            continue
        amount = rolled.get(ent.id, ent.balance) if ent.kind == "checking" else amount_for(store, ent, month)
        set_amount = amount
        if ent.id in capped:  # can't pay more than the card or loan owes
            amount = capped[ent.id]
        auto = card_charges_total(store, ent.id, month) if ent.kind == "card" else None
        entry = month_entry(store, ent.id, month)
        always = bool(ent.notes)
        this_month = bool(entry and entry["note"])
        glyph = "●" if always or this_month else "○"
        if ent.kind == "checking":
            day = None
            pay = ""
            detail = _balance_detail(ent, month, ent.id in rolled)
        elif ent.kind == "income":
            day = ent.deposit_day
            pay = _name_of(store, ent.deposit_to)
            detail = ent.category or ""
        elif ent.kind == "expense":
            day = ent.due_day
            pay = _name_of(store, ent.pay_from)
            detail = ent.category or ""
        elif ent.kind == "card":
            day = ent.due_day
            pay = _name_of(store, ent.pay_from)
            auto_amt = auto or 0
            detail = f"auto {format_money(auto_amt)}"
            if ent.id in capped:
                detail += f" · owes {format_money(amount or 0)} of {format_money(set_amount or 0)}"
        else:
            day = ent.due_day
            pay = _name_of(store, ent.pay_from)
            bal = rolled.get(ent.id, ent.balance)
            detail = format_money(bal) if bal is not None else ""
            if ent.id in capped:
                detail += f" · last payment {format_money(amount or 0)}"
        overlap_with = tuple(
            f"{o.name} ({type_label(store, o)}, from {o.start_month})"
            for o in by_name.get(ent.name.strip().casefold(), [])
            if o.id != ent.id
        )
        overlap = bool(overlap_with)
        rows.append(
            MonthRow(
                entity=ent,
                section=section,
                amount_cents=amount,
                auto_cents=auto,
                status=status_text(store, ent, month, amount),
                detail=detail,
                pay_label=pay,
                day=day,
                notes_glyph=glyph,
                overlap=overlap,
                overlap_with=overlap_with,
            )
        )

    def sort_key(row: MonthRow):
        if row.section == "checking":
            return (row.entity.name.casefold(), row.entity.id)
        day = row.day if row.day is not None else 99
        year = int(month[:4])
        mon = int(month[5:7])
        from budgetbuddy.months import clamp_day

        clamped = clamp_day(year, mon, day) if row.day is not None else 99
        return (clamped, row.entity.name.casefold(), row.entity.id)

    by_section: dict[str, list[MonthRow]] = {s: [] for s in SECTIONS}
    for row in rows:
        by_section[row.section].append(row)
    for key in SECTIONS:
        by_section[key].sort(key=sort_key)

    def sum_amounts(section: str) -> int:
        return sum((r.amount_cents or 0) for r in by_section[section])

    income = sum_amounts("income")
    bill_rows = (
        by_section["spent_from_checking"]
        + by_section["credit_cards"]
        + by_section["loans"]
    )
    expenses = 0
    paid = 0
    due = 0
    for row in bill_rows:
        if row.status == "—":
            continue
        amt = row.amount_cents or 0
        expenses += amt
        if row.status == "✓ Paid":
            paid += amt
        elif row.status == "● Due":
            due += amt
    totals = {
        "income": income,
        "expenses": expenses,
        "paid": paid,
        "due": due,
        "left_over": income - expenses,
        "checking": sum_amounts("checking"),
        "end_checking": sum_amounts("checking") + income - expenses,  # if everything is paid as shown
        "spent_from_checking": sum_amounts("spent_from_checking"),
        "credit_cards": sum_amounts("credit_cards"),
        "loans": sum_amounts("loans"),
        "charged_to_cards": sum_amounts("charged_to_cards"),
    }
    return {"rows": by_section, "totals": totals}
