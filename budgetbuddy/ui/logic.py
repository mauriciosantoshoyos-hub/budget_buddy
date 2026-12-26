"""What the windows show, worked out without Qt (§5, §7).

Pure: every function here takes plain values (a month, a snapshot, a
projection result) and returns text or small frozen records. The Qt shell
(``budgetbuddy.ui.*`` windows) calls these and only puts the results on
screen, so the wording, ordering and enabling rules are tested without a
display.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from budgetbuddy.model import Entity
from budgetbuddy.money import format_money
from budgetbuddy.months import (
    FIRST_MONTH,
    LAST_MONTH,
    YEAR_MAX,
    YEAR_MIN,
    clamp_day,
    split_month,
)
from budgetbuddy.monthview import (
    SECTIONS,
    STATUS_DUE,
    AccountGroup,
    MonthRow,
    MonthTotals,
    month_entry,
    signed_amount,
)
from budgetbuddy.projection import DayPoint, Payoff, Simulation
from budgetbuddy.snapshot import BudgetData

MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
SHORT_MONTHS = tuple(m[:3] for m in MONTH_NAMES)

# Month table columns, in order (§5.1 shared columns).
MONTH_COLUMNS = ("name", "type", "amount", "pay", "day", "status", "detail", "notes")
MONTH_HEADINGS = ("Name", "Type", "Amount / Balance", "Pay from / to", "Day", "Status", "Detail", "Notes")
COLUMN_INDEX = {key: i for i, key in enumerate(MONTH_COLUMNS)}
GROUPING_LABELS = {"account": "Account", "section": "Section"}

KIND_LABELS = {
    "checking": "Checking account",
    "loan": "Loan",
    "card": "Credit card",
    "expense": "Expense",
    "income": "Income",
}

FINDING_LABELS = {
    "book_error": "Book error",
    "untracked": "Untracked",
    "missing": "Missing",
    "amount_drift": "Amount drift",
    "balance_drift": "Balance drift",
    "stale": "Stale",
    "link_broken": "Link broken",
}

SHORTCUTS: tuple[tuple[str, str], ...] = (
    ("Ctrl+1 / 2 / 3", "Month / Projections / Settings"),
    ("Ctrl+Z", "Undo"),
    ("Ctrl+Minus / Plus / 0", "Smaller / larger / reset text"),
    ("Ctrl+T", "Switch Light / Dark"),
    ("Ctrl+N", "Add an entity (Month tab)"),
    ("Alt+Left / Alt+Right", "Previous / next month"),
    ("Enter", "Edit the selected entity"),
    ("F2", "Edit the Amount / Balance cell in place"),
    ("Space", "Switch Paid / Due"),
    ("N", "Notes"),
    ("Delete", "Delete the selected entity"),
    ("Left / Right", "Collapse / expand a section"),
    ("Ctrl+Shift+A", "Show / hide the audit panel"),
    ("Ctrl+Enter", "Save / Apply in a dialog"),
    ("Escape", "Cancel a dialog"),
)


def month_title(month: str) -> str:
    """Return ``month`` (YYYY-MM) as a heading, e.g. "December 2026"."""
    year, mon = split_month(month)
    return f"{MONTH_NAMES[mon - 1]} {year}"


def step_buttons_enabled(month: str | None) -> tuple[bool, bool]:
    """Return whether ‹ and › can step from ``month`` (§4.0d year bounds).

    Args:
        month: the selected YYYY-MM, or None before one is chosen.

    Returns:
        (previous enabled, next enabled).
    """
    if not month:
        return False, False
    return month > FIRST_MONTH, month < LAST_MONTH


def sections_with(sections_open: Mapping[str, bool] | None, changes: Mapping[str, bool]) -> dict[str, bool]:
    """Return a new open/closed map for the Month sections (prefs, §8).

    Args:
        sections_open: the saved map (missing keys mean open).
        changes: the sections just opened (True) or closed (False); unknown keys are dropped.

    Returns:
        A fresh map with every section; the inputs are left unchanged.
    """
    base = {key: bool((sections_open or {}).get(key, True)) for key in SECTIONS}
    return {**base, **{k: bool(v) for k, v in changes.items() if k in base}}


def skipped_text(skipped: Sequence[str], limit: int = 8) -> str:
    """Return the spreadsheet import confirmation's list of rows that won't be added.

    Args:
        skipped: one reason per skipped row.
        limit: how many reasons are listed before "… and N more".

    Returns:
        "" when nothing is skipped, else a paragraph to append.
    """
    if not skipped:
        return ""
    lines = "\n".join(f"• {reason}" for reason in skipped[:limit])
    more = f"\n… and {len(skipped) - limit} more" if len(skipped) > limit else ""
    return f"\n\nNot added ({len(skipped)} rows):\n{lines}{more}"


def audit_setting_texts(settings: Mapping[str, Any]) -> dict[str, str]:
    """Return the Settings tab's audit fields as they are shown for editing.

    Args:
        settings: the stored settings row (``Store.settings()``).

    Returns:
        Field key -> text; the same text a save compares against.
    """
    return {
        "match_window_days": str(settings["match_window_days"]),
        "tolerance_pct": str(settings["tolerance_pct"]),
        "tolerance_abs": format_money(int(settings["tolerance_abs"])).replace("$", ""),
        "stale_months": str(settings["stale_months"]),
    }


def parse_year(text: str) -> int | None:
    """Return a typed year as a number, or None unless it is 1900–2999 (§4.0d)."""
    raw = text.strip()
    if len(raw) != 4 or not raw.isdigit():
        return None
    year = int(raw)
    return year if YEAR_MIN <= year <= YEAR_MAX else None


def plain_money(cents: int | None) -> str:
    """Return money for an editable field: no ``$`` ("" for None)."""
    if cents is None:
        return ""
    return format_money(cents).replace("$", "")


def display_money(cents: int) -> str:
    """Return money for display, with a real minus sign (−$12.00)."""
    return format_money(cents).replace("-", "−")


def compact_money(cents: int) -> str:
    """Return a short axis label for ``cents``: $950, $12.4k, −$1.2M."""
    sign = "−" if cents < 0 else ""
    dollars = abs(cents) / 100
    if dollars >= 1_000_000:
        return f"{sign}${dollars / 1_000_000:.1f}M"
    if dollars >= 10_000:
        return f"{sign}${dollars / 1000:.0f}k"
    if dollars >= 1000:
        return f"{sign}${dollars / 1000:.1f}k"
    return f"{sign}${dollars:.0f}"


@dataclass(frozen=True, slots=True)
class RowTexts:
    """One Month table row as shown: the seven cells plus row styling.

    cells: the texts of :data:`MONTH_COLUMNS`, in order.
    due: whether the row gets the Due tint (§5.3).
    tooltip_name / tooltip_notes: the ⚠ overlap and notes tooltips ("" for none).
    """

    cells: tuple[str, str, str, str, str, str, str, str]
    due: bool
    tooltip_name: str
    tooltip_notes: str


def notes_tooltip(data: BudgetData, ent: Entity, month: str) -> str:
    """Return the Notes tooltip: the first line of the Always and this-month notes (§5.2a).

    Args:
        data: the saved data.
        ent: the row's entity.
        month: the selected month (whose this-month note is shown).
    """
    lines = []
    if ent.notes and ent.notes.strip():
        lines.append("Always: " + ent.notes.strip().splitlines()[0])
    entry = month_entry(data, ent.id, month)
    if entry and entry.note and entry.note.strip():
        lines.append("This month: " + entry.note.strip().splitlines()[0])
    return "\n".join(lines)


def signed_money(cents: int) -> str:
    """Return money in (+$12.00) or out (−$12.00) of an account; $0.00 has no sign."""
    if cents > 0:
        return "+" + format_money(cents)
    return display_money(cents)


def row_texts(row: MonthRow, card_override: bool, notes_tip: str, grouping: str = "section") -> RowTexts:
    """Return how one Month row is shown (§5.1, §4.1, §5.3).

    Args:
        row: the row from ``monthview.build_month``.
        card_override: True when a card has a payment set by hand this month,
            so its amount shows "(edited)".
        notes_tip: the row's notes tooltip (see :func:`notes_tooltip`).
        grouping: "section" shows amounts as entered; "account" shows them as money
            in (+) or out (−) of the account, a checking account's balance unsigned.
    """
    name = ("⚠ " if row.overlap else "") + row.entity.name
    signed = signed_amount(row) if grouping == "account" else row.amount_cents
    if signed is None:
        amount = ""
    elif grouping == "account" and row.entity.kind != "checking":
        amount = signed_money(signed)
    else:
        amount = format_money(signed)
    if row.entity.kind == "card" and row.amount_cents is not None and card_override:
        amount = f"{amount} (edited)"
    overlap = ("Same name, shown this month: " + "; ".join(row.overlap_with)) if row.overlap_with else ""
    cells = (
        name,
        row.type_name,
        amount,
        row.pay_label,
        "" if row.day is None else str(row.day),
        row.status,
        row.detail,
        row.notes_glyph,
    )
    return RowTexts(cells=cells, due=row.status == STATUS_DUE, tooltip_name=overlap, tooltip_notes=notes_tip)


def group_cells(group: AccountGroup) -> tuple[str, str, str, str, str, str, str, str]:
    """Return the cells of an account group's row in the Group by Account view (§5.1).

    Args:
        group: the group from ``monthview.account_groups``.

    Returns:
        Name = the account; Amount = money in − money out; Detail = in and out, and
        for a checking account its start and end balance. Other cells are blank.
    """
    parts = []
    if group.money_in:
        parts.append(f"in {format_money(group.money_in)}")
    if group.money_out:
        parts.append(f"out {format_money(group.money_out)}")
    if group.start_balance is not None and group.end_balance is not None:
        parts.append(f"{display_money(group.start_balance)} → {display_money(group.end_balance)}")
    return (group.title, "", signed_money(group.net), "", "", "", " · ".join(parts), "")


def _text_key(text: str) -> tuple[int, str]:
    """Return a sort key that puts blank text last and compares the rest case-insensitively."""
    return (1, "") if not text else (0, text.casefold())


def row_sort_keys(row: MonthRow, month: str, grouping: str = "section") -> tuple[tuple[Any, ...], ...]:
    """Return one sort key per Month table column for ``row`` (header click sorting, §5.1).

    Args:
        row: the row from ``monthview.build_month``.
        month: the selected month (days past its end are clamped).
        grouping: "account" sorts Amount by money in (+) / out (−) and puts a checking
            account's own row first by Day; "section" sorts amounts as entered.

    Returns:
        Keys in :data:`MONTH_COLUMNS` order. Every key ends with the default order
        (day, then name, then entity id), so ties keep the §5.1 order and blank
        values sort last.
    """
    year, mon = split_month(month)
    if row.entity.kind == "checking":
        day = 0
    elif row.day is not None:
        day = clamp_day(year, mon, row.day)
    else:
        day = 99
    base = (day, row.entity.name.casefold(), row.entity.id)
    amount = signed_amount(row) if grouping == "account" else row.amount_cents
    money: tuple[Any, ...] = (1, 0) if amount is None else (0, amount)
    return (
        (row.entity.name.casefold(), row.entity.id),
        (*_text_key(row.type_name), *base),
        (*money, *base),
        (*_text_key(row.pay_label), *base),
        base,
        (*_text_key(row.status), *base),
        (*_text_key(row.detail), *base),
        (row.notes_glyph != "●", *base),
    )



@dataclass(frozen=True, slots=True)
class Stat:
    """One stat card: a caption, the figure, an optional tone, tooltip and note.

    tone: "" (plain), "good" or "warn" (colors the figure).
    note: a short line under the figure saying what it is or where it comes from.
    """

    key: str
    caption: str
    value: str
    tone: str
    tip: str
    note: str = ""


def month_stats(t: MonthTotals) -> tuple[Stat, ...]:
    """Return the Month tab's stat cards, in order (§5.1 totals)."""
    return (
        Stat("checking", "CHECKING", display_money(t.checking), "warn" if t.checking < 0 else "",
             "Checking balance on day 1 of the month, carried forward from the entered balance.",
             "on day 1"),
        Stat("income", "INCOME", display_money(t.income), "", "Every income this month.", "this month"),
        Stat("expenses", "EXPENSES", display_money(t.expenses), "",
             "Bills paid from checking: expenses, card and loan payments ($0 bills left out).",
             "bills from checking"),
        Stat("left_over", "LEFT OVER", display_money(t.left_over), "good" if t.left_over >= 0 else "warn",
             "Income − Expenses.", "income − expenses"),
        Stat("end_checking", "END CHECKING", display_money(t.end_checking), "warn" if t.end_checking < 0 else "",
             "Checking + Left over: next month's Checking when every bill is paid as shown.",
             "when all is paid"),
    )


def paid_share(t: MonthTotals) -> tuple[int, str]:
    """Return the Paid progress (0–1000, per mille) and its caption (§5.3 Paid + Due = Expenses)."""
    if t.expenses <= 0:
        return 0, "No bills this month"
    share = round(1000 * t.paid / t.expenses)
    return max(0, min(1000, share)), f"Paid {display_money(t.paid)} · Due {display_money(t.due)}"


def totals_line(t: MonthTotals) -> str:
    """Return the totals as one line of text (accessibility name and tests)."""
    return (
        f"Checking {format_money(t.checking)}   Income {format_money(t.income)}   "
        f"Expenses {format_money(t.expenses)}   Paid {format_money(t.paid)}   "
        f"Due {format_money(t.due)}   Left over {format_money(t.left_over)}   "
        f"End checking {format_money(t.end_checking)}"
    )


def empty_month_hint(month: str, target: str | None) -> tuple[str, str] | None:
    """Return the empty-month message and its button text, or None to hide it (§5.1).

    Args:
        month: the selected month, which has no items.
        target: the nearest month with items (``monthview.nearest_month_with_items``).
    """
    if target is None:
        return None
    when = "start" if target > month else "end"
    return f"Nothing in {month}. Your items {when} in {target}.", f"Go to {target}"


def unique_names(names: Mapping[int, str]) -> dict[int, str]:
    """Return chart legend names; two accounts with the same name get their id appended."""
    seen: dict[str, int] = {}
    for nm in names.values():
        seen[nm.casefold()] = seen.get(nm.casefold(), 0) + 1
    return {i: (nm if seen[nm.casefold()] == 1 else f"{nm} (#{i})") for i, nm in names.items()}


@dataclass(frozen=True, slots=True)
class Series:
    """One chart line: a name, a value per day (None = not charted that day), a style.

    color_index: which palette series color it uses. dashed: a What-if baseline.
    fill: draw a soft area under the line (single-line charts).
    """

    name: str
    values: tuple[int | None, ...]
    color_index: int
    dashed: bool = False
    fill: bool = False


def daily_series(
    points: Sequence[DayPoint], names: Mapping[int, str]
) -> tuple[dict[str, tuple[int | None, ...]], tuple[int, ...], tuple[str, ...]]:
    """Return per-checking-account daily balances, the total-debt line and the dates (§7).

    Args:
        points: the simulation's days.
        names: checking account id -> legend name (see :func:`unique_names`).

    Returns:
        (name -> balance per day, debt per day, ISO date per day).
    """
    checking = {nm: tuple(p.checking.get(cid) for p in points) for cid, nm in names.items()}
    debt = tuple(p.debt_total for p in points)
    labels = tuple(p.date.isoformat() for p in points)
    return checking, debt, labels


def projection_series(sim: Simulation) -> tuple[tuple[Series, ...], tuple[Series, ...], tuple[str, ...]]:
    """Return the Projections tab's checking lines, debt line and dates (§7 charts)."""
    checking, debt, labels = daily_series(sim.points, unique_names(sim.checking_names))
    lines = tuple(Series(nm, vals, i, fill=len(checking) == 1) for i, (nm, vals) in enumerate(checking.items()))
    return lines, (Series("Total debt", debt, 3, fill=True),), labels


def whatif_series(
    baseline: Simulation, whatif: Simulation
) -> tuple[tuple[Series, ...], tuple[Series, ...], tuple[str, ...]]:
    """Return What-if (solid) against Baseline (dashed) lines, same color per account (§7)."""
    names = unique_names({**baseline.checking_names, **whatif.checking_names})
    base_ck, base_debt, labels = daily_series(baseline.points, names)
    new_ck, new_debt, _ = daily_series(whatif.points, names)
    checking: list[Series] = []
    for i, nm in enumerate(names.values()):
        checking.append(Series(f"{nm} What-if", new_ck[nm], i))
        checking.append(Series(f"{nm} Baseline", base_ck[nm], i, dashed=True))
    debt = (Series("What-if", new_debt, 3), Series("Baseline", base_debt, 3, dashed=True))
    return tuple(checking), debt, labels


def summary_stats(sim: Simulation) -> tuple[Stat, ...]:
    """Return the Projections tab's stat cards over the whole horizon (§7)."""
    rows = sim.months
    if not rows:
        return ()
    income = sum(r.income for r in rows)
    out = sum(r.bills + r.debt_paid for r in rows)
    interest = sum(r.interest for r in rows)
    low = min(rows, key=lambda r: r.checking_low)
    end_ck = rows[-1].checking_end
    end_debt = rows[-1].debt_end
    change = end_debt - sim.start_debt
    return (
        Stat("income", "INCOME", display_money(income), "", f"Income over {len(rows)} months.",
             f"over {len(rows)} months"),
        Stat("out", "PAID OUT", display_money(out), "", "Bills and debt payments from checking.",
             "bills and debt payments"),
        Stat("interest", "INTEREST", display_money(interest), "warn" if interest > 0 else "",
             "Interest added to cards and loans.", "on cards and loans"),
        Stat("checking", "CHECKING AT END", display_money(end_ck), "warn" if end_ck < 0 else "",
             f"From {display_money(sim.start_checking)}; lowest {display_money(low.checking_low)} in {low.month}.",
             f"lowest {display_money(low.checking_low)}"),
        Stat("debt", "DEBT AT END", display_money(end_debt), "good" if change < 0 else ("warn" if change > 0 else ""),
             f"From {display_money(sim.start_debt)}: {'down' if change <= 0 else 'up'} {display_money(abs(change))}.",
             f"{'down' if change <= 0 else 'up'} {display_money(abs(change))}"),
    )


def summary_text(sim: Simulation) -> str:
    """Return the projection summary as sentences (§7)."""
    rows = sim.months
    if not rows:
        return ""
    income = sum(r.income for r in rows)
    out = sum(r.bills + r.debt_paid for r in rows)
    interest = sum(r.interest for r in rows)
    low = min(rows, key=lambda r: r.checking_low)
    change = rows[-1].debt_end - sim.start_debt
    paid_off = [p.name for p in sim.payoff if p.months_left and p.text <= rows[-1].month]
    parts = [
        (f"Over {len(rows)} months: income {format_money(income)}, out {format_money(out)}, "
         f"interest {format_money(interest)}."),
        (f"Checking {format_money(sim.start_checking)} → {format_money(rows[-1].checking_end)} "
         f"(lowest {format_money(low.checking_low)} in {low.month})."),
        (f"Debt {format_money(sim.start_debt)} → {format_money(rows[-1].debt_end)} "
         f"({'down' if change <= 0 else 'up'} {format_money(abs(change))})."),
    ]
    if paid_off:
        parts.append("Paid off in this horizon: " + ", ".join(paid_off) + ".")
    return "  ".join(parts)


MONTH_TABLE = (
    ("month", "Month"), ("income", "Income"), ("bills", "Bills"), ("debt_paid", "Debt paid"),
    ("net", "Net"), ("charged", "On cards"), ("interest", "Interest"),
    ("checking_low", "Low"), ("checking_end", "Checking"), ("debt_end", "Debt"),
)

PAYOFF_TABLE = (
    ("name", "Name"), ("start_bal", "Start"), ("balance", "Current"), ("end_bal", "End"),
    ("progress", "Progress"), ("apr", "APR"), ("payment", "Payment"), ("avg_paid", "Avg. paid"),
    ("payoff", "Payoff"), ("left", "Months"), ("int_mo", "Int./mo"), ("int_total", "Total int."),
)


def month_table_rows(sim: Simulation) -> tuple[tuple[tuple[str, ...], bool], ...]:
    """Return the By month table: the cells of each month and whether checking dips below $0."""
    out = []
    for r in sim.months:
        cells = (
            r.month, format_money(r.income), format_money(r.bills), format_money(r.debt_paid),
            format_money(r.net), format_money(r.charged), format_money(r.interest),
            format_money(r.checking_low), format_money(r.checking_end), format_money(r.debt_end),
        )
        out.append((cells, r.checking_low < 0))
    return tuple(out)


def payoff_progress(p: Payoff) -> float | None:
    """Return the share of the Current balance paid off by the End of the horizon (0–1).

    None when there is nothing owed at the projection start.
    """
    if p.balance <= 0:
        return None
    return max(0.0, min(1.0, (p.balance - p.end_balance) / p.balance))


def payoff_cells(p: Payoff) -> tuple[str, ...]:
    """Return the cells of one Payoff row, in :data:`PAYOFF_TABLE` order (§7 payoff)."""
    progress = payoff_progress(p)
    return (
        p.name,
        format_money(p.start_balance),
        format_money(p.balance),
        format_money(p.end_balance),
        "" if progress is None else f"{round(progress * 100)}%",
        f"{p.apr}%",
        "" if p.payment is None else format_money(p.payment) + (" *" if p.payment_changes else ""),
        format_money(p.avg_paid),
        p.text,
        "" if p.months_left is None else str(p.months_left),
        format_money(p.interest_month),
        "—" if p.interest_total is None else format_money(p.interest_total),
    )


def account_label(ent: Entity, kinds: Sequence[str]) -> str:
    """Return how an account is named in a Pay from / Deposit to list."""
    if ent.kind == "checking" or len(kinds) == 1:
        return ent.name
    return f"{ent.name} ({KIND_LABELS[ent.kind].lower()})"


def account_choices(
    entities: Sequence[Entity], kinds: Sequence[str], at: str, keep: int | None = None
) -> tuple[tuple[int, str], ...]:
    """Return the Pay from / Deposit to choices: accounts of ``kinds`` in range at ``at``.

    Args:
        entities: every entity.
        kinds: the kinds that may be picked.
        at: the month they must be in range in.
        keep: the current pick, listed even when out of range.

    Returns:
        (id, label) pairs sorted by label (case-insensitive), then id.
    """
    out = [
        (e.id, account_label(e, kinds))
        for e in entities
        if e.kind in kinds and (e.is_in_range(at) or e.id == keep)
    ]
    return tuple(sorted(out, key=lambda r: (r[1].casefold(), r[0])))


def finding_item(f_entity_name: str, candidate_name: str | None, description: str | None) -> str:
    """Return the Item cell of a finding: its entity, its candidate or its description."""
    return f_entity_name or candidate_name or description or ""


def finding_detail(message: str, has_entity: bool) -> str:
    """Return the Detail cell of a finding: its message without the entity name prefix."""
    return message.split(": ", 1)[1] if has_entity and ": " in message else message


@dataclass(frozen=True, slots=True)
class AuditButtons:
    """Which audit action buttons are enabled, and the Ignore button's label (§5.1)."""

    add: bool
    update: bool
    sync: bool
    ignore: bool
    ignore_label: str


def audit_buttons(finding_type: str | None, ignored: bool, can_update: bool, out_of_date: bool) -> AuditButtons:
    """Return the audit buttons' state for the selected finding (§5.1, §6.4).

    Args:
        finding_type: the selected finding's type, or None when nothing is selected.
        ignored: whether the selected finding is ignored.
        can_update: the finding's ``can_update_amount``.
        out_of_date: the findings are out of date (data changed since the run).
    """
    fresh = finding_type is not None and not out_of_date
    return AuditButtons(
        add=fresh and finding_type == "untracked",
        update=fresh and finding_type == "amount_drift" and can_update,
        sync=fresh and finding_type == "balance_drift",
        ignore=finding_type is not None and finding_type != "book_error",
        ignore_label="Unignore" if finding_type is not None and ignored else "Ignore",
    )


def audit_status(month: str | None, shown: int, ignored: int, not_linked: int, out_of_date: bool) -> tuple[str, str]:
    """Return the audit panel's title and status line (§6.4)."""
    if month is None:
        return "Audit", ""
    parts = []
    if not_linked:
        parts.append(f"{not_linked} entities not linked (not audited)")
    if ignored:
        parts.append(f"{ignored} ignored")
    if out_of_date:
        parts.append("out of date — run again")
    return f"Audit {month}: {shown} finding(s)", " · ".join(parts)
