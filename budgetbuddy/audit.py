"""Audit linked entities against a GnuCash book."""

from __future__ import annotations

from dataclasses import dataclass

from budgetbuddy.gnucash import Book
from budgetbuddy.model import Store
from budgetbuddy.monthview import amount_for, attach_kinds


@dataclass
class Finding:
    finding_type: str
    message: str
    entity_id: int | None = None
    month: str | None = None
    book_account: str | None = None
    description: str | None = None


def run_audit(store: Store, month: str, book: Book | None) -> list[Finding]:
    findings: list[Finding] = []
    if book is None:
        return findings
    entities = [attach_kinds(store, e) for e in store.entities() if e.is_shown(month)]
    known_guids = {a.guid for a in book.accounts()}
    for ent in entities:
        if not ent.gnucash_account:
            continue
        if ent.gnucash_account not in known_guids:
            findings.append(
                Finding(
                    "link_broken",
                    f"{ent.name}: Link broken",
                    entity_id=ent.id,
                    month=month,
                    book_account=ent.gnucash_account,
                )
            )
            continue
        if ent.kind == "checking":
            continue
        amt = amount_for(store, ent, month)
        if amt == 0:
            continue
        if ent.kind in ("expense", "income", "loan", "card"):
            if not _has_match(store, ent, month, book):
                findings.append(
                    Finding(
                        "missing",
                        f"{ent.name}: Missing",
                        entity_id=ent.id,
                        month=month,
                    )
                )
    return findings


def _has_match(store: Store, ent, month: str, book: Book) -> bool:
    rule = store.conn.execute(
        "SELECT description_contains FROM rules WHERE entity_id = ?",
        (ent.id,),
    ).fetchone()
    text = (rule["description_contains"] if rule else "") or ""
    if not text and not ent.gnucash_account:
        return False
    year, mon = month.split("-")
    prefix = f"{year}{mon}"
    rows = book.conn.execute(
        """SELECT t.description, s.account_guid
           FROM splits s JOIN transactions t ON t.guid = s.tx_guid
           WHERE replace(substr(t.post_date, 1, 10), '-', '') LIKE ?""",
        (prefix + "%",),
    ).fetchall()
    for row in rows:
        desc = row["description"] or ""
        if text and text.casefold() not in desc.casefold():
            continue
        if ent.gnucash_account and row["account_guid"] != ent.gnucash_account:
            if text:
                return True
            continue
        return True
    return False
