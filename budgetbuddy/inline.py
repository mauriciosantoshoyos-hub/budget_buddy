"""Month-tab inline edits (§5.2): which cells are editable, and saving one.

Kept free of Tk so the rules are unit-tested without a display; the Month tab
supplies the editor widget and the past-months question.

The pure part works on a :class:`~budgetbuddy.snapshot.BudgetData`:
:func:`editable`, :func:`pay_choices`, :func:`start_editor` (what the editor starts
with) and :func:`plan_edit` (validate the typed text and decide what to write). The
shell part, :func:`save` and :func:`apply`, reads the snapshot from the Store, asks
the past-months question when it applies, and writes.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from budgetbuddy.errors import ValidationError
from budgetbuddy.model import Entity, Store, overlap_warning
from budgetbuddy.money import format_money, parse_money
from budgetbuddy.monthview import card_charges_total
from budgetbuddy.projection import balance_at
from budgetbuddy.snapshot import BudgetData, amount_in_effect, entity_by_id, load

COLUMNS = ("name", "amount", "pay", "day", "detail")

KIND_LABELS = {"checking": "Checking account", "card": "Credit card"}  # as in the Edit dialog
PAY_FIELD = {"expense": "pay_from", "loan": "pay_from", "card": "pay_from", "income": "deposit_to"}
PAY_KINDS = {"expense": ("checking", "card"), "loan": ("checking",), "card": ("checking",), "income": ("checking",)}
DAY_FIELD = {"expense": "due_day", "loan": "due_day", "card": "due_day", "income": "deposit_day"}
CATEGORY_KINDS = ("expense", "income")

FieldValue = str | int | None


@dataclass(frozen=True, slots=True)
class Editor:
    """What the cell editor starts with."""

    text: str
    hint: str = ""
    choices: tuple[tuple[int, str], ...] | None = None  # (entity id, label) for a Combobox
    editable_combo: bool = False


@dataclass(frozen=True, slots=True)
class NoChange:
    """The edit leaves the entity as it is: nothing to write."""


@dataclass(frozen=True, slots=True)
class UpdateFields:
    """Write ``fields`` to the entity (``Store.update_entity``, or a fork).

    fields: field name -> new value.
    may_fork: the past-months question may apply (§4.0c); ``Store.fork_needed`` decides.
    warn_overlap: show the same-name overlap warning after saving (a rename).
    """

    fields: Mapping[str, FieldValue]
    may_fork: bool = False
    warn_overlap: bool = False


@dataclass(frozen=True, slots=True)
class SetAmount:
    """Write an amount history row at the selected month (None: card back to Auto)."""

    amount: int | None


Write = NoChange | UpdateFields | SetAmount


@dataclass(frozen=True, slots=True)
class Result:
    """What saving an inline edit did."""

    changed: bool
    message: str | None = None  # e.g. the same-name overlap warning to show after saving


def editable(ent: Entity, column: str) -> bool:
    """Return whether ``column`` of ``ent``'s row is inline-editable (§5.2).

    Args:
        ent: the row's entity.
        column: one of COLUMNS (anything else is not editable).

    Returns:
        True for Name and Amount / Balance always, Pay and Day on kinds that have
        them, Detail when it is a category.
    """
    if column in ("name", "amount"):
        return True
    if column == "pay":
        return ent.kind in PAY_FIELD
    if column == "day":
        return ent.kind in DAY_FIELD
    if column == "detail":
        return ent.kind in CATEGORY_KINDS
    return False


def _pay_value(ent: Entity) -> int | None:
    """Return ``ent``'s current Pay from / Deposit to account id."""
    return ent.deposit_to if PAY_FIELD[ent.kind] == "deposit_to" else ent.pay_from


def _day_value(ent: Entity) -> int | None:
    """Return ``ent``'s current due or deposit day."""
    return ent.deposit_day if DAY_FIELD[ent.kind] == "deposit_day" else ent.due_day


def pay_choices(data: BudgetData, ent: Entity, month: str) -> tuple[tuple[int, str], ...]:
    """Return the accounts the Pay from / to cell may pick.

    Args:
        data: the snapshot whose entities are offered.
        ent: the row's entity (a kind in PAY_FIELD).
        month: the selected month; accounts must be in range then.

    Returns:
        (account id, label) pairs sorted by label, case-insensitively: accounts of the
        kinds ``ent`` may use, in range at ``month``, plus its current one.
    """
    kinds = PAY_KINDS[ent.kind]
    keep = _pay_value(ent)

    def label(other: Entity) -> str:
        if len(kinds) == 1 or other.kind == "checking":
            return other.name
        return f"{other.name} ({KIND_LABELS[other.kind].lower()})"

    out = [
        (other.id, label(other))
        for other in data.entities
        if other.id != ent.id and other.kind in kinds and (other.is_in_range(month) or other.id == keep)
    ]
    return tuple(sorted(out, key=lambda r: (r[1].casefold(), r[0])))


def _ascii_fold(text: str) -> str:
    """Return ``text`` with only A–Z lower-cased, as SQLite's NOCASE compares."""
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in text)


def categories(data: BudgetData) -> tuple[str, ...]:
    """Return every distinct non-blank category in use, sorted case-insensitively.

    Args:
        data: the snapshot whose entities are looked at.

    Returns:
        The categories, ordered as ``Store.categories`` orders them (ASCII case folded).
    """
    used = {e.category for e in data.entities if e.category}
    return tuple(sorted(used, key=lambda c: (_ascii_fold(c), c)))


def _stored_amount(data: BudgetData, entity_id: int, month: str) -> int | None:
    """Return the amount history row in effect for ``entity_id`` in ``month``."""
    return amount_in_effect(data.amounts.get(entity_id, ()), month)


def _money_text(cents: int | None) -> str:
    """Return ``cents`` as the editor shows it; "" for None."""
    return "" if cents is None else format_money(cents)


def _amount_editor(data: BudgetData, ent: Entity, month: str) -> Editor:
    """Return the Amount / Balance editor: a checking balance carried forward, else the amount in effect."""
    if ent.kind == "checking":
        return Editor(_money_text(balance_at(data, ent, month)))
    stored = _money_text(_stored_amount(data, ent.id, month))
    if ent.kind == "card":
        return Editor(stored, hint=f"auto {format_money(card_charges_total(data, ent.id, month))}")
    return Editor(stored)


def start_editor(data: BudgetData, ent: Entity, column: str, month: str) -> Editor:
    """Return what the cell editor starts with (§5.2).

    Args:
        data: the snapshot (amounts, balances, accounts, categories).
        ent: the row's entity.
        column: the editable column.
        month: the selected month.

    Returns:
        The starting text, hint and choices. Raises ValidationError when the cell
        isn't editable.
    """
    if column == "name":
        return Editor(ent.name)
    if column == "amount":
        return _amount_editor(data, ent, month)
    if column == "pay" and ent.kind in PAY_FIELD:
        choices = pay_choices(data, ent, month)
        current = _pay_value(ent)
        return Editor(next((lbl for i, lbl in choices if i == current), ""), choices=choices)
    if column == "day" and ent.kind in DAY_FIELD:
        day = _day_value(ent)
        return Editor("" if day is None else str(day))
    if column == "detail":
        cats = tuple((0, c) for c in categories(data))
        return Editor(ent.category or "", choices=cats, editable_combo=True)
    raise ValidationError("That cell isn't editable.")


def _plan_balance(data: BudgetData, ent: Entity, text: str, month: str) -> Write:
    """Decide a checking Balance edit: a new balance as of ``month``, unless unchanged."""
    if not text:
        raise ValidationError("Balance is required.")
    value = parse_money(text, allow_negative=True)
    if value == balance_at(data, ent, month):
        return NoChange()  # unchanged: keep the as-of month it's carried from
    return UpdateFields(MappingProxyType({"balance": value, "balance_as_of": month}))


def _plan_amount(data: BudgetData, ent: Entity, text: str, month: str) -> Write:
    """Decide an Amount / Payment edit; a blank card payment goes back to Auto (§4.1)."""
    if ent.kind == "checking":
        return _plan_balance(data, ent, text, month)
    stored = _stored_amount(data, ent.id, month)
    if not text:
        if ent.kind != "card":
            raise ValidationError("Payment is required." if ent.kind == "loan" else "Amount is required.")
        if stored is None:  # already on Auto: blank = unchanged
            return NoChange()
        value = None  # Reset to auto
    else:
        value = parse_money(text)
    return NoChange() if value == stored else SetAmount(value)


def _plan_day(ent: Entity, text: str) -> Write:
    """Decide a Day edit: a whole number 1–31."""
    field = DAY_FIELD[ent.kind]
    try:
        value = int(text)
    except ValueError:
        value = 0
    if not 1 <= value <= 31:
        label = "Deposit day" if field == "deposit_day" else "Due day"
        raise ValidationError(f"{label} must be 1–31.")
    if value == _day_value(ent):
        return NoChange()
    return UpdateFields(MappingProxyType({field: value}), may_fork=True)


def _plan_pay(data: BudgetData, ent: Entity, text: str, month: str) -> Write:
    """Decide a Pay from / to edit: the text must be one of the offered labels."""
    match = [i for i, lbl in pay_choices(data, ent, month) if lbl == text]
    if not match:
        raise ValidationError("Pick an account from the list.")
    if match[0] == _pay_value(ent):
        return NoChange()
    return UpdateFields(MappingProxyType({PAY_FIELD[ent.kind]: match[0]}), may_fork=True)


def plan_edit(data: BudgetData, ent: Entity, column: str, text: str, month: str) -> Write:
    """Validate one inline edit and decide what to write (§4.0c–§4.0d, §4.1, §5.2).

    Args:
        data: the snapshot the edit is checked against.
        ent: the row's entity.
        column: the edited column.
        text: what the user typed (surrounding spaces are ignored).
        month: the selected month.

    Returns:
        NoChange, UpdateFields or SetAmount. Raises ValidationError with the
        user-facing message when the edit is refused.
    """
    if not editable(ent, column):
        raise ValidationError("That cell isn't editable.")
    text = text.strip()
    if column == "amount":
        return _plan_amount(data, ent, text, month)
    if column == "name":
        if not text:
            raise ValidationError("Name cannot be blank.")
        return NoChange() if text == ent.name else UpdateFields(MappingProxyType({"name": text}), warn_overlap=True)
    if column == "detail":
        new = text or None
        return NoChange() if new == (ent.category or None) else UpdateFields(MappingProxyType({"category": new}))
    if column == "pay":
        return _plan_pay(data, ent, text, month)
    return _plan_day(ent, text)


def apply(store: Store, entity_id: int, write: Write, month: str, ask_fork: Callable[[], str | None]) -> Result:
    """Write a planned inline edit (shell side).

    Args:
        store: the open database.
        entity_id: the edited entity.
        write: what :func:`plan_edit` decided.
        month: the selected month.
        ask_fork: asks the past-months question; returns "from", "everywhere" or None (cancel).

    Returns:
        Whether anything changed, and any warning to show after saving.
    """
    if isinstance(write, NoChange):
        return Result(False)
    if isinstance(write, SetAmount):
        with store.conn:
            store.set_amount(entity_id, month, write.amount, always_write=True)
        return Result(True)
    fields = dict(write.fields)
    if write.may_fork and store.fork_needed(entity_id, fields, month):
        choice = ask_fork()
        if choice is None:
            return Result(False)
        if choice == "from":
            store.fork_entity(entity_id, month, fields)
            return Result(True)
    store.update_entity(entity_id, fields, selected_month=month)
    return Result(True, overlap_warning(store, entity_id) if write.warn_overlap else None)


def save(
    store: Store,
    entity_id: int,
    column: str,
    text: str,
    month: str,
    ask_fork: Callable[[], str | None],
) -> Result:
    """Validate and save one inline edit (shell side).

    Args:
        store: the open database.
        entity_id: the edited entity.
        column: the edited column.
        text: what the user typed.
        month: the selected month.
        ask_fork: asks the past-months question; returns "from", "everywhere" or None
            (cancel: nothing is saved).

    Returns:
        Whether anything changed, and any warning to show. Raises ValidationError with
        the user-facing message when refused (nothing saved).
    """
    data = load(store)
    ent = entity_by_id(data, entity_id)
    if ent is None:
        raise ValidationError("Unknown entity.")
    return apply(store, entity_id, plan_edit(data, ent, column, text, month), month, ask_fork)
