"""Import a monthly budget spreadsheet (.ods) — one sheet per month.

Each month sheet has an expenses table (Name, Amount, Pay From, Status,
Category, Due Date, Note), an optional Income table (Name, Amount, Date) and a
"CC Auto Pay" table of charges paid by card. Every row becomes an entity that
spans the first to the last month it appears in, with its amount history,
Paid/Due status and per-month notes. Debt rows become cards (when charges are
billed to them) or loans; Pay From names become checking accounts.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

from budgetbuddy.errors import ValidationError
from budgetbuddy.model import Store

_NS = {
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
}
_T = "{" + _NS["table"] + "}"
_O = "{" + _NS["office"] + "}"
MONTHS = {
    name: i + 1
    for i, name in enumerate(
        ("january", "february", "march", "april", "may", "june", "july",
         "august", "september", "october", "november", "december")
    )
}
_APR = re.compile(r"(\d+(?:\.\d+)?)\s*%")


def read_ods(path: Path) -> dict[str, list[list[str]]]:
    """Sheet name -> rows of cell strings (numbers as plain decimals)."""
    try:
        with zipfile.ZipFile(path) as zf:
            root = ET.fromstring(zf.read("content.xml"))
    except (OSError, KeyError, zipfile.BadZipFile, ET.ParseError) as exc:
        raise ValidationError("Not a spreadsheet BudgetBuddy can read (.ods).") from exc
    sheets: dict[str, list[list[str]]] = {}
    for table in root.iter(_T + "table"):
        rows: list[list[str]] = []
        for row in table.iter(_T + "table-row"):
            cells: list[str] = []
            for cell in row:
                if cell.tag not in (_T + "table-cell", _T + "covered-table-cell"):
                    continue
                rep = min(int(cell.get(_T + "number-columns-repeated", "1")), 20)
                if cell.get(_O + "value-type") in ("float", "currency", "percentage"):
                    value = cell.get(_O + "value", "")
                else:
                    value = " ".join("".join(p.itertext()) for p in cell.findall("text:p", _NS))
                cells.extend([value.strip()] * rep)
            while cells and not cells[-1]:
                cells.pop()
            if cells:
                rows.extend([cells] * min(int(row.get(_T + "number-rows-repeated", "1")), 1))
        sheets[table.get(_T + "name", "")] = rows
    return sheets


def _cents(text: str) -> int | None:
    raw = text.replace("$", "").replace(",", "").strip()
    if not raw:
        return None
    try:
        return int((Decimal(raw) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    except InvalidOperation:
        return None


def _day(text: str) -> int | None:
    try:
        day = int(Decimal(text))
    except (InvalidOperation, ValueError):
        return None
    return day if 1 <= day <= 31 else None


def norm(name: str) -> str:
    """Matching key for card names: 'BlueBird CC' == 'Blue Bird'."""
    key = re.sub(r"[^a-z0-9]", "", name.casefold())
    return key[:-2] if key.endswith("cc") and len(key) > 2 else key


@dataclass
class Row:
    section: str  # "expense" | "income" | "autopay"
    name: str
    amount: int
    pay: str = ""
    status: str = ""
    category: str = ""
    day: int | None = None
    note: str = ""


def parse_sheet(rows: list[list[str]]) -> list[Row]:
    out: list[Row] = []
    section = ""
    for cells in rows:
        c = cells + [""] * (7 - len(cells))
        first, second = c[0], c[1]
        if first == "Name" and second == "Amount":
            section = "expense"
            continue
        if not first and second == "Income":
            section = "income"
            continue
        if first == "CC Auto Pay" or second.startswith("List of CC Auto"):
            section = "autopay"
            continue
        if first.startswith("CC Auto Pay Total"):
            break
        if not section or not first or first in ("Total",):
            continue
        amount = _cents(second)
        if amount is None:
            continue
        if section == "income":
            out.append(Row("income", first, amount, day=_day(c[2])))
        else:
            out.append(Row(section, first, amount, c[2], c[3], c[4], _day(c[5]), c[6]))
    return out


@dataclass
class Item:
    kind: str  # checking | card | loan | expense | income
    name: str
    months: dict[str, Row] = field(default_factory=dict)
    pay_key: str = ""  # checking / card name this is paid from


@dataclass
class Plan:
    first: str
    last: str
    items: list[Item]


def build_plan(path: Path, year: int | None = None) -> Plan:
    if year is None:
        found = re.search(r"(20\d\d)", Path(path).name)
        year = int(found.group(1)) if found else date.today().year
    by_month: dict[str, list[Row]] = {}
    for name, rows in read_ods(Path(path)).items():
        num = MONTHS.get(name.strip().casefold())
        if num:
            by_month[f"{year:04d}-{num:02d}"] = parse_sheet(rows)
    by_month = {m: r for m, r in sorted(by_month.items()) if r}
    if not by_month:
        raise ValidationError("No month sheets (January … December) with a Name / Amount table found.")
    months = list(by_month)

    card_keys = {norm(r.pay) for rs in by_month.values() for r in rs if r.section == "autopay" and r.pay}
    checking: dict[str, Item] = {}
    items: dict[tuple[str, str, int], Item] = {}
    cards: dict[str, Item] = {}

    def is_card(row: Row) -> bool:
        return norm(row.name) in card_keys or row.name.upper().endswith(" CC")

    # A name that is ever a debt payment (Debt category or an APR in the note) is a debt every month.
    debt_names = {
        r.name.casefold()
        for rs in by_month.values()
        for r in rs
        if r.section == "expense" and (r.category.casefold() == "debt" or _APR.search(r.note))
    }

    for month, rows in by_month.items():
        seen: dict[tuple[str, str], int] = {}
        for row in rows:
            if row.section == "expense":
                if row.pay and norm(row.pay) not in card_keys:
                    checking.setdefault(norm(row.pay), Item("checking", row.pay))
                if row.name.casefold() in debt_names:
                    kind = "card" if is_card(row) else "loan"
                else:
                    kind = "expense"
            else:
                kind = row.section if row.section == "income" else "expense"
            if kind == "loan" and row.amount == 0:
                continue  # $0 payment: paid off / skipped this month
            nkey = norm(row.name) if kind == "card" else row.name.casefold()
            n = seen.get((kind, nkey), 0) + 1
            seen[(kind, nkey)] = n
            item = items.get((kind, nkey, n))
            if item is None:
                label = row.name if n == 1 else f"{row.name} {n}"
                item = items[(kind, nkey, n)] = Item(kind, label)
                if kind == "card":
                    cards[nkey] = item
            item.months[month] = row
            item.pay_key = norm(row.pay) if row.pay else ""

    # Cards only billed to (autopay "Pay From") but never paid in the table.
    for key in sorted(card_keys - set(cards)):
        name = next(r.pay for rs in by_month.values() for r in rs if r.section == "autopay" and norm(r.pay) == key)
        cards[key] = items[("card", key, 1)] = Item("card", name)
    if not checking:
        checking["checking"] = Item("checking", "Checking")
    ordered = list(checking.values()) + [i for i in items.values() if i.kind == "card"]
    for item in items.values():
        if item.kind != "card":
            ordered.extend(_split_runs(item, months))
    return Plan(months[0], months[-1], ordered)


def _split_runs(item: Item, months: list[str]) -> list[Item]:
    """An item missing for a month in between becomes one item per unbroken run of months."""
    runs: list[Item] = []
    last = -2
    for month in sorted(item.months):
        idx = months.index(month)
        if idx != last + 1:
            runs.append(Item(item.kind, item.name, pay_key=item.pay_key))
        runs[-1].months[month] = item.months[month]
        last = idx
    return runs


def apply_plan(store: Store, plan: Plan) -> dict[str, int]:
    """Create the entities. Existing entities with the same name and kind are reused, not duplicated."""
    types = {}
    for t in store.types():
        if t.kind in ("expense", "income") and t.frequency != "monthly":
            continue
        types.setdefault(t.kind, t.id)
    existing = {(e.kind, e.name.casefold()): e for e in store.entities()}
    ids: dict[str, int] = {}  # norm(name) of checking/card -> entity id
    counts = {"created": 0, "reused": 0}
    default_checking: int | None = None

    def apr_of(item: Item) -> str:
        for row in reversed(list(item.months.values())):
            hit = _APR.search(row.note)
            if hit:
                return hit.group(1)
        return "0"

    for item in plan.items:
        found = existing.get((item.kind, item.name.casefold()))
        months = sorted(item.months)
        latest = item.months[months[-1]] if months else None
        start = months[0] if months else plan.first
        end = months[-1] if months and months[-1] < plan.last else None
        if item.kind in ("checking", "card") or not months:
            start, end = plan.first, None
        if found is not None:
            counts["reused"] += 1
            ent_id = found.id
        else:
            fields: dict = {"type_id": types[item.kind], "name": item.name, "start_month": start, "end_month": end}
            if latest is not None and latest.category and item.kind == "expense":
                fields["category"] = latest.category
            if latest is not None and latest.note and "conf" not in latest.note.casefold():
                fields["notes"] = latest.note
            if item.kind in ("checking", "card", "loan"):
                fields.update(balance="0", balance_as_of=start)
            if item.kind in ("card", "loan"):
                fields.update(apr=apr_of(item), due_day=(latest.day if latest and latest.day else 1),
                              pay_from=default_checking if not latest else ids.get(item.pay_key, default_checking))
            day = (latest.day if latest is not None else None) or 1
            if item.kind == "expense":
                fields.update(due_day=day, pay_from=ids.get(item.pay_key, default_checking))
            if item.kind == "income":
                fields.update(deposit_day=day, deposit_to=default_checking)
            if item.kind != "checking":
                fields["amount"] = latest.amount if latest else None
                if months:
                    fields["amount"] = item.months[months[0]].amount
            ent_id = store.add_entity(fields).id
            counts["created"] += 1
            prev = item.months[months[0]].amount if months else None
            for month in months[1:]:
                amt = item.months[month].amount
                if amt != prev:
                    store.set_amount(ent_id, month, amt, always_write=True)
                    prev = amt
        if item.kind in ("checking", "card"):
            ids[norm(item.name)] = ent_id
            if item.kind == "checking" and default_checking is None:
                default_checking = ent_id
        # Paid / Due and per-month confirmation notes.
        for month, row in item.months.items():
            paid = {"paid": 1, "due": 0}.get(row.status.casefold())
            note = row.note if "conf" in row.note.casefold() and row.note.split(":", 1)[-1].strip() else None
            if paid is None and note is None:
                continue
            store.conn.execute(
                """INSERT INTO month_entries (entity_id, month, paid, note) VALUES (?, ?, ?, ?)
                   ON CONFLICT(entity_id, month) DO UPDATE SET
                     paid = COALESCE(excluded.paid, month_entries.paid),
                     note = COALESCE(excluded.note, month_entries.note)""",
                (ent_id, month, paid, note),
            )
    store.conn.commit()
    return counts
