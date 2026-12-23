"""Month-tab inline edits (§5.2): which cells are editable, and saving one.

Kept free of Tk so the rules are unit-tested without a display; the Month tab
supplies the editor widget and the past-months question.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from budgetbuddy.errors import ValidationError
from budgetbuddy.model import Entity, Store, overlap_warning
from budgetbuddy.money import format_money, parse_money

COLUMNS = ("name", "amount", "pay", "day", "detail")

KIND_LABELS = {"checking": "Checking account", "card": "Credit card"}  # as in the Edit dialog
PAY_FIELD = {"expense": "pay_from", "loan": "pay_from", "card": "pay_from", "income": "deposit_to"}
PAY_KINDS = {"expense": ("checking", "card"), "loan": ("checking",), "card": ("checking",), "income": ("checking",)}
DAY_FIELD = {"expense": "due_day", "loan": "due_day", "card": "due_day", "income": "deposit_day"}
CATEGORY_KINDS = ("expense", "income")


@dataclass
class Editor:
    """What the cell editor starts with."""

    text: str
    hint: str = ""
    choices: tuple[tuple[int, str], ...] | None = None  # (entity id, label) for a Combobox
    editable_combo: bool = False


def editable(ent: Entity, column: str) -> bool:
    """§5.2: Name, Amount / Balance always; Pay and Day on kinds that have them; Detail when a category."""
    if column in ("name", "amount"):
        return True
    if column == "pay":
        return ent.kind in PAY_FIELD
    if column == "day":
        return ent.kind in DAY_FIELD
    if column == "detail":
        return ent.kind in CATEGORY_KINDS
    return False


def pay_choices(store: Store, ent: Entity, month: str) -> tuple[tuple[int, str], ...]:
    """Accounts the Pay from / to cell may pick: in range at ``month`` (plus the current one)."""
    kinds = PAY_KINDS[ent.kind]
    keep = getattr(ent, PAY_FIELD[ent.kind])
    out = []
    for other in store.entities():
        if other.id == ent.id or other.kind not in kinds:
            continue
        if other.is_in_range(month) or other.id == keep:
            label = other.name if len(kinds) == 1 or other.kind == "checking" else f"{other.name} ({KIND_LABELS[other.kind].lower()})"
            out.append((other.id, label))
    out.sort(key=lambda r: (r[1].casefold(), r[0]))
    return tuple(out)


def start_editor(store: Store, ent: Entity, column: str, month: str) -> Editor:
    if column == "name":
        return Editor(ent.name)
    if column == "amount":
        if ent.kind == "checking":  # the balance carried forward to this month
            from budgetbuddy.projection import balance_at
            from budgetbuddy.snapshot import load

            bal = balance_at(load(store), ent, month)
            return Editor("" if bal is None else format_money(bal))
        stored = store.amount_in_effect(ent.id, month)
        if ent.kind == "card":
            from budgetbuddy.monthview import card_charges_total

            hint = f"auto {format_money(card_charges_total(store, ent.id, month))}"
            return Editor("" if stored is None else format_money(stored), hint=hint)
        return Editor("" if stored is None else format_money(stored))
    if column == "pay":
        choices = pay_choices(store, ent, month)
        current = getattr(ent, PAY_FIELD[ent.kind])
        label = next((lbl for i, lbl in choices if i == current), "")
        return Editor(label, choices=choices)
    if column == "day":
        day = getattr(ent, DAY_FIELD[ent.kind])
        return Editor("" if day is None else str(day))
    if column == "detail":
        cats = tuple((0, c) for c in store.categories())
        return Editor(ent.category or "", choices=cats, editable_combo=True)
    raise ValidationError("That cell isn't editable.")


@dataclass
class Result:
    changed: bool
    message: str | None = None  # e.g. the same-name overlap warning to show after saving


def save(
    store: Store,
    entity_id: int,
    column: str,
    text: str,
    month: str,
    ask_fork: Callable[[], str | None],
) -> Result:
    """Validate and save one inline edit (§4.0c–§4.0d, §4.1, §5.2).

    Raises ValidationError with the user-facing message when refused (nothing
    saved). ``ask_fork`` returns "from", "everywhere" or None (cancel = abort).
    """
    ent = store.entity(entity_id)
    if not editable(ent, column):
        raise ValidationError("That cell isn't editable.")
    text = text.strip()

    if column == "amount":
        return Result(_save_amount(store, ent, text, month))

    if column == "name":
        if not text:
            raise ValidationError("Name cannot be blank.")
        if text == ent.name:
            return Result(False)
        store.update_entity(ent.id, {"name": text}, selected_month=month)
        return Result(True, overlap_warning(store, ent.id))

    if column == "detail":
        new = text or None
        if new == (ent.category or None):
            return Result(False)
        store.update_entity(ent.id, {"category": new}, selected_month=month)
        return Result(True)

    if column == "pay":
        choices = pay_choices(store, ent, month)
        match = [i for i, lbl in choices if lbl == text]
        if not match:
            raise ValidationError("Pick an account from the list.")
        field, value = PAY_FIELD[ent.kind], match[0]
    else:  # day
        field = DAY_FIELD[ent.kind]
        try:
            value = int(text)
        except ValueError:
            value = 0
        if not 1 <= value <= 31:
            label = "Deposit day" if field == "deposit_day" else "Due day"
            raise ValidationError(f"{label} must be 1–31.")
    if value == getattr(ent, field):
        return Result(False)
    data = {field: value}
    if store.fork_needed(ent.id, data, month):
        choice = ask_fork()
        if choice is None:
            return Result(False)
        if choice == "from":
            store.fork_entity(ent.id, month, data)
            return Result(True)
    store.update_entity(ent.id, data, selected_month=month)
    return Result(True)


def _save_amount(store: Store, ent: Entity, text: str, month: str) -> bool:
    if ent.kind == "checking":
        if not text:
            raise ValidationError("Balance is required.")
        value = parse_money(text, allow_negative=True)
        from budgetbuddy.projection import balance_at
        from budgetbuddy.snapshot import load

        if value == balance_at(load(store), ent, month):
            return False  # unchanged: keep the as-of month it's carried from
        store.update_entity(ent.id, {"balance": value, "balance_as_of": month}, selected_month=month)
        return True
    stored = store.amount_in_effect(ent.id, month)
    if not text:
        if ent.kind != "card":
            raise ValidationError("Payment is required." if ent.kind == "loan" else "Amount is required.")
        if stored is None:  # already on Auto: blank = unchanged
            return False
        value = None  # Reset to auto
    else:
        value = parse_money(text)
    if value == stored:
        return False
    with store.conn:
        store.set_amount(ent.id, month, value, always_write=True)
    return True
