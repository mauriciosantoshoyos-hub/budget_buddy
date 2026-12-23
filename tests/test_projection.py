import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

from budgetbuddy.db import create_new_db
from budgetbuddy.model import Store
from budgetbuddy.projection import balance_at, rolled_balances, simulate
from budgetbuddy.snapshot import load, with_edits


class ProjectionTests(unittest.TestCase):
    def test_balance_rolls_forward_from_as_of(self):
        c=self.checking(balance=50000)
        self.store.add_entity({'type_id':self._type('Monthly Income').id,'name':'Pay','start_month':'2026-01','amount':300000,'deposit_day':15,'deposit_to':c.id})
        self.store.add_entity({'type_id':self._type('Monthly Expense').id,'name':'Rent','start_month':'2026-01','amount':200000,'due_day':1,'pay_from':c.id})
        loan=self.store.add_entity({'type_id':self._type('Loan').id,'name':'Car','start_month':'2026-01','balance':120000,'balance_as_of':'2026-01','apr':'0','due_day':10,'pay_from':c.id,'amount':50000})
        self.assertEqual(rolled_balances(load(self.store),'2026-01'),{})  # as-of month: entered balance
        rolled=rolled_balances(load(self.store),'2026-04')  # Jan, Feb: +3000 -2000 -500; Mar: last $200 of the loan
        self.assertEqual(rolled[c.id],50000+2*(300000-200000-50000)+(300000-200000-20000))
        self.assertEqual(rolled[loan.id],0)  # paid off in March
        sim=simulate(load(self.store),'2026-04',1)
        self.assertEqual(sim.start_checking,rolled[c.id])
        self.assertEqual(sim.points[0].checking[c.id],rolled[c.id]-200000)  # Apr 1 rent
        # Re-entering a real balance later re-anchors from that month.
        self.store.update_entity(c.id,{'balance':1000,'balance_as_of':'2026-03'},selected_month='2026-03')
        self.assertEqual(rolled_balances(load(self.store),'2026-04')[c.id],1000+300000-200000-20000)  # last $200 of the loan
        self.assertEqual(balance_at(load(self.store),self.store.entity(c.id),'2026-02'),1000)  # before as-of: entered
        self.assertEqual(balance_at(load(self.store),self.store.entity(c.id),'2026-03'),1000)
    def test_balance_rolls_from_each_accounts_own_as_of(self):
        a=self.checking('A',balance=100); b=self.checking('B',balance=7)
        self.store.update_entity(b.id,{'balance':700,'balance_as_of':'2026-03'},selected_month='2026-03')
        self.store.add_entity({'type_id':self._type('Monthly Income').id,'name':'PayB','start_month':'2026-01','amount':10,'deposit_day':1,'deposit_to':b.id})
        rolled=rolled_balances(load(self.store),'2026-05')
        self.assertEqual(rolled[a.id],100)
        self.assertEqual(rolled[b.id],700+2*10)  # Mar and Apr only
    def test_whatif_balance_edit_is_the_start_balance(self):
        c=self.checking(balance=100)
        self.store.add_entity({'type_id':self._type('Monthly Income').id,'name':'Pay','start_month':'2026-01','amount':10,'deposit_day':1,'deposit_to':c.id})
        self.assertEqual(simulate(with_edits(load(self.store),{},{c.id:5}),'2026-03',1,payoff=False,typed={c.id}).start_checking,5)
        self.assertEqual(simulate(load(self.store),'2026-03',1,payoff=False).start_checking,120)
    def test_month_tab_and_f2_use_the_carried_balance(self):
        from budgetbuddy import inline
        from budgetbuddy.monthview import build_month
        c=self.checking(balance=50000)
        self.store.add_entity({'type_id':self._type('Monthly Income').id,'name':'Pay','start_month':'2026-01','amount':300000,'deposit_day':15,'deposit_to':c.id})
        self.store.add_entity({'type_id':self._type('Monthly Expense').id,'name':'Rent','start_month':'2026-01','amount':200000,'due_day':1,'pay_from':c.id})
        def row(m):
            r=build_month(load(self.store),m).rows['checking'][0]; return r.amount_cents,r.detail
        self.assertEqual(row('2026-01'),(50000,'as of 2026-01'))
        self.assertEqual(row('2026-03'),(250000,'carried from 2026-01'))  # +$1000 a month
        ent=self.store.entity(c.id)
        self.assertEqual(inline.start_editor(load(self.store),ent,'amount','2026-03').text,'$2,500.00')
        self.assertFalse(inline.save(self.store,ent.id,'amount','2500','2026-03',lambda: None).changed)  # unchanged: no re-anchor
        self.assertEqual(self.store.entity(c.id).balance_as_of,'2026-01')
        self.assertTrue(inline.save(self.store,ent.id,'amount','900','2026-03',lambda: None).changed)  # the real balance
        self.assertEqual(row('2026-03'),(90000,'as of 2026-03'))
        self.assertEqual(row('2026-05'),(290000,'carried from 2026-03'))
        totals=build_month(load(self.store),'2026-05').totals
        self.assertEqual((totals.checking,totals.sections['spent_from_checking']),(290000,200000))  # Rent subtotal
    def test_payment_capped_at_what_is_owed_and_end_checking_matches_next_month(self):
        from budgetbuddy.monthview import build_month
        c=self.checking(balance=100000)
        self.store.add_entity({'type_id':self._type('Monthly Income').id,'name':'Pay','start_month':'2026-01','amount':300000,'deposit_day':15,'deposit_to':c.id})
        card=self.store.add_entity({'type_id':self._type('Credit Card').id,'name':'QS','start_month':'2026-01','balance':0,'balance_as_of':'2026-01','apr':'20','due_day':20,'pay_from':c.id,'amount':35000})
        self.store.add_entity({'type_id':self._type('Monthly Expense').id,'name':'Gas','start_month':'2026-01','amount':34255,'due_day':3,'pay_from':card.id})
        loan=self.store.add_entity({'type_id':self._type('Loan').id,'name':'Car','start_month':'2026-01','balance':60000,'balance_as_of':'2026-01','apr':'0','due_day':10,'pay_from':c.id,'amount':50000})
        def card_row(m):
            r=next(r for r in build_month(load(self.store),m).rows['credit_cards'] if r.entity.id==card.id); return r.amount_cents,r.detail
        self.assertEqual(card_row('2026-01'),(34255,'auto $342.55 · owes $342.55 of $350.00'))
        loan_row=lambda m: next(r for r in build_month(load(self.store),m).rows['loans'] if r.entity.id==loan.id)
        self.assertEqual(loan_row('2026-01').amount_cents,50000)
        self.assertEqual((loan_row('2026-02').amount_cents,loan_row('2026-02').detail),(10000,'$100.00 · last payment $100.00'))
        for m,nxt in (('2026-01','2026-02'),('2026-02','2026-03'),('2026-03','2026-04')):
            t=build_month(load(self.store),m).totals
            self.assertEqual(t.end_checking,t.checking+t.income-t.expenses)
            self.assertEqual(t.end_checking,build_month(load(self.store),nxt).totals.checking,m)
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        os.environ['XDG_DATA_HOME']=str(Path(self.tmp.name)/'data')
        os.environ['XDG_CONFIG_HOME']=str(Path(self.tmp.name)/'config')
        os.environ['XDG_STATE_HOME']=str(Path(self.tmp.name)/'state')
        self.conn=create_new_db(); self.store=Store(self.conn)
    def tearDown(self): self.conn.close()
    def _type(self,name): return next(t for t in self.store.types() if t.name==name)
    def checking(self,name='Main',balance=0,start='2026-01',end=None):
        return self.store.add_entity({'type_id':self._type('Checking Account').id,'name':name,'start_month':start,'end_month':end,'balance':balance,'balance_as_of':start})
    def test_income_before_bill_and_daily_point_contract(self):
        c=self.checking(); self.store.add_entity({'type_id':self._type('Monthly Income').id,'name':'Pay','start_month':'2026-01','amount':10000,'deposit_day':1,'deposit_to':c.id}); self.store.add_entity({'type_id':self._type('Monthly Expense').id,'name':'Bill','start_month':'2026-01','amount':10000,'due_day':1,'pay_from':c.id})
        sim=simulate(load(self.store),'2026-01',1)
        self.assertFalse(any(w.kind=='below_zero' for w in sim.warnings)); self.assertEqual(sim.points[0].checking[c.id],0); self.assertEqual(sim.points[0].date,date(2026,1,1)); self.assertEqual(sim.points[0].debt_total,0)
    def test_loan_interest_and_payment_cap(self):
        c=self.checking(balance=100000); l=self.store.add_entity({'type_id':self._type('Loan').id,'name':'Car','start_month':'2026-01','balance':100000,'balance_as_of':'2026-01','apr':'12','due_day':1,'pay_from':c.id,'amount':200000})
        p=simulate(load(self.store),'2026-01',1).points[0]; self.assertEqual(p.debts[l.id],0); self.assertEqual(p.checking[c.id],-1000)
    def test_late_join_and_account_hidden_after_end(self):
        c=self.checking(start='2026-02',balance=50,end='2026-02'); pts=simulate(load(self.store),'2026-01',3,payoff=False).points
        self.assertNotIn(c.id,pts[0].checking); self.assertIn(c.id,pts[31].checking); self.assertNotIn(c.id,pts[-1].checking)
    def test_below_zero_grouped_per_account_with_worst_balance(self):
        self.checking(balance=-100); sim=simulate(load(self.store),'2026-01',1,payoff=False); w=[x for x in sim.warnings if x.kind=='below_zero']
        self.assertEqual(len(w),1); self.assertEqual((w[0].start,w[0].end),('2026-01-01','2026-01-31')); self.assertIn('lowest −$1.00',w[0].message); self.assertEqual(w[0].text,'Main below $0')
    def test_yearly_items_and_year_rollover(self):
        c=self.checking(); self.store.add_entity({'type_id':self._type('Yearly Income').id,'name':'Bonus','start_month':'2999-12','amount':1000,'deposit_day':1,'deposit_month':12,'deposit_to':c.id})
        sim=simulate(load(self.store),'2999-12',2,payoff=False); self.assertEqual(sim.points[0].checking[c.id],1000); self.assertEqual(sim.points[-1].month,'3000-01')
    def test_horizon_includes_start_month(self):
        self.checking(); sim=simulate(load(self.store),'2026-01',3,payoff=False); self.assertEqual({p.month for p in sim.points},{'2026-01','2026-02','2026-03'})
    def test_month_summary_money_flow(self):
        c=self.checking(balance=50000)
        self.store.add_entity({'type_id':self._type('Monthly Income').id,'name':'Pay','start_month':'2026-01','amount':300000,'deposit_day':15,'deposit_to':c.id})
        self.store.add_entity({'type_id':self._type('Monthly Expense').id,'name':'Bill','start_month':'2026-01','amount':80000,'due_day':1,'pay_from':c.id})
        card=self.store.add_entity({'type_id':self._type('Credit Card').id,'name':'Card','start_month':'2026-01','balance':0,'balance_as_of':'2026-01','apr':'0','due_day':20,'pay_from':c.id,'amount':None})
        self.store.add_entity({'type_id':self._type('Monthly Expense').id,'name':'Netflix','start_month':'2026-01','amount':1500,'due_day':5,'pay_from':card.id})
        self.store.add_entity({'type_id':self._type('Loan').id,'name':'Car','start_month':'2026-01','balance':120000,'balance_as_of':'2026-01','apr':'12','due_day':10,'pay_from':c.id,'amount':50000})
        sim=simulate(load(self.store),'2026-01',2)
        jan,feb=sim.months
        self.assertEqual((jan.month,jan.income,jan.bills,jan.charged),('2026-01',300000,80000,1500))
        self.assertEqual(jan.interest,1200)  # 1% of the loan
        self.assertEqual(jan.debt_paid,50000+1500)  # loan payment + card statement in full
        self.assertEqual(jan.net,300000-80000-51500)
        self.assertEqual(jan.checking_low,50000-80000-50000)  # after bill and loan, before pay
        self.assertEqual(jan.checking_end,50000+jan.net)
        self.assertEqual(jan.debt_end,120000+1200-50000)
        self.assertEqual(feb.checking_end,jan.checking_end+feb.net)
        self.assertEqual((sim.start_checking,sim.start_debt),(50000,120000))
        car=next(x for x in sim.payoff if x.name=='Car')
        self.assertEqual((car.months_left,car.interest_month),(3,1200))
        self.assertEqual(car.interest_total,1200+712+219)
    def test_payoff_start_current_end_balances(self):
        c=self.checking(balance=100000)
        loan=self.store.add_entity({'type_id':self._type('Loan').id,'name':'Car','start_month':'2026-01','balance':120000,'balance_as_of':'2026-01','apr':'0','due_day':10,'pay_from':c.id,'amount':20000})
        p=next(x for x in simulate(load(self.store),'2026-03',2).payoff if x.entity_id==loan.id)
        # Start = entered (Jan), Current = carried to the projection start (Jan, Feb paid),
        # End = after the last day of the horizon (Mar, Apr paid).
        self.assertEqual((p.start_balance,p.balance,p.end_balance),(120000,80000,40000))
    def test_payoff_average_paid_when_payment_changes(self):
        c=self.checking(balance=1000000)
        card=self.store.add_entity({'type_id':self._type('Credit Card').id,'name':'Card','start_month':'2026-01','balance':100000,'balance_as_of':'2026-01','apr':'12','due_day':15,'pay_from':c.id,'amount':10000})
        self.store.set_amount(card.id,'2026-02',60000); self.conn.commit()
        p=simulate(load(self.store),'2026-01',3).payoff[0]
        # Jan: 1000 + 10.00 - 100 = 910.00; Feb: + 9.10 - 600 = 319.10; Mar: + 3.19, last 322.29 paid.
        self.assertEqual((p.text,p.months_left,p.interest_total),('2026-03',3,1000+910+319))
        self.assertEqual((p.payment,p.payment_changes),(10000,True))
        self.assertEqual(p.avg_paid,34076)  # (100 + 600 + 322.29) / 3, half up
        flat=self.store.add_entity({'type_id':self._type('Loan').id,'name':'Flat','start_month':'2026-01','balance':30000,'balance_as_of':'2026-01','apr':'0','due_day':1,'pay_from':c.id,'amount':10000})
        q=next(x for x in simulate(load(self.store),'2026-01',3).payoff if x.entity_id==flat.id)
        self.assertEqual((q.payment_changes,q.avg_paid,q.months_left),(False,10000,3))
    def test_payoff_never_has_no_interest_total(self):
        c=self.checking(balance=100000)
        self.store.add_entity({'type_id':self._type('Loan').id,'name':'Big','start_month':'2026-01','balance':1000000,'balance_as_of':'2026-01','apr':'12','due_day':1,'pay_from':c.id,'amount':5000})
        big=simulate(load(self.store),'2026-01',1).payoff[0]
        self.assertTrue(big.text.startswith('Never')); self.assertIsNone(big.interest_total); self.assertIsNone(big.months_left)
    def test_card_first_month_interest_rule(self):
        c=self.checking(balance=100000); card=self.store.add_entity({'type_id':self._type('Credit Card').id,'name':'Card','start_month':'2026-01','balance':10000,'balance_as_of':'2026-01','apr':'12','due_day':1,'pay_from':c.id,'amount':0})
        # Override is zero, no charge: first-month interest is charged.
        self.assertEqual(simulate(load(self.store),'2026-01',1,payoff=False).points[0].debts[card.id],10100)

    # --- payoff run, spec §7 cases 1-6 -----------------------------------
    def loan(self,c,balance,apr,payment,end=None,start='2026-01'):
        return self.store.add_entity({'type_id':self._type('Loan').id,'name':f'L{balance}{apr}{payment}{end}','start_month':start,'end_month':end,
            'balance':balance,'balance_as_of':start,'apr':apr,'due_day':1,'pay_from':c.id,'amount':payment})
    def card(self,c,balance,amount,apr='0'):
        return self.store.add_entity({'type_id':self._type('Credit Card').id,'name':'Card','start_month':'2026-01','balance':balance,
            'balance_as_of':'2026-01','apr':apr,'due_day':1,'pay_from':c.id,'amount':amount})
    def charge(self,card,amount):
        self.store.add_entity({'type_id':self._type('Monthly Expense').id,'name':'Charge','start_month':'2026-01','amount':amount,'due_day':1,'pay_from':card.id})
    def payoff(self,eid,start='2026-01'):
        return next(p for p in simulate(load(self.store),start,3).payoff if p.entity_id==eid).text
    def test_payoff_case1_paid_off(self):
        c=self.checking(); self.assertEqual(self.payoff(self.loan(c,0,'5',100).id),'Paid off')
    def test_payoff_case2_paid_in_full(self):
        c=self.checking(); k=self.card(c,0,None); self.charge(k,5000)
        self.assertEqual(self.payoff(k.id),'Paid in full')
    def test_payoff_case3_month(self):
        c=self.checking(); self.assertEqual(self.payoff(self.loan(c,100000,'0',25000).id),'2026-04')
    def test_payoff_case3_card_entered_at_zero_needs_positive_first(self):
        c=self.checking(); k=self.card(c,0,3000); self.charge(k,5000)
        self.store.update_entity(k.id,{'amount':20000},selected_month='2026-02')
        self.assertEqual(self.payoff(k.id),'2026-02')
        w=[x for x in simulate(load(self.store),'2026-01',3,payoff=False).warnings if x.kind=='override_below_auto']
        self.assertEqual([(x.start,x.end,x.text) for x in w],[('2026-01','2026-01','Card payment is below its charges')])
    def test_payoff_case4_ended(self):
        c=self.checking(); self.assertEqual(self.payoff(self.loan(c,100000,'0',25000,end='2026-02').id),'Ended 2026-02')
    def test_payoff_case5_never(self):
        c=self.checking(); self.assertEqual(self.payoff(self.loan(c,100000,'12',1000).id),'Never (payment ≤ interest)')
    def test_payoff_case5_ignores_end_month_past_run(self):
        c=self.checking(); self.assertEqual(self.payoff(self.loan(c,100000,'12',1000,end='2999-12').id),'Never (payment ≤ interest)')
    def test_payoff_case6_over_30_years(self):
        c=self.checking(); self.assertEqual(self.payoff(self.loan(c,100000,'12',1001).id),'> 30 years')
    def test_payoff_in_360th_month(self):
        # 0% APR, 359 payments of 1 leave 1 cent: cleared in the 360th month.
        c=self.checking(); l=self.loan(c,360,'0',1); self.assertEqual(self.payoff(l.id),'2055-12')
    def test_payoff_lists_payment_from_debt_start(self):
        c=self.checking(); l=self.loan(c,10000,'0',2500,start='2026-02')
        p=next(p for p in simulate(load(self.store),'2026-01',3).payoff if p.entity_id==l.id)
        self.assertEqual((p.payment,p.text),(2500,'2026-05'))
    def test_payoff_skips_debt_outside_horizon(self):
        c=self.checking(); l=self.loan(c,10000,'0',2500,start='2027-01')
        self.assertFalse([p for p in simulate(load(self.store),'2026-01',3).payoff if p.entity_id==l.id])

    def test_amounts_continue_past_year_2999(self):
        c=self.checking(start='2999-12'); self.store.add_entity({'type_id':self._type('Monthly Income').id,'name':'Pay','start_month':'2999-12','amount':500,'deposit_day':1,'deposit_to':c.id})
        sim=simulate(load(self.store),'2999-12',3,payoff=False); self.assertEqual(sim.points[-1].checking[c.id],1500)

    def test_ended_debt_keeps_accruing_interest_without_payments(self):
        c=self.checking(balance=100000); l=self.loan(c,100000,'12',10000,end='2026-01')
        pts=simulate(load(self.store),'2026-01',2,payoff=False).points
        feb=[p for p in pts if p.month=='2026-02'][-1]
        self.assertNotIn(l.id,feb.debts)  # hidden from charts after end_month
        self.assertEqual(feb.checking[c.id],100000-10000)  # no February payment
    def test_ended_debt_interest_continues_in_payoff_run(self):
        c=self.checking(balance=100000); l=self.loan(c,100000,'12',10000,end='2026-01')
        sim=simulate(load(self.store),'2026-01',2)
        self.assertEqual(next(p for p in sim.payoff if p.entity_id==l.id).text,'Ended 2026-01')
    def test_no_below_zero_warning_before_account_starts(self):
        self.checking(balance=-100,start='2026-03'); sim=simulate(load(self.store),'2026-01',3,payoff=False)
        w=[x for x in sim.warnings if x.kind=='below_zero']
        self.assertEqual([(x.start,x.end) for x in w],[('2026-03-01','2026-03-31')])
    def test_card_at_zero_positive_only_after_end_month_is_paid_in_full(self):
        c=self.checking(balance=100000)
        k=self.store.add_entity({'type_id':self._type('Credit Card').id,'name':'Card','start_month':'2026-01','end_month':'2026-03','balance':0,
            'balance_as_of':'2026-01','apr':'0','due_day':1,'pay_from':c.id,'amount':None})
        self.charge(k,5000)
        self.assertEqual(self.payoff(k.id),'Paid in full')

if __name__=='__main__': unittest.main()
