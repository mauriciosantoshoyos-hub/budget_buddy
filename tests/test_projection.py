import os
import tempfile
import unittest
from pathlib import Path
from datetime import date

from budgetbuddy.db import create_new_db
from budgetbuddy.model import Store
from budgetbuddy.projection import simulate

class ProjectionTests(unittest.TestCase):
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
        sim=simulate(self.store,'2026-01',1)
        self.assertFalse(any(w.kind=='below_zero' for w in sim.warnings)); self.assertEqual(sim.points[0].checking[c.id],0); self.assertEqual(sim.points[0].date,date(2026,1,1)); self.assertEqual(sim.points[0].debt_total,0)
    def test_loan_interest_and_payment_cap(self):
        c=self.checking(balance=100000); l=self.store.add_entity({'type_id':self._type('Loan').id,'name':'Car','start_month':'2026-01','balance':100000,'balance_as_of':'2026-01','apr':'12','due_day':1,'pay_from':c.id,'amount':200000})
        p=simulate(self.store,'2026-01',1).points[0]; self.assertEqual(p.debts[l.id],0); self.assertEqual(p.checking[c.id],-1000)
    def test_late_join_and_account_hidden_after_end(self):
        c=self.checking(start='2026-02',balance=50,end='2026-02'); pts=simulate(self.store,'2026-01',3,payoff=False).points
        self.assertNotIn(c.id,pts[0].checking); self.assertIn(c.id,pts[31].checking); self.assertNotIn(c.id,pts[-1].checking)
    def test_below_zero_grouped_per_account_with_worst_balance(self):
        c=self.checking(balance=-100); sim=simulate(self.store,'2026-01',1,payoff=False); w=[x for x in sim.warnings if x.kind=='below_zero']
        self.assertEqual(len(w),1); self.assertEqual((w[0].start,w[0].end),('2026-01-01','2026-01-31')); self.assertIn('lowest −$1.00',w[0].text)
    def test_yearly_items_and_year_rollover(self):
        c=self.checking(); self.store.add_entity({'type_id':self._type('Yearly Income').id,'name':'Bonus','start_month':'2999-12','amount':1000,'deposit_day':1,'deposit_month':12,'deposit_to':c.id})
        sim=simulate(self.store,'2999-12',2,payoff=False); self.assertEqual(sim.points[0].checking[c.id],1000); self.assertEqual(sim.points[-1].month,'3000-01')
    def test_horizon_includes_start_month(self):
        self.checking(); sim=simulate(self.store,'2026-01',3,payoff=False); self.assertEqual({p.month for p in sim.points},{'2026-01','2026-02','2026-03'})
    def test_card_first_month_interest_rule(self):
        c=self.checking(balance=100000); card=self.store.add_entity({'type_id':self._type('Credit Card').id,'name':'Card','start_month':'2026-01','balance':10000,'balance_as_of':'2026-01','apr':'12','due_day':1,'pay_from':c.id,'amount':0})
        # Override is zero, no charge: first-month interest is charged.
        self.assertEqual(simulate(self.store,'2026-01',1,payoff=False).points[0].debts[card.id],10100)

if __name__=='__main__': unittest.main()
