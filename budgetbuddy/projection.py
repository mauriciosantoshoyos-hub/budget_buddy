"""Deterministic day-by-day budget projections."""
from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date

from budgetbuddy.model import Entity, Store
from budgetbuddy.money import format_money, interest_cents
from budgetbuddy.months import clamp_day, parse_month
from budgetbuddy.monthview import attach_kinds


@dataclass
class DayPoint:
    date: date
    month: str
    day: int
    checking: dict[int, int]
    debts: dict[int, int]
    debt_total: int

@dataclass
class Warning:
    kind: str
    start: str
    end: str
    label: str
    text: str
    entity_id: int | None = None
    detail: str = ''
    @property
    def message(self) -> str:
        """Display line, e.g. "Main Bank below $0, Jan 1–10 (lowest −$212.40)" (§7)."""
        return f"{self.text}, {self.label}" + (f" ({self.detail})" if self.detail else '')

@dataclass
class Payoff:
    entity_id: int
    name: str
    kind: str
    balance: int
    apr: str
    payment: int | None
    text: str
    interest_month: int = 0  # interest charged in the first projected month
    interest_total: int | None = 0  # interest until payoff / end month; None when it never pays off
    months_left: int | None = None  # payments until payoff; None if never / ended
    start_balance: int = 0  # balance as entered, on day 1 of its as-of month (§7 Payoff)
    end_balance: int = 0  # balance at the end of the horizon's last day (§7 Payoff)
    avg_paid: int = 0  # average payment really made per due day until payoff (§7 Payoff)
    payment_changes: bool = False  # the set payment differs on a later due day before payoff


@dataclass
class MonthSummary:
    """Money flow of one projected month (all cents)."""
    month: str
    income: int = 0
    bills: int = 0  # expenses paid from checking
    charged: int = 0  # expenses charged to cards
    debt_paid: int = 0  # card + loan payments actually made
    interest: int = 0  # interest added to cards + loans
    checking_end: int = 0
    checking_low: int = 0
    debt_end: int = 0

    @property
    def net(self) -> int:
        """Change in checking from income, bills and debt payments."""
        return self.income - self.bills - self.debt_paid

@dataclass
class Simulation:
    start: str
    horizon: int
    points: list[DayPoint] = field(default_factory=list)
    warnings: list[Warning] = field(default_factory=list)
    payoff: list[Payoff] = field(default_factory=list)
    checking_names: dict[int, str] = field(default_factory=dict)
    months: list[MonthSummary] = field(default_factory=list)
    start_checking: int = 0
    start_debt: int = 0

def _in_range(e: Entity, month: str) -> bool:
    return month >= e.start_month and (e.end_month is None or month <= e.end_month)

def _shown(e: Entity, month: str) -> bool:
    if not _in_range(e, month): return False
    if e.kind in ('checking','loan','card') or e.frequency != 'yearly': return True
    return (e.due_month if e.kind=='expense' else e.deposit_month) == int(month[5:7])

def _month_at(start: str, offset: int) -> str:
    y, m = map(int, start.split('-'))
    n = y * 12 + m - 1 + offset
    y, m = divmod(n, 12)
    return f'{y:04d}-{m+1:02d}'

def _date_label(a: date, b: date) -> str:
    if a == b: return f'{a:%b} {a.day}'
    if a.year == b.year and a.month == b.month: return f'{a:%b} {a.day}–{b.day}'
    if a.year == b.year and a.month != b.month: return f'{a:%b}–{b:%b} {b.year}'
    return f'{a:%b %Y}–{b:%b %Y}'

def _warnings_daily(kind, entity, records):
    out=[]
    if not records: return out
    records.sort(key=lambda x:x[0])
    group=[records[0]]
    for row in records[1:]:
        if (row[0]-group[-1][0]).days == 1: group.append(row)
        else: out.append(_daily_warning(kind,entity,group)); group=[row]
    out.append(_daily_warning(kind,entity,group)); return out

def _daily_warning(kind,e,rows):
    a,b=rows[0][0],rows[-1][0]
    if kind=='below_zero':
        worst=min(x[1] for x in rows); text=f'{e.name} below $0'; detail=f'lowest {format_money(worst).replace("-", "−")}'
    else:
        worst=max(x[1] for x in rows); text=f'{e.name} over its limit'; detail=f'highest {format_money(worst)}'
    return Warning(kind,a.isoformat(),b.isoformat(),_date_label(a,b),text,e.id,detail)

def _simulate(store, entities, start, count, *, chart_count=0, collect_warnings=False, anchors=None, final=None, paid=None):
    """``anchors`` (account id -> month): reset that account to its entered balance on day 1 of
    that month (flows before it don't count). ``final`` is filled with every balance at the end;
    ``paid`` with what each loan/card payment really was, {(id, month): cents} (capped at what's owed)."""
    anchors=anchors or {}
    months=[_month_at(start,i) for i in range(count)]
    checking={e.id:e.balance or 0 for e in entities if e.kind=='checking'}
    debts={e.id:e.balance or 0 for e in entities if e.kind in ('loan','card')}
    byid={e.id:e for e in entities}
    amounts={}; charges={}; payments={}
    for m in months:
        for e in entities:
            if e.kind in ('expense','income','loan','card'):
                amounts[e.id,m]=store.amount_in_effect(e.id,m) or 0
        for e in entities:
            if e.kind=='card':
                charges[e.id,m]=sum(amounts.get((x.id,m),0) for x in entities if x.kind=='expense' and x.pay_from==e.id and _shown(x,m))
                stored=store.amount_in_effect(e.id,m)
                payments[e.id,m]=charges[e.id,m] if stored is None else (stored or 0)
            elif e.kind=='loan': payments[e.id,m]=amounts.get((e.id,m),0)
    prev_due={e.id:e.balance or 0 for e in entities if e.kind in ('loan','card')}
    points=[]; daily={}; monthly=[]; payoffdata={e.id:[] for e in entities if e.kind in ('loan','card')}
    ledger={}
    for mi,m in enumerate(months):
        y,mo=map(int,m.split('-')); last=calendar.monthrange(y,mo)[1]
        led=ledger[m]=MonthSummary(m)
        low=None
        for day in range(1,last+1):
            dt=date(y,mo,day)
            if day==1:
                for e in entities:
                    if anchors.get(e.id)==m:
                        if e.kind=='checking': checking[e.id]=e.balance or 0
                        else: debts[e.id]=prev_due[e.id]=e.balance or 0
                for e in entities:
                    if e.kind=='card' and m>=e.start_month:
                        debts[e.id]=debts.get(e.id,0)+charges[e.id,m]; led.charged+=charges[e.id,m]
            for e in entities:
                if e.kind=='income' and _shown(e,m) and clamp_day(y,mo,e.deposit_day or 1)==day and e.deposit_to in checking:
                    checking[e.deposit_to]+=amounts[e.id,m]; led.income+=amounts[e.id,m]
            for e in entities:
                if e.kind=='expense' and _shown(e,m) and e.extra.get('pay_from_kind')=='checking' and clamp_day(y,mo,e.due_day or 1)==day and e.pay_from in checking:
                    checking[e.pay_from]-=amounts[e.id,m]; led.bills+=amounts[e.id,m]
            for e in entities:
                if e.kind not in ('loan','card') or m<e.start_month or clamp_day(y,mo,e.due_day or 1)!=day: continue
                bal=debts[e.id]
                first=(m==start or m==e.start_month or anchors.get(e.id)==m)
                if e.kind=='loan': interest=interest_cents(max(bal,0),e.apr or '0')
                elif first:
                    p=payments[e.id,m]
                    interest=0 if (e.balance or 0)<=0 or p >= (e.balance or 0)+charges[e.id,m] else interest_cents(max(e.balance or 0,0),e.apr or '0')
                else: interest=interest_cents(max(prev_due.get(e.id,0),0),e.apr or '0')
                bal+=interest; pay=max(0,min(payments[e.id,m],bal)) if bal>0 else 0
                led.interest+=interest
                if e.end_month is None or m<=e.end_month:
                    if e.pay_from in checking: checking[e.pay_from]-=pay
                    bal-=pay; led.debt_paid+=pay
                    if paid is not None: paid[e.id,m]=pay
                debts[e.id]=bal; prev_due[e.id]=bal
                made=pay if e.end_month is None or m<=e.end_month else 0
                payoffdata[e.id].append((m,bal, payments[e.id,m],interest,charges.get((e.id,m),0),made))
            for e in entities:
                if e.kind=='card' and m>=e.start_month and e.card_limit and debts.get(e.id,0)>e.card_limit:
                    daily.setdefault(('over_limit',e.id),[]).append((dt,debts[e.id]))
            for e in entities:
                if e.kind=='checking' and m>=e.start_month and checking[e.id]<0: daily.setdefault(('below_zero',e.id),[]).append((dt,checking[e.id]))
            if collect_warnings:
                for e in entities:
                    if e.kind in ('expense','income','loan','card') and _in_range(e,m):
                        acc=byid.get(e.pay_from if e.kind in ('expense','loan','card') else e.deposit_to)
                        if acc and acc.end_month and m>acc.end_month:
                            monthly.append(('ended_account',e.id,m,e,acc))
            total=sum(v for k,v in checking.items() if m>=byid[k].start_month)
            low=total if low is None else min(low,total)
            if mi<chart_count:
                cd={e.id:checking[e.id] for e in entities if e.kind=='checking' and _in_range(e,m)}
                dd={e.id:debts[e.id] for e in entities if e.kind in ('loan','card') and _in_range(e,m)}
                points.append(DayPoint(dt,m,day,cd,dd,sum(dd.values())))
        led.checking_end=sum(v for k,v in checking.items() if m>=byid[k].start_month)
        led.checking_low=low if low is not None else led.checking_end
        led.debt_end=sum(v for k,v in debts.items() if _in_range(byid[k],m))
    if final is not None: final.update(checking); final.update(debts)
    return points,daily,monthly,payoffdata,amounts,charges,payments,ledger

def _anchor(e: Entity) -> str:
    return max(e.balance_as_of or e.start_month, e.start_month)

def rolled_balances(store, month: str, *, skip=()) -> dict[int, int]:
    """Account balances on day 1 of ``month``, carried forward from each balance's as-of month.

    Each account starts from its entered balance on day 1 of its as-of month (or its start
    month, if later) and every income, bill, card charge, payment and interest after that is
    applied up to the end of the month before ``month``. Only accounts whose as-of month is
    before ``month`` are returned; the rest keep their entered balance. Ids in ``skip`` too.
    """
    month=parse_month(month, bounded=False)
    entities=[attach_kinds(store,e) for e in store.entities()]
    anchors={e.id:_anchor(e) for e in entities if e.kind in ('checking','loan','card') and e.id not in skip and _anchor(e)<month}
    if not anchors: return {}
    first=min(anchors.values()); y0,m0=map(int,first.split('-')); y1,m1=map(int,month.split('-'))
    final: dict[int,int]={}
    _simulate(store,entities,first,(y1-y0)*12+m1-m0,anchors=anchors,final=final)
    return {k:final[k] for k in anchors}

def payments_made(store, month: str) -> dict[int, int]:
    """What each loan and card payment in ``month`` really comes to: the set payment, capped at
    what the account owes on its due day (as Projections pays it). Only accounts whose balance
    is entered as of ``month`` or earlier, and only payments that differ from the set amount.
    A loan entered at $0 keeps its payment: that's a balance not entered yet (sheet import)."""
    month=parse_month(month, bounded=False)
    entities=[attach_kinds(store,e) for e in store.entities()]
    anchors={e.id:_anchor(e) for e in entities if e.kind in ('checking','loan','card') and _anchor(e)<=month}
    debts=[e for e in entities if e.kind in ('loan','card') and e.id in anchors and _in_range(e,month)
           and (e.kind=='card' or (e.balance or 0)>0)]
    if not debts: return {}
    first=min(anchors.values()); y0,m0=map(int,first.split('-')); y1,m1=map(int,month.split('-'))
    paid: dict[tuple[int,str],int]={}
    out=_simulate(store,entities,first,(y1-y0)*12+m1-m0+1,anchors=anchors,paid=paid)
    payments=out[6]
    return {e.id:paid.get((e.id,month),0) for e in debts if paid.get((e.id,month),0)!=payments.get((e.id,month),0)}

def balance_at(store, ent: Entity, month: str) -> int | None:
    """``ent``'s balance on day 1 of ``month`` (carried forward from its as-of month)."""
    if ent.balance is None: return None
    return rolled_balances(store, month).get(ent.id, ent.balance)

def _average_paid(rows: list[tuple]) -> int:
    """Return the average payment really made per due day, in whole cents (half up).

    Args:
        rows: payoff-run rows up to payoff (or the whole run); index 5 is what was paid.

    Returns:
        0 for no rows. Shown beside the set payment so a payment that changes later in
        the run (a later amount row, or Auto following card charges) still adds up (§7).
    """
    if not rows: return 0
    total=sum(r[5] for r in rows)
    return (2*total+len(rows))//(2*len(rows))

def _group_monthly(records, kind):
    out=[]
    for eid, e, acc, vals in records:
        vals=sorted(set(vals)); groups=[]
        for m in vals:
            if groups and _month_at(groups[-1][-1],1)==m: groups[-1].append(m)
            else: groups.append([m])
        for g in groups:
            a,b=g[0],g[-1]; ay,am=map(int,a.split('-')); by,bm=map(int,b.split('-'))
            label=f'{calendar.month_abbr[am]} {ay}' if a==b else (f'{calendar.month_abbr[am]}–{calendar.month_abbr[bm]} {by}' if ay==by else f'{calendar.month_abbr[am]} {ay}–{calendar.month_abbr[bm]} {by}')
            if kind=='override_below_auto':
                txt=f'{e.name} payment is below its charges'
            else:
                txt=f'{e.name} pays from {acc.name}, which has ended'
            out.append(Warning(kind,a,b,label,txt,eid))
    return out

class ScratchStore:
    """A What-if scratch copy (§7): reads come from ``store`` with edits on top.

    ``amounts`` maps entity id -> (effective month, cents or None for card auto);
    the edit applies from that month until the entity's next stored row, exactly
    like an ``amount_history`` row would. ``balances`` maps account id -> cents.
    Nothing is written to ``store``.
    """

    def __init__(self, store: Store, amounts: dict[int, tuple[str, int | None]] | None = None,
                 balances: dict[int, int] | None = None) -> None:
        self.store = store
        self.amounts = dict(amounts or {})
        self.balances = dict(balances or {})

    def entities(self) -> list[Entity]:
        out = self.store.entities()
        for e in out:
            if e.id in self.balances:
                e.balance = self.balances[e.id]
        return out

    def next_row_month(self, entity_id: int, month: str) -> str | None:
        row = self.store.conn.execute(
            "SELECT MIN(effective_month) FROM amount_history WHERE entity_id = ? AND effective_month > ?",
            (entity_id, month),
        ).fetchone()
        return row[0] if row else None

    def amount_in_effect(self, entity_id: int, month: str) -> int | None:
        edit = self.amounts.get(entity_id)
        if edit is not None and month >= edit[0]:
            later = self.next_row_month(entity_id, edit[0])
            if later is None or month < later:
                return edit[1]
        return self.store.amount_in_effect(entity_id, month)

    def __getattr__(self, name):
        return getattr(self.store, name)


def simulate(store: Store | ScratchStore, start_month: str, horizon: int, *, payoff: bool=True) -> Simulation:
    start=parse_month(start_month)
    if horizon<1: raise ValueError('horizon must be positive')
    entities=[attach_kinds(store,e) for e in store.entities()]
    # Start from balances carried forward to the projection start; a What-if balance edit is
    # the start balance as typed.
    rolled=rolled_balances(store,start,skip=getattr(store,'balances',{}))
    # Keep the entered balances before carrying forward: the Payoff list shows them as Start.
    entered={e.id:e.balance or 0 for e in entities}
    for e in entities:
        if e.id in rolled: e.balance=rolled[e.id]
    ending: dict[int,int]={}
    points,daily,monthly,pdata,_amounts,charges,payments,ledger=_simulate(store,entities,start,horizon,chart_count=horizon,collect_warnings=True,final=ending)
    sim=Simulation(start,horizon,points,[],[],{e.id:e.name for e in entities if e.kind=='checking' and any(_in_range(e,_month_at(start,i)) for i in range(horizon))})
    sim.months=list(ledger.values())
    sim.start_checking=sum(e.balance or 0 for e in entities if e.kind=='checking' and _in_range(e,start))
    sim.start_debt=sum(e.balance or 0 for e in entities if e.kind in ('loan','card') and _in_range(e,start))
    for (kind,eid),rows in daily.items(): sim.warnings.extend(_warnings_daily(kind,next(e for e in entities if e.id==eid),rows))
    ended={}
    for kind,eid,m,e,acc in monthly: ended.setdefault((eid,acc.id),[e,acc,[]])[2].append(m)
    sim.warnings.extend(_group_monthly([(eid,*v) for (eid,_),v in ended.items()],'ended_account'))
    for e in entities:
        if e.kind!='card': continue
        vals=[]
        for i in range(horizon):
            m=_month_at(start,i)
            if _in_range(e,m) and (not e.end_month or m<=e.end_month) and store.amount_in_effect(e.id,m) is not None and charges.get((e.id,m),0)>store.amount_in_effect(e.id,m): vals.append(m)
        if vals: sim.warnings.extend(_group_monthly([(e.id,e,None,vals)],'override_below_auto'))
    sim.warnings.sort(key=lambda w:(w.start,w.text))
    if payoff:
        _, _, _, pdata, _, _, _, _ = _simulate(store, entities, start, 360)
        for e in sorted((x for x in entities if x.kind in ('loan','card') and any(_in_range(x,_month_at(start,i)) for i in range(horizon))),key=lambda x:(0 if x.kind=='loan' else 1,x.name.casefold())):
            bal=e.balance or 0; payment=payments.get((e.id,max(start,e.start_month)),0)
            # Cases 2-4 ignore an end_month after the run's last month (§7).
            end=e.end_month if e.end_month and e.end_month<=_month_at(start,359) else None
            rows=[r for r in pdata[e.id] if end is None or r[0]<=end]
            if e.kind=='loan' and bal<=0: text='Paid off'
            elif e.kind=='card' and bal<=0 and all(r[1]<=0 for r in rows): text='Paid in full'
            else:
                positive=bal>0
                reached=None
                for m,b,*_ in rows:
                    if b<=0 and (e.kind!='card' or bal>0 or positive): reached=m; break
                    if b>0: positive=True
                if reached: text=reached
                elif end: text=f'Ended {end}'
                elif rows and all(r[2] <= (r[3] if e.kind=='loan' else r[3]+r[4]) for r in rows): text='Never (payment ≤ interest)'
                else: text='> 30 years'
            upto=[r for r in rows if not (text[:1].isdigit() and r[0]>text)]
            months_left=len(upto) if text[:1].isdigit() else None
            sim.payoff.append(Payoff(e.id,e.name,e.kind,bal,e.apr or '0',payment,text,
                                     rows[0][3] if rows else 0,
                                     None if text.startswith(('Never','>')) else sum(r[3] for r in upto),months_left,
                                     start_balance=entered[e.id],end_balance=ending.get(e.id,bal),
                                     avg_paid=_average_paid(upto),
                                     payment_changes=any(r[2]!=payment for r in upto)))
    return sim
