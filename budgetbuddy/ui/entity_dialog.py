"""The full Add / Edit dialog of one entity (§5.2, §4.1, §4.2)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QWidget,
)

from budgetbuddy.bookpick import picker_choices
from budgetbuddy.errors import BookError, ValidationError
from budgetbuddy.gnucash import Book
from budgetbuddy.loanhelp import helper_view
from budgetbuddy.model import Entity, Store, overlap_warning
from budgetbuddy.money import format_money
from budgetbuddy.monthview import card_charges_total
from budgetbuddy.snapshot import load
from budgetbuddy.ui.dialogs import ask_fork
from budgetbuddy.ui.logic import KIND_LABELS, account_choices, plain_money
from budgetbuddy.ui.widgets import Dialog, Prompts, button, label, muted, set_tone

TEXT_KEYS = (
    "balance", "balance_as_of", "apr", "due_day", "amount", "target_month", "card_limit",
    "due_month", "deposit_day", "deposit_month", "rule_text",
    "tolerance_pct_override", "tolerance_abs_override",
)


def open_book_for_picker(store: Store) -> tuple[Book | None, str | None]:
    """Return the configured book for the Book account picker, or why it can't be read."""
    path = (store.settings().get("gnucash_book") or "").strip()
    if not path:
        return None, "No book set — the picker offers only the current link and None."
    try:
        return Book(path), None
    except BookError as exc:
        return None, f"{exc} — the picker offers only the current link and None."
    except Exception as exc:  # noqa: BLE001 - any read failure is reported, not raised
        return None, f"Can't read book: {exc}"


class EntityDialog(Dialog):
    """Add or edit one entity; every field of its kind, grouped in sections.

    Args:
        parent: the window it opens over.
        store: the open database.
        prompts: message boxes (the same-name warning).
        month: the selected month (amounts and balances apply from it).
        entity: the entity to edit, or None to add one.
        type_id: the type of a new entity.
        prefill: field values to start a new entity with (Add as entity).
    """

    def __init__(self, parent: QWidget | None, store: Store, prompts: Prompts, *, month: str,
                 entity: Entity | None = None, type_id: int | None = None,
                 prefill: dict[str, Any] | None = None) -> None:
        self.pre = dict(prefill or {})
        tid = int(type_id or self.pre.get("type_id") or (entity.type_id if entity else 0))
        self.store, self.prompts, self.month, self.entity = store, prompts, month, entity
        self.type_row = store.type_by_id(tid)
        self.kind = self.type_row.kind
        noun = KIND_LABELS[self.kind].lower()
        super().__init__(parent, f"Edit {noun} — {entity.name}" if entity else f"Add {noun}")
        self.saved_id: int | None = None
        self.edits: dict[str, QLineEdit] = {}
        self.combos: dict[str, QComboBox] = {}
        self.body.addWidget(label(entity.name if entity else f"New {noun}", "title"))
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(8)
        self.grid.setColumnStretch(1, 1)
        self.grid_row = 0
        self.body.addLayout(self.grid)
        self._basics()
        self._money()
        self._schedule()
        self._gnucash()
        self._notes()
        self.err = label("", "error", wrap=True)
        self.body.addWidget(self.err)
        self.body.addStretch(1)
        self.set_buttons("Save", self.save, primary_tip="Save (Ctrl+Enter).")
        self.cancel_button.setToolTip("Discard changes (Escape).")
        self.watch_keys(self.notes, *self.combos.values())
        self.fit(680, 0.9)
        self.edits["name"].setFocus()

    # -- building -------------------------------------------------------------
    def _val(self, key: str, default: Any = None) -> Any:
        if key in self.pre:
            return self.pre[key]
        if self.entity is not None:
            return getattr(self.entity, key)
        return default

    def _section(self, title: str) -> None:
        caption = label(title.upper(), "caption")
        caption.setContentsMargins(0, 10 if self.grid_row else 0, 0, 2)
        self.grid.addWidget(caption, self.grid_row, 0, 1, 3)
        self.grid_row += 1

    def _row(self, text: str, widget: QWidget, *, tip: str = "", hint: str = "") -> None:
        if tip:
            widget.setToolTip(tip)
        if text:
            self.grid.addWidget(label(text), self.grid_row, 0)
        self.grid.addWidget(widget, self.grid_row, 1)
        if hint:
            self.grid.addWidget(muted(hint, wrap=False), self.grid_row, 2)
        self.grid_row += 1

    def _under(self, widget: QWidget, *, fill: bool = False) -> None:
        """Put ``widget`` in the field column under the previous field (left-aligned unless ``fill``)."""
        if fill:
            self.grid.addWidget(widget, self.grid_row, 1, 1, 2)
        else:
            self.grid.addWidget(widget, self.grid_row, 1, 1, 2, Qt.AlignmentFlag.AlignLeft)
        self.grid_row += 1

    def _edit(self, text: str, key: str, value: Any = "", *, tip: str = "", hint: str = "") -> QLineEdit:
        entry = QLineEdit("" if value is None else str(value))
        self.edits[key] = entry
        self._row(text, entry, tip=tip, hint=hint)
        return entry

    def _combo(self, text: str, key: str, choices: Sequence[tuple[Any, str]], current: Any, *,
               tip: str = "", editable: bool = False, first: bool = False) -> QComboBox:
        combo = QComboBox()
        combo.setEditable(editable)
        for value, lbl in choices:
            combo.addItem(lbl, value)
        index = next((i for i, (v, _l) in enumerate(choices) if v == current), -1)
        if index >= 0:
            combo.setCurrentIndex(index)
        elif editable:
            combo.setCurrentText("" if current is None else str(current))
        else:
            # A new entity starts on the first account; an edit with no match shows none.
            combo.setCurrentIndex(0 if first and choices else -1)
        self.combos[key] = combo
        self._row(text, combo, tip=tip)
        return combo

    def _basics(self) -> None:
        self._section("Basics")
        same_kind = [(t.id, t.name) for t in self.store.types() if t.kind == self.kind]
        self._combo("Type", "type", same_kind, self.type_row.id, tip="Type (only types of the same kind).")
        self._edit("Name", "name", self._val("name", ""), tip="Shown in the Month tab.")
        self._edit("Start month", "start_month", self._val("start_month", self.month), hint="YYYY-MM",
                   tip="First month it's shown.")
        self._edit("End month", "end_month", self._val("end_month", ""), hint="blank = no end",
                   tip="Last month it's shown; blank keeps it running.")

    def _amount_now(self) -> int | None:
        amount = self.store.amount_in_effect(self.entity.id, self.month) if self.entity else None
        if isinstance(self.pre.get("amount"), int):
            amount = self.pre["amount"]
        return amount

    def _money(self) -> None:
        self._section("Money")
        kind = self.kind
        amount_now = self._amount_now()
        if kind in ("checking", "loan", "card"):
            bal = self._edit("Balance", "balance", plain_money(self._val("balance")),
                             tip="What you have (checking) or owe (loan/card).")
            self._edit("Balance as of", "balance_as_of", self._val("balance_as_of", self.month), hint="YYYY-MM",
                       tip="Month whose day 1 the balance belongs to; later months carry it forward.")
            original = bal.text()
            bal.textChanged.connect(
                lambda t: self.edits["balance_as_of"].setText(self.month) if t != original else None)
        if kind in ("loan", "card"):
            self._edit("APR", "apr", self._val("apr", ""), hint="% per year", tip="Annual interest rate, e.g. 7.5.")
        if kind == "card":
            self._card_money(amount_now)
        if kind == "loan":
            self._loan_money(amount_now)
        if kind in ("expense", "income"):
            self._edit("Amount", "amount", plain_money(amount_now), hint="per occurrence",
                       tip="Amount from this month on; earlier months keep theirs.")

    def _card_money(self, amount_now: int | None) -> None:
        self._edit("Limit", "card_limit", plain_money(self._val("card_limit")), hint="optional",
                   tip="Credit limit; Projections warns when the balance goes over it.")
        auto = card_charges_total(load(self.store), self.entity.id, self.month) if self.entity else 0
        pay = self._edit("Payment", "amount", plain_money(amount_now),
                         hint=f"blank = Auto ({format_money(auto)} this month)",
                         tip="Override from this month on. Clear it to go back to Auto (pay the month's card charges).")
        self.reset_button: QPushButton = button(
            "Reset to auto", "Go back to Auto (pay the month's card charges) from this month on.",
            lambda: pay.setText(""), tone="edit")
        self.reset_button.setEnabled(amount_now is not None)
        self._under(self.reset_button)

    def _loan_money(self, amount_now: int | None) -> None:
        self._edit("Payment", "amount", plain_money(amount_now), hint="per month",
                   tip="Monthly payment from this month on.")
        self._edit("Pay off by", "target_month", self._val("target_month", ""), hint="YYYY-MM, optional",
                   tip="Shows the payment needed to finish by then.")
        self.helper = muted("")
        self.use_button = button("Use this payment", "Put the pay-off-by payment in the Payment field.",
                                 self._use_suggestion, tone="edit")
        self._under(self.helper, fill=True)
        self._under(self.use_button)
        self.suggestion: int | None = None
        for key in ("balance", "apr", "target_month", "balance_as_of", "amount"):
            self.edits[key].textChanged.connect(lambda _t: self._update_helper())
        self._update_helper()

    def _update_helper(self) -> None:
        e = self.edits
        floor_text, finish_text, warn, cents = helper_view(
            e["balance"].text(), e["apr"].text(), e["balance_as_of"].text(),
            e["target_month"].text(), e["amount"].text(),
        )
        self.helper.setText("\n".join(t for t in (floor_text, finish_text) if t))
        self.helper.setVisible(bool(floor_text or finish_text))
        set_tone(self.helper, "warn" if warn else "")
        self.suggestion = cents
        self.use_button.setEnabled(cents is not None)

    def _use_suggestion(self) -> None:
        if self.suggestion is not None:
            self.edits["amount"].setText(plain_money(self.suggestion))

    def _schedule(self) -> None:
        kind = self.kind
        if kind == "checking":
            return
        self._section("Schedule")
        self.month_key = ""
        if kind in ("loan", "card", "expense"):
            self._edit("Due day", "due_day", self._val("due_day", ""), hint="1–31",
                       tip="Day of the month; short months use their last day.")
        if kind == "expense":
            self._edit("Due month", "due_month", self._val("due_month", ""), hint="1–12, yearly only")
            self.month_key = "due_month"
        if kind == "income":
            self._edit("Deposit day", "deposit_day", self._val("deposit_day", ""), hint="1–31")
            self._edit("Deposit month", "deposit_month", self._val("deposit_month", ""), hint="1–12, yearly only")
            self.month_key = "deposit_month"
        ents = self.store.entities()
        if kind in ("loan", "card"):
            self.pay_choices = account_choices(ents, ("checking",), self.month, self._val("pay_from"))
            self._combo("Pay from", "pay_from", self.pay_choices, self._val("pay_from"),
                        tip="Checking account the payment comes from.", first=self.entity is None)
        if kind == "expense":
            self.pay_choices = account_choices(ents, ("checking", "card"), self.month, self._val("pay_from"))
            self._combo("Pay from", "pay_from", self.pay_choices, self._val("pay_from"),
                        tip="Checking account, or a card (then it's a card charge).", first=self.entity is None)
            cats = [(c, c) for c in self.store.categories()]
            self._combo("Category", "category", cats, self._val("category", ""), editable=True,
                        tip="Free text; pick or type a new one.")
        if kind == "income":
            self.pay_choices = account_choices(ents, ("checking",), self.month, self._val("deposit_to"))
            self._combo("Deposit to", "deposit_to", self.pay_choices, self._val("deposit_to"),
                        tip="Checking account it arrives in.", first=self.entity is None)
        if self.month_key:
            self.combos["type"].currentIndexChanged.connect(lambda _i: self._sync_month_field())
            self._sync_month_field()

    def _type_id(self) -> int:
        data = self.combos["type"].currentData()
        return self.type_row.id if data is None else int(data)

    def _sync_month_field(self) -> None:
        yearly = {t.id for t in self.store.types() if t.frequency == "yearly"}
        field = self.edits[self.month_key]
        on = self._type_id() in yearly
        field.setEnabled(on)
        if not on:
            field.setText("")

    def _gnucash(self) -> None:
        self._section("GnuCash link")
        book, message = open_book_for_picker(self.store)
        try:
            self.acct_choices = picker_choices(self.store, book, self.kind, self._val("gnucash_account"),
                                               self.entity.id if self.entity else None)
        finally:
            if book is not None:
                book.close()
        self._combo("Book account", "gnucash_account", self.acct_choices, self._val("gnucash_account"),
                    tip="GnuCash account this entity is linked to (used by the audit).")
        if message:
            self._under(muted(message), fill=True)
        if self.kind == "checking":
            return
        rule = None
        if self.entity is not None:
            rule = self.store.conn.execute(
                "SELECT description_contains, tolerance_pct, tolerance_abs FROM rules WHERE entity_id = ?",
                (self.entity.id,),
            ).fetchone()
        self._edit("Match text", "rule_text", self.pre.get("rule_text", rule[0] if rule else ""), hint="optional",
                   tip="Transaction description must contain this (case-insensitive).")
        self._edit("Tolerance %", "tolerance_pct_override", rule[1] if rule and rule[1] is not None else "",
                   hint="blank = Settings default")
        self._edit("Tolerance $", "tolerance_abs_override",
                   plain_money(rule[2]) if rule and rule[2] is not None else "", hint="blank = Settings default")

    def _notes(self) -> None:
        self._section("Notes (always)")
        self.notes = QPlainTextEdit(self._val("notes") or "")
        self.notes.setFixedHeight(self.notes.fontMetrics().height() * 5)
        self.notes.setPlaceholderText("Shown in every month, e.g. account number hint, phone, login site")
        self.grid.addWidget(self.notes, self.grid_row, 0, 1, 3)
        self.grid_row += 1

    # -- saving ---------------------------------------------------------------
    def _picked(self, key: str) -> Any:
        return self.combos[key].currentData()

    def collected(self) -> dict[str, Any]:
        """Return the typed fields in the shape ``Store.add_entity`` / ``update_entity`` take."""
        data: dict[str, Any] = {
            "type_id": self._type_id(),
            "name": self.edits["name"].text(),
            "start_month": self.edits["start_month"].text().strip(),
            "end_month": self.edits["end_month"].text().strip() or None,
            "notes": self.notes.toPlainText().rstrip("\n") or None,
            "gnucash_account": self._picked("gnucash_account"),
        }
        for key in TEXT_KEYS:
            if key in self.edits:
                data[key] = self.edits[key].text().strip()
        if "category" in self.combos:
            data["category"] = self.combos["category"].currentText().strip()
        if "pay_from" in self.combos:
            data["pay_from"] = self._picked("pay_from")
        if "deposit_to" in self.combos:
            data["deposit_to"] = self._picked("deposit_to")
        if self.kind == "card" and not data.get("amount"):
            data["amount"] = None
            data["reset_to_auto"] = True
        for key in ("end_month", "target_month", "category", "due_month", "deposit_month", "card_limit"):
            if key in data and data[key] == "":
                data[key] = None
        return data

    def save(self) -> None:
        """Validate and save; asks the past-months question when a fork may apply (§4.0c)."""
        store, month, entity = self.store, self.month, self.entity
        try:
            data = self.collected()
            if entity is None:
                saved_id = store.add_entity(data).id
            elif store.fork_needed(entity.id, data, month):
                choice = ask_fork(self, month)
                if choice is None:
                    return
                if choice == "from":
                    saved_id = store.fork_entity(entity.id, month, data).id
                else:
                    saved_id = store.update_entity(entity.id, data, selected_month=month).id
            else:
                saved_id = store.update_entity(entity.id, data, selected_month=month).id
        except ValidationError as exc:
            store.conn.rollback()
            self.err.setText(str(exc))
            return
        self.saved_id = saved_id
        warning = overlap_warning(store, saved_id)
        if warning:
            self.prompts.warn(warning, "Same name")
        self.accept()


def entity_dialog(parent: QWidget | None, store: Store, prompts: Prompts, *, month: str,
                  entity: Entity | None = None, type_id: int | None = None,
                  prefill: dict[str, Any] | None = None) -> bool:
    """Open the Add / Edit dialog; True when something was saved."""
    dlg = EntityDialog(parent, store, prompts, month=month, entity=entity, type_id=type_id, prefill=prefill)
    return bool(dlg.exec())
