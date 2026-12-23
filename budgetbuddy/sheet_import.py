"""Import a monthly budget spreadsheet (.ods) — one sheet per month.

Each month sheet has an expenses table (Name, Amount, Pay From, Status,
Category, Due Date, Note), an optional Income table (Name, Amount, Date) and a
"CC Auto Pay" table of charges paid by card. Every row becomes an entity that
spans the first to the last month it appears in, with its amount history,
Paid/Due status and per-month notes. Debt rows become cards (when charges are
billed to them) or loans; Pay From names become checking accounts.

The planning is pure: :func:`parse_ods` reads the file's bytes and
:func:`build_plan` turns the parsed sheets, the year and a
:class:`~budgetbuddy.snapshot.BudgetData` into a frozen :class:`Plan`.
:func:`read_ods`, :func:`plan_from_file` and :func:`apply_plan` are the shell
that reads the file and the database and writes the plan.
"""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from types import MappingProxyType
from typing import Any

from budgetbuddy.errors import ValidationError
from budgetbuddy.model import Store
from budgetbuddy.money import MONEY_MAX, format_money
from budgetbuddy.months import YEAR_MAX, YEAR_MIN
from budgetbuddy.snapshot import BudgetData, load
from budgetbuddy.undo import capture, restore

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
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-([0-9]{2})")
_MAX_CENTS = int(MONEY_MAX * 100)
# Identical rows the file stores once with a repeat count; empty rows are dropped
# before this applies, so the cap only guards against a runaway count.
_MAX_ROW_REPEAT = 50


def parse_ods(content: bytes) -> Mapping[str, tuple[tuple[str, ...], ...]]:
    """Read the cells of an .ods file (pure: works on the file's bytes).

    Args:
        content: the whole .ods file (a zip holding ``content.xml``).

    Returns:
        Sheet name -> rows of cell strings, numbers as plain decimals and date
        cells as ISO dates. Trailing empty cells and empty rows are dropped.

    Raises:
        ValidationError: the bytes aren't an .ods file.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            root = ET.fromstring(zf.read("content.xml"))
    except (OSError, KeyError, zipfile.BadZipFile, ET.ParseError) as exc:
        raise ValidationError("Not a spreadsheet BudgetBuddy can read (.ods).") from exc
    sheets: dict[str, tuple[tuple[str, ...], ...]] = {}
    for table in root.iter(_T + "table"):
        rows: list[tuple[str, ...]] = []
        for row in table.iter(_T + "table-row"):
            cells = _row_cells(row)
            if cells:
                rows.extend([cells] * min(int(row.get(_T + "number-rows-repeated", "1")), _MAX_ROW_REPEAT))
        sheets[table.get(_T + "name", "")] = tuple(rows)
    return MappingProxyType(sheets)


def _row_cells(row: ET.Element) -> tuple[str, ...]:
    """One table row's cell strings, trailing empty cells dropped."""
    cells: list[str] = []
    for cell in row:
        if cell.tag not in (_T + "table-cell", _T + "covered-table-cell"):
            continue
        rep = min(int(cell.get(_T + "number-columns-repeated", "1")), 20)
        kind = cell.get(_O + "value-type")
        if kind in ("float", "currency", "percentage"):
            value = cell.get(_O + "value", "")
        elif kind == "date":
            # The display text depends on the cell's format; the value is ISO.
            value = cell.get(_O + "date-value", "")
        else:
            value = " ".join("".join(p.itertext()) for p in cell.findall("text:p", _NS))
        cells.extend([value.strip()] * rep)
    while cells and not cells[-1]:
        cells.pop()
    return tuple(cells)


def read_ods(path: Path | str) -> Mapping[str, tuple[tuple[str, ...], ...]]:
    """Read an .ods file from disk (shell) and parse it with :func:`parse_ods`.

    Args:
        path: the .ods file.

    Returns:
        Sheet name -> rows of cell strings.

    Raises:
        ValidationError: the file can't be read or isn't an .ods file.
    """
    try:
        content = Path(path).read_bytes()
    except OSError as exc:
        raise ValidationError("Not a spreadsheet BudgetBuddy can read (.ods).") from exc
    return parse_ods(content)


def _cents(text: str) -> int | None:
    raw = text.replace("$", "").replace(",", "").strip()
    if not raw:
        return None
    try:
        return int((Decimal(raw) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    except InvalidOperation:
        return None


def _day(text: str) -> int | None:
    iso = _ISO_DATE.match(text)
    if iso:
        return int(iso.group(1))
    try:
        day = int(Decimal(text))
    except (InvalidOperation, ValueError):
        return None
    return day if 1 <= day <= 31 else None


def norm(name: str) -> str:
    """Matching key for card names: 'BlueBird CC' == 'Blue Bird'."""
    key = re.sub(r"[^a-z0-9]", "", name.casefold())
    return key[:-2] if key.endswith("cc") and len(key) > 2 else key


@dataclass(frozen=True)
class Row:
    """One importable spreadsheet row of one month.

    section: "expense", "income" or "autopay" (a charge billed to a card).
    name: the Name cell.
    amount: the Amount cell in cents.
    pay: the Pay From cell (a checking or card name).
    status: the Status cell ("Paid" / "Due" or blank).
    category: the Category cell.
    day: the due or deposit day, or None when the cell holds none.
    note: the Note cell.
    """

    section: str
    name: str
    amount: int
    pay: str = ""
    status: str = ""
    category: str = ""
    day: int | None = None
    note: str = ""


def amount_problem(cents: int) -> str | None:
    """Why a spreadsheet amount can't be imported (§4.0d), or None if it can.

    ``cents`` is the cell's amount. Amounts are ≥ $0 and at most the money maximum.
    """
    if cents < 0:
        return f"{format_money(cents)} is negative (amounts are $0 or more)"
    if cents > _MAX_CENTS:
        return f"{format_money(cents)} is over {format_money(_MAX_CENTS)}"
    return None


def parse_sheet(rows: Sequence[Sequence[str]]) -> tuple[tuple[Row, ...], tuple[str, ...]]:
    """The importable rows of one month sheet.

    Args:
        rows: the sheet's cell strings (from :func:`parse_ods`).

    Returns:
        The rows, and for each row left out because of its amount a short reason.
    """
    out: list[Row] = []
    skipped: list[str] = []
    section = ""
    for cells in rows:
        c = list(cells) + [""] * (7 - len(cells))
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
        problem = amount_problem(amount)
        if problem is not None:
            skipped.append(f"{first}: {problem}")
            continue
        if section == "income":
            out.append(Row("income", first, amount, day=_day(c[2])))
        else:
            out.append(Row(section, first, amount, c[2], c[3], c[4], _day(c[5]), c[6]))
    return tuple(out), tuple(skipped)


@dataclass(frozen=True)
class Item:
    """One thing the spreadsheet describes, before it is matched to the database.

    kind: checking, card, loan, expense or income.
    name: the entity name (a repeated row gets " 2", " 3" …).
    months: month -> that month's row, oldest month first (empty for accounts).
    pay_key: :func:`norm` of the checking / card its latest row is paid from.
    """

    kind: str
    name: str
    months: Mapping[str, Row] = field(default_factory=lambda: MappingProxyType({}))
    pay_key: str = ""


@dataclass(frozen=True)
class MonthMark:
    """A Paid/Due status and/or confirmation note for one month (``month_entries``)."""

    month: str
    paid: int | None
    note: str | None


@dataclass(frozen=True)
class PlanItem:
    """One entity the import creates or reuses.

    kind: checking, card, loan, expense or income.
    name: the entity name.
    reuse_id: an existing entity with the same kind and name (case ignored):
        it is kept as it is and only gets the month marks. None: create it.
    fields: ``Store.add_entity`` fields of a new entity, without the account links.
    refs: link field ("pay_from" / "deposit_to") -> index in :attr:`Plan.items`
        of the account it points at; None stores no account.
    amounts: later ``amount_history`` rows of a new entity, (month, cents).
    marks: Paid/Due and confirmation notes, written for new and reused entities.
    """

    kind: str
    name: str
    reuse_id: int | None
    fields: Mapping[str, Any]
    refs: Mapping[str, int | None]
    amounts: tuple[tuple[str, int], ...]
    marks: tuple[MonthMark, ...]


@dataclass(frozen=True)
class Plan:
    """What :func:`apply_plan` writes.

    first / last: the first and last month sheet with rows (``YYYY-MM``).
    items: the entities, accounts first so links point back at earlier items.
    skipped: "<Month>: <name>: <reason>" for rows left out because of their amount.
    """

    first: str
    last: str
    items: tuple[PlanItem, ...]
    skipped: tuple[str, ...] = ()


def year_from_name(path: Path | str) -> int | None:
    """The budget year in a spreadsheet's file name (e.g. ``2026_budget.ods``).

    ``path`` is the file. Returns None when the name holds no year 1900–2999;
    the caller then asks for it (§1.1: the clock is never read).
    """
    found = re.search(r"(?<![0-9])([0-9]{4})(?![0-9])", Path(path).name)
    if found is None:
        return None
    year = int(found.group(1))
    return year if YEAR_MIN <= year <= YEAR_MAX else None


def build_plan(sheets: Mapping[str, Sequence[Sequence[str]]], year: int, data: BudgetData) -> Plan:
    """Work out the entities a budget spreadsheet makes (pure).

    Args:
        sheets: sheet name -> rows of cell strings (from :func:`parse_ods`).
        year: the budget year the month sheets belong to.
        data: the snapshot, for the entity types and the names that already exist.

    Returns:
        The plan: items in creation order, month span and skipped rows.

    Raises:
        ValidationError: no month sheet has a table, or the database has no
            type for a kind of item the import must create.
    """
    by_month: dict[str, tuple[Row, ...]] = {}
    skipped: list[tuple[str, str]] = []
    for name, rows in sheets.items():
        num = MONTHS.get(name.strip().casefold())
        if num:
            month = f"{year:04d}-{num:02d}"
            by_month[month], reasons = parse_sheet(rows)
            skipped += [(month, f"{name.strip()}: {r}") for r in reasons]
    by_month = {m: r for m, r in sorted(by_month.items()) if r}
    if not by_month:
        raise ValidationError("No month sheets (January … December) with a Name / Amount table found.")
    months = list(by_month)
    items = _items(by_month)
    return Plan(months[0], months[-1], _resolve(items, months[0], months[-1], data),
                tuple(reason for _m, reason in sorted(skipped)))


def _items(by_month: Mapping[str, Sequence[Row]]) -> tuple[Item, ...]:
    """Group the month rows into items: checkings, then cards, then loans and the rest.

    ``by_month`` is month -> its rows, oldest month first.
    """
    months = list(by_month)
    autopay_keys = {norm(r.pay) for rs in by_month.values() for r in rs if r.section == "autopay" and r.pay}

    def card_named(name: str) -> bool:
        return norm(name) in autopay_keys or name.upper().endswith(" CC")

    # A name that is ever a debt payment (Debt category or an APR in the note) is a debt every month.
    debt_names = {
        r.name.casefold()
        for rs in by_month.values()
        for r in rs
        if r.section == "expense" and (r.category.casefold() == "debt" or _APR.search(r.note))
    }
    # Every card, known before any Pay From becomes a checking account, so an
    # expense paid from a debt row's card doesn't also make a checking of that name.
    card_keys = autopay_keys | {
        norm(r.name)
        for rs in by_month.values()
        for r in rs
        if r.section == "expense" and r.name.casefold() in debt_names and card_named(r.name)
    }

    def is_card(row: Row) -> bool:
        return norm(row.name) in card_keys or card_named(row.name)

    checking: dict[str, Item] = {}
    # (kind, name key, nth row of that name in a month) -> label, months, pay key
    labels: dict[tuple[str, str, int], str] = {}
    rows_of: dict[tuple[str, str, int], dict[str, Row]] = {}
    pay_of: dict[tuple[str, str, int], str] = {}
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
            nkey = norm(row.name) if kind == "card" else row.name.casefold()
            n = seen.get((kind, nkey), 0) + 1
            seen[(kind, nkey)] = n
            key = (kind, nkey, n)
            if key not in labels:
                labels[key] = row.name if n == 1 else f"{row.name} {n}"
                rows_of[key] = {}
            rows_of[key][month] = row
            pay_of[key] = norm(row.pay) if row.pay else ""
    grouped = {k: Item(k[0], labels[k], MappingProxyType(rows_of[k]), pay_of[k]) for k in labels}
    card_names = {k[1] for k in grouped if k[0] == "card"}
    # Cards only billed to (autopay "Pay From") but never paid in the table.
    for card in sorted(autopay_keys - card_names):
        name = next(r.pay for rs in by_month.values() for r in rs if r.section == "autopay" and norm(r.pay) == card)
        grouped[("card", card, 1)] = Item("card", name)
    if not checking:
        checking["checking"] = Item("checking", "Checking")
    ordered = list(checking.values()) + [i for i in grouped.values() if i.kind == "card"]
    for item in grouped.values():
        if item.kind == "loan":
            # An account is one entity for its whole life: a gap is a $0 month, not a second loan.
            loan = _loan_span(item, months)
            if loan is not None:
                ordered.append(loan)
        elif item.kind != "card":
            ordered.extend(_split_runs(item, months))
    return tuple(ordered)


def _loan_span(item: Item, months: Sequence[str]) -> Item | None:
    """A loan from its first to its last paid month, with $0 in the months between.

    Args:
        item: the loan as read.
        months: every month sheet in order.

    Returns:
        The loan without its leading and trailing $0 months (not started yet /
        paid off); None when it is never paid.
    """
    paid = [m for m in months if m in item.months and item.months[m].amount > 0]
    if not paid:
        return None
    span = months[months.index(paid[0]): months.index(paid[-1]) + 1]
    rows = {month: item.months.get(month) or Row("expense", item.name, 0) for month in span}
    return Item(item.kind, item.name, MappingProxyType(rows), item.pay_key)


def _split_runs(item: Item, months: Sequence[str]) -> tuple[Item, ...]:
    """An item missing for a month in between becomes one item per unbroken run of months."""
    runs: list[dict[str, Row]] = []
    last = -2
    for month in sorted(item.months):
        idx = months.index(month)
        if idx != last + 1:
            runs.append({})
        runs[-1][month] = item.months[month]
        last = idx
    return tuple(Item(item.kind, item.name, MappingProxyType(r), item.pay_key) for r in runs)


def _type_ids(data: BudgetData) -> dict[str, int]:
    """Kind -> the type new items of that kind get: the first, monthly for expenses and incomes."""
    types: dict[str, int] = {}
    for t in data.types:
        if t.kind in ("expense", "income") and t.frequency != "monthly":
            continue
        types.setdefault(t.kind, t.id)
    return types


def _apr_of(item: Item) -> str:
    """The APR in the item's latest note that has one, else "0"."""
    for row in reversed(list(item.months.values())):
        hit = _APR.search(row.note)
        if hit:
            return hit.group(1)
    return "0"


def _marks(item: Item) -> tuple[MonthMark, ...]:
    """The item's Paid/Due statuses and per-month confirmation notes ("Conf: …")."""
    out: list[MonthMark] = []
    for month, row in item.months.items():
        paid = {"paid": 1, "due": 0}.get(row.status.casefold())
        note = row.note if "conf" in row.note.casefold() and row.note.split(":", 1)[-1].strip() else None
        if paid is not None or note is not None:
            out.append(MonthMark(month, paid, note))
    return tuple(out)


def _new_item(
    item: Item,
    first: str,
    last: str,
    type_id: int,
    accounts: Mapping[str, int],
    default_checking: int | None,
) -> tuple[dict[str, Any], dict[str, int | None], tuple[tuple[str, int], ...]]:
    """(fields, links, later amounts) of a new entity for ``item``.

    Args:
        item: the item to create.
        first / last: the plan's month span; an item still there in ``last`` carries on.
        type_id: the entity type to use.
        accounts: :func:`norm` of a checking / card name -> its index among the items before.
        default_checking: index of the first checking item, for rows paid from no known account.
    """
    months = sorted(item.months)
    latest = item.months[months[-1]] if months else None
    start = months[0] if months else first
    end = months[-1] if months and months[-1] < last else None
    if item.kind in ("checking", "card") or not months:
        start, end = first, None
    fields: dict[str, Any] = {"type_id": type_id, "name": item.name, "start_month": start, "end_month": end}
    refs: dict[str, int | None] = {}
    if latest is not None and latest.category and item.kind == "expense":
        fields["category"] = latest.category
    if latest is not None and latest.note and "conf" not in latest.note.casefold():
        fields["notes"] = latest.note
    if item.kind in ("checking", "card", "loan"):
        fields.update(balance="0", balance_as_of=start)
    if item.kind in ("card", "loan"):
        fields.update(apr=_apr_of(item), due_day=(latest.day if latest and latest.day else 1))
        refs["pay_from"] = default_checking if not latest else accounts.get(item.pay_key, default_checking)
    day = (latest.day if latest is not None else None) or 1
    if item.kind == "expense":
        fields["due_day"] = day
        refs["pay_from"] = accounts.get(item.pay_key, default_checking)
    if item.kind == "income":
        fields["deposit_day"] = day
        refs["deposit_to"] = default_checking
    if item.kind != "checking":
        fields["amount"] = item.months[months[0]].amount if months else (latest.amount if latest else None)
    changes: list[tuple[str, int]] = []
    prev = item.months[months[0]].amount if months else None
    for month in months[1:]:
        amt = item.months[month].amount
        if amt != prev:
            changes.append((month, amt))
            prev = amt
    return fields, refs, tuple(changes)


def _resolve(items: Sequence[Item], first: str, last: str, data: BudgetData) -> tuple[PlanItem, ...]:
    """Match ``items`` to the database: reuse same kind and name, else plan a new entity.

    Args:
        items: the grouped spreadsheet items, accounts first.
        first / last: the plan's month span.
        data: the snapshot holding the types and existing entities.
    """
    types = _type_ids(data)
    existing = {(e.kind, e.name.casefold()): e.id for e in data.entities}
    accounts: dict[str, int] = {}  # norm(name) of a checking / card -> its index in the plan
    default_checking: int | None = None
    out: list[PlanItem] = []
    for index, item in enumerate(items):
        found = existing.get((item.kind, item.name.casefold()))
        fields: dict[str, Any] = {}
        refs: dict[str, int | None] = {}
        amounts: tuple[tuple[str, int], ...] = ()
        if found is None:
            if item.kind not in types:
                raise ValidationError(f"There is no {item.kind} type to import {item.name} as.")
            fields, refs, amounts = _new_item(item, first, last, types[item.kind], accounts, default_checking)
        out.append(PlanItem(item.kind, item.name, found, MappingProxyType(fields), MappingProxyType(refs),
                            amounts, _marks(item)))
        if item.kind in ("checking", "card"):
            accounts[norm(item.name)] = index
            if item.kind == "checking" and default_checking is None:
                default_checking = index
    return tuple(out)


# --- Shell: read the file and the database, write the plan. ---


def plan_from_file(path: Path | str, store: Store, year: int | None = None) -> Plan:
    """Read a budget spreadsheet and the database, and build the plan (shell).

    Args:
        path: the .ods file.
        store: the database the items will go into.
        year: the budget year; None takes it from the file name.

    Raises:
        ValidationError: neither gives a year, the file can't be read, or
            :func:`build_plan` refuses it.
    """
    if year is None:
        year = year_from_name(path)
    if year is None:
        raise ValidationError("The file name has no year (e.g. 2026_budget.ods): say which year it is.")
    return build_plan(read_ods(path), year, load(store))


def apply_plan(store: Store, plan: Plan) -> dict[str, int]:
    """Create the plan's entities, all or nothing.

    Args:
        store: the database to add to.
        plan: from :func:`build_plan`; reused items only get their month marks.

    Returns:
        Counts of ``created`` and ``reused`` items.

    Raises:
        Whatever a write raises; every table is then put back as it was.
    """
    conn = store.conn
    # Each Store.add_entity commits, so a failure part-way puts back the snapshot.
    before = capture(conn)
    try:
        counts = _write(store, plan)
        conn.commit()
    except Exception:
        conn.rollback()
        restore(conn, before)
        raise
    return counts


def _write(store: Store, plan: Plan) -> dict[str, int]:
    """Write every item in order (shell); links use the ids of the items before."""
    ids: list[int] = []
    counts = {"created": 0, "reused": 0}
    for item in plan.items:
        if item.reuse_id is not None:
            counts["reused"] += 1
            ent_id = item.reuse_id
        else:
            links = {key: (ids[i] if i is not None else None) for key, i in item.refs.items()}
            ent_id = store.add_entity({**item.fields, **links}).id
            counts["created"] += 1
            for month, amt in item.amounts:
                store.set_amount(ent_id, month, amt, always_write=True)
        ids.append(ent_id)
        for mark in item.marks:
            store.conn.execute(
                """INSERT INTO month_entries (entity_id, month, paid, note) VALUES (?, ?, ?, ?)
                   ON CONFLICT(entity_id, month) DO UPDATE SET
                     paid = COALESCE(excluded.paid, month_entries.paid),
                     note = COALESCE(excluded.note, month_entries.note)""",
                (ent_id, mark.month, mark.paid, mark.note),
            )
    return counts
