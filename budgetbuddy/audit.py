"""Audit linked BudgetBuddy entities against a read-only GnuCash book."""
from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date

from budgetbuddy.detect import detect_recurring, shift_month, tolerance_cents
from budgetbuddy.gnucash import Book
from budgetbuddy.money import format_money
from budgetbuddy.months import FIRST_MONTH, LAST_MONTH
from budgetbuddy.monthview import amount_for, attach_kinds

FINDING_TYPES = ('untracked','missing','amount_drift','balance_drift','stale','link_broken')
FINDING_LABELS = {'untracked':'Untracked','missing':'Missing','amount_drift':'Amount drift','balance_drift':'Balance drift','stale':'Stale','link_broken':'Link broken'}

@dataclass
class Finding:
    finding_type: str
    message: str
    entity_id: int | None = None
    month: str | None = None
    book_account: str | None = None
    description: str | None = None
    matched_amount: int | None = None
    book_balance: int | None = None
    candidate: object | None = None
    ignored: bool = False
    can_update_amount: bool = False
    match_months: list = field(default_factory=list)
    ignore_month: str | None = None

@dataclass
class AuditResult:
    findings: list[Finding]
    not_linked: int

def _splits(book, start, end):
    rows=book.conn.execute("""SELECT t.guid tx,local_date(t.post_date) post_date,t.enter_date,t.description,s.guid split,s.account_guid,s.quantity_num,s.quantity_denom FROM transactions t JOIN splits s ON s.tx_guid=t.guid WHERE replace(local_date(t.post_date),'-','') BETWEEN ? AND ? ORDER BY t.guid,s.guid""",(start,end)).fetchall()
    groups={}
    for r in rows:
        a=book.account(r['account_guid'])
        if not a or r['quantity_num']==0 or a.account_type=='ROOT' or book.is_template(a.guid): continue
        groups.setdefault(r['tx'],[]).append(r)
    return groups

def _rule(store, entity):
    r=store.conn.execute('SELECT * FROM rules WHERE entity_id=?',(entity.id,)).fetchone()
    return r

def _is_linked(store, e) -> bool:
    """Linked = has a book account, or a match rule with non-blank text (§6.4)."""
    if e.gnucash_account:
        return True
    r = _rule(store, e)
    return bool(r and (r['description_contains'] or '').strip())

def _link_ok(book, e) -> bool:
    """Linked book account exists and is eligible for the kind (§5.2, §6.4)."""
    from budgetbuddy.bookpick import ineligible_reason
    return bool(e.gnucash_account) and ineligible_reason(book, e.gnucash_account, e.kind) is None

def _ym(dt):
    return dt.strftime('%Y-%m')

def _date(raw):
    s=''.join(c for c in str(raw or '') if c.isdigit())[:8]
    try:return date(int(s[:4]),int(s[4:6]),int(s[6:8]))
    except (ValueError,TypeError):return None

def _occurrences(store, e, selected):
    """Expected due dates of ``e`` in the months around ``selected`` (amount ≠ $0)."""
    out = []
    for offset in (-1, 0, 1):
        mon = shift_month(selected, offset)
        if not FIRST_MONTH <= mon <= LAST_MONTH:
            continue  # no entity is in range past the §4.0d year limits
        if e.frequency == 'yearly' and e.kind in ('expense', 'income') and (
            (e.due_month if e.kind == 'expense' else e.deposit_month) != int(mon[5:7])
        ):
            continue
        day = e.deposit_day if e.kind == 'income' else e.due_day
        if not day or not amount_for(store, e, mon):
            continue
        y, m = map(int, mon.split('-'))
        out.append(date(y, m, min(day, calendar.monthrange(y, m)[1])))
    return out


def _largest(book, splits):
    """Split with the largest absolute amount; ties: lower split GUID (§6.1)."""
    return min(splits, key=lambda q: (-abs(book.quantity_cents(q['quantity_num'], q['quantity_denom'])), q['split']))


def _qty(s):
    return int(s['quantity_num'])


def _matches_entity(store, book, e, groups, dates, selected, window, *, stale=False):
    """Candidate matches for ``e``: ``(distance, post_date, enter_date, tx, entity id, amount, used, occurrence month)``.

    ``stale=True`` is the Stale-match test: no window, no direction (§6.4).
    """
    rule = _rule(store, e)
    text = (rule['description_contains'] or '').strip().casefold() if rule else ''
    if not e.gnucash_account and not text:
        return []
    occurrences = [] if stale else _occurrences(store, e, selected)
    if not stale and not occurrences:
        return []
    acct = book.account(e.gnucash_account) if e.gnucash_account else None
    via = store.entity(e.deposit_to if e.kind == 'income' else e.pay_from) if (e.deposit_to if e.kind == 'income' else e.pay_from) else None
    via_guid = via.gnucash_account if via is not None else None
    result = []
    for tx, ss in groups.items():
        desc = ss[0]['description'] or ''
        if text and text not in desc.casefold():
            continue
        linked = [q for q in ss if q['account_guid'] == e.gnucash_account] if e.gnucash_account else []
        if e.gnucash_account and not linked:
            continue
        dt = dates[tx]
        if not dt:
            continue
        if stale:
            nearest = dt
        else:
            nearest = min(occurrences, key=lambda d: (abs((dt - d).days), d))
            if abs((dt - nearest).days) > window:
                continue
        if e.kind in ('loan', 'card') and acct is not None:
            # Debt payment: a split reducing what's owed (a debit, before the
            # sign flip) in the debt's account plus a BANK split (§6.1).
            reducing = [q for q in linked if acct.account_type in ('CREDIT', 'LIABILITY') and _qty(q) > 0]
            banks = [q for q in ss if (book.account(q['account_guid']).account_type == 'BANK')]
            if via_guid:
                banks = [q for q in banks if q['account_guid'] == via_guid]
            if not reducing or not banks:
                continue
            pick = _largest(book, banks)
            amount = abs(book.quantity_cents(pick['quantity_num'], pick['quantity_denom']))
            used = {pick['split']}
        else:
            via_splits = [q for q in ss if via_guid and q['account_guid'] == via_guid]
            if via_splits:
                chosen = via_splits
            elif linked:
                chosen = linked
            else:
                chosen = [_largest(book, ss)]
            signed = book.summed_quantity_cents([(q['quantity_num'], q['quantity_denom']) for q in chosen])
            if not stale:
                kind_of = book.account(chosen[0]['account_guid']).account_type
                if e.kind == 'income':
                    want_negative = kind_of == 'INCOME'
                else:  # expense, or a rule-only debt
                    want_negative = kind_of != 'EXPENSE'
                if signed == 0 or (signed < 0) != want_negative:
                    continue
            amount = abs(signed)
            used = {q['split'] for q in chosen}
        enter = str(ss[0]['enter_date'] or '')
        result.append((abs((dt - nearest).days), dt, enter, tx, e.id, amount, used, _ym(nearest)))
    return result


def _ignored(store,f):
    if f.finding_type=='untracked':
        col='description' if f.description else 'book_account'; val=f.description or f.book_account
        row=store.conn.execute(f'SELECT 1 FROM ignored WHERE finding_type=? AND {col}=?',(f.finding_type,val)).fetchone()
    elif f.finding_type=='link_broken':row=store.conn.execute('SELECT 1 FROM ignored WHERE finding_type=? AND entity_id=? AND book_account=?',(f.finding_type,f.entity_id,f.book_account)).fetchone()
    elif f.finding_type=='stale':
        # §6.4: an ignore from month I hides Stale in M >= I while there's no
        # Stale-match from I through M (computed by run_audit into f.match_months).
        for r in store.conn.execute("SELECT month FROM ignored WHERE finding_type='stale' AND entity_id=? AND month<=? ORDER BY month DESC",(f.entity_id,f.month)):
            if not any(r['month']<=m<=f.month for m in f.match_months):
                f.ignore_month=r['month']; return True
        return False
    else:row=store.conn.execute('SELECT 1 FROM ignored WHERE finding_type=? AND entity_id=? AND month=?',(f.finding_type,f.entity_id,f.month)).fetchone()
    return bool(row)

def _occurrence_findings(store, e, month: str, amount: int, matched: int | None, settings) -> list[Finding]:
    """Missing or Amount drift for ``e``'s occurrence in ``month`` (§6.4).

    store: app data, for the entity's match rule and amount history.
    e: the shown, linked entity.
    month: the selected month.
    amount: the entity's amount in effect that month (not $0).
    matched: the matched amount assigned to that occurrence, or None.
    settings: the Settings row, for the default tolerance.
    Returns zero or one finding.
    """
    if matched is None:
        return [Finding('missing',f'{e.name}: no matching GnuCash transaction',e.id,month,e.gnucash_account)]
    rule=_rule(store,e)
    pct=str(rule['tolerance_pct'] if rule and rule['tolerance_pct'] is not None else settings['tolerance_pct'])
    abst=int(rule['tolerance_abs'] if rule and rule['tolerance_abs'] is not None else settings['tolerance_abs'])
    if abs(matched-amount)<=tolerance_cents(amount,pct,abst):
        return []
    return [Finding('amount_drift',f'{e.name} is {format_money(amount)} in app, {format_money(matched)} in GnuCash',e.id,month,e.gnucash_account,matched_amount=matched,can_update_amount=not(e.kind=='card' and store.amount_in_effect(e.id,month) is None))]

def _read_window(store, month: str, stale_months: int) -> tuple[str, str]:
    """``(first, last)`` YYYYMMDD days of the book to read for an audit of ``month``.

    store: app data, for the earliest Stale ignore (its months back to ``month`` must be read).
    month: the selected month.
    stale_months: the Settings Stale window for monthly entities.
    Returns the days, reaching back over the longest Stale window (13 months
    for yearly items) and forward past the next month's match window.
    """
    first=shift_month(month,-max(13,stale_months))
    row=store.conn.execute("SELECT MIN(month) FROM ignored WHERE finding_type='stale' AND month<=?",(month,)).fetchone()
    if row and row[0] and row[0]<first:
        first=row[0]
    return first.replace('-','')+'01', shift_month(month,13).replace('-','')+'31'

def run_audit(store, month: str, book: Book | None) -> AuditResult:
    if book is None:return AuditResult([],0)
    settings=store.settings(); entities=[attach_kinds(store,e) for e in store.entities()]
    inrange=[e for e in entities if e.is_in_range(month)]
    not_linked=sum(not _is_linked(store,e) for e in inrange)
    groups=_splits(book,*_read_window(store,month,int(settings['stale_months'])))
    dates={tx:_date(ss[0]['post_date']) for tx,ss in groups.items()}
    linked=[e for e in entities if e.kind!='checking' and _is_linked(store,e) and (not e.gnucash_account or _link_ok(book,e))]
    window=int(settings['match_window_days'])
    pairs=[]
    for e in linked:
        pairs.extend(_matches_entity(store,book,e,groups,dates,month,window))
    pairs.sort(key=lambda p:(p[0],p[1],p[2],p[3],p[4]))
    assignments={}; used=set()
    for _dist,_dt,_enter,_tx,eid,amt,splits,occ in pairs:
        if (eid,occ) in assignments or splits & used:continue
        assignments[(eid,occ)]=amt; used.update(splits)
    findings=[]
    for e in inrange:
        if e.gnucash_account and not _link_ok(book,e):
            findings.append(Finding('link_broken',f'{e.name}: linked book account is unavailable or ineligible',e.id,month,e.gnucash_account));continue
        if e.kind in ('checking','loan','card') and e.gnucash_account and e.balance is not None and e.balance_as_of:
            b=book.balance_on(e.gnucash_account,e.balance_as_of)
            if abs(e.balance-b)>=1:findings.append(Finding('balance_drift',f'{e.name}: app {format_money(e.balance)}, book {format_money(b)}',e.id,e.balance_as_of,e.gnucash_account,book_balance=book.balance_on(e.gnucash_account,month)))
        if e.kind not in ('expense','income','loan','card') or not _is_linked(store,e):continue
        amount=amount_for(store,e,month)
        if not amount:continue
        # Missing / Amount drift need an expected occurrence this month: a yearly
        # item only in its due / deposit month (§6.4). Stale still runs below.
        if e.is_shown(month):
            findings.extend(_occurrence_findings(store,e,month,amount,assignments.get((e.id,month)),settings))
        # Loans and cards count as monthly (frequency None); only yearly items get 13 (§6.4).
        stale=13 if e.frequency=='yearly' else int(settings['stale_months'])
        start=shift_month(month,1-stale)
        if e.start_month<=start:
            all_months=sorted({_ym(m[1]) for m in _matches_entity(store,book,e,groups,dates,month,0,stale=True)})
            if not any(start<=m<=month for m in all_months):
                n=stale
                findings.append(Finding('stale',f'{e.name}: no GnuCash match in the last {n} months (cancelled?)',e.id,month,e.gnucash_account,match_months=all_months))
    for cand in detect_recurring(store,book,month):
        # detection has already excluded linked groups; retain candidate for UI
        f=Finding('untracked',f'{cand.name}: recurring transaction not tracked',book_account=None if cand.by_description else cand.counter_guid,description=cand.key[2:] if cand.by_description else None,candidate=cand)
        findings.append(f)
    for f in findings:f.ignored=_ignored(store,f)
    order={t:i for i,t in enumerate(FINDING_TYPES)}
    names={e.id:e.name.casefold() for e in entities}
    findings.sort(key=lambda f:(order[f.finding_type], names.get(f.entity_id,'') if f.entity_id else (f.description or f.book_account or '').casefold()))
    return AuditResult(findings,not_linked)

def ignore_finding(store,f):
    vals={'finding_type':f.finding_type,'entity_id':None,'description':None,'book_account':None,'month':None}
    if f.finding_type=='untracked':vals['description' if f.description else 'book_account']=f.description or f.book_account
    elif f.finding_type=='link_broken':vals.update(entity_id=f.entity_id,book_account=f.book_account)
    elif f.finding_type=='balance_drift':vals.update(entity_id=f.entity_id,month=f.month)
    else:vals.update(entity_id=f.entity_id,month=f.month)
    where=' AND '.join(f'{k} IS ?' for k in vals)
    with store.conn:
        if not store.conn.execute(f'SELECT 1 FROM ignored WHERE {where}',tuple(vals.values())).fetchone():store.conn.execute(f"INSERT INTO ignored ({','.join(vals)}) VALUES ({','.join('?' for _ in vals)})",tuple(vals.values()))
def unignore_finding(store,f):
    with store.conn:
        if f.finding_type=='untracked':store.conn.execute('DELETE FROM ignored WHERE finding_type=? AND (description=? OR book_account=?)',(f.finding_type,f.description,f.book_account))
        elif f.finding_type=='link_broken':store.conn.execute('DELETE FROM ignored WHERE finding_type=? AND entity_id=? AND book_account=?',(f.finding_type,f.entity_id,f.book_account))
        elif f.finding_type=='stale' and f.ignore_month:store.conn.execute('DELETE FROM ignored WHERE finding_type=? AND entity_id=? AND month=?',(f.finding_type,f.entity_id,f.ignore_month))
        else:store.conn.execute('DELETE FROM ignored WHERE finding_type=? AND entity_id=? AND month=?',(f.finding_type,f.entity_id,f.month))
def update_amount(store,f):
    with store.conn:store.set_amount(f.entity_id,f.month,abs(f.matched_amount),always_write=True)
def sync_balance(store,f,month) -> str | None:
    """Set balance/as-of from the book; a payoff target the new as-of passes is cleared (§4.2).

    Returns a message to show when a target was cleared, else None."""
    e=store.entity(f.entity_id)
    cleared=e.target_month is not None and e.target_month<month
    with store.conn:
        if cleared:
            store.conn.execute('UPDATE entities SET balance=?,balance_as_of=?,target_month=NULL WHERE id=?',(f.book_balance,month,f.entity_id))
        else:
            store.conn.execute('UPDATE entities SET balance=?,balance_as_of=? WHERE id=?',(f.book_balance,month,f.entity_id))
    return f'{e.name}: payoff target {e.target_month} cleared (balance is now as of {month}).' if cleared else None
