"""Synthetic tests. No real tasks, services, or benchmark verdicts."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import arbitration_select as select
import arbitration_specs as specs
from cegis_partner import Partner
import test_upgrade as fixture


class Arbitration(unittest.TestCase):
    def test_malformed_answer_gets_diagnostic_without_rtl(self):
        item = dict(header=fixture.HEADER, question='Pack a ceramic stamp.')
        model, msg = specs.parse(item,False,'not_a_signal','stop')
        self.assertIsNone(model)
        self.assertTrue(msg)
        q = specs.repair_prompt(item,False,1,None,'not_a_signal',msg)
        self.assertIn('Lean diagnostic',q)
        self.assertNotIn(fixture.CODE,q)
        self.assertIn('not_a_signal',q)

    def test_arbitration_is_fail_closed(self):
        def policy(**kw):
            args = dict(law='absent', witness=True, replayed=True, before=.95, after=.80,
                        regressions=0, python_support=False, justified=False)
            return select.verdict(**(args|kw))
        self.assertEqual(policy(), 'reject')
        self.assertEqual(policy(law='partial'), 'reject')
        self.assertEqual(policy(law='partial',justified=True), 'dispute')
        self.assertEqual(policy(law='conflict',after=1.), 'reject')
        self.assertEqual(policy(law='proved',regressions=1), 'complete_law')
        self.assertEqual(policy(law='proved',replayed=False), 'reject')
        self.assertEqual(policy(law='proved',after=None), 'reject')
        self.assertEqual(policy(python_support=True), 'witness')
        self.assertEqual(policy(python_support=True,regressions=1), 'reject')
        self.assertEqual(policy(witness=False,after=.95), 'reject')

    def test_property_must_cover_disagreement(self):
        prop = dict(status='partial',output='z',when={'enable':1},cycle=None)
        w = dict(inputs={'enable':1,'p':2},spec={'z':7,'q':4},rtl={'z':1,'q':4})
        self.assertTrue(select.disputed(prop,'expr',w))
        self.assertFalse(select.disputed(prop,'expr',dict(w,rtl={'z':1,'q':5})))
        self.assertFalse(select.disputed(prop,'expr',dict(w,inputs={'enable':0})))
        step = dict(prop,cycle=1)
        spec = dict(reset=['rst',0])
        self.assertFalse(select.covered(step,spec,[dict(rst=1,enable=1)],'z'))
        self.assertTrue(select.covered(step,spec,[dict(rst=0),dict(rst=1,enable=1)],'z'))
        self.assertFalse(select.covered(step,spec,[dict(rst=1),dict(rst=1,enable=1)],'z'))

    def test_no_directed_rows_is_not_a_simulator_error(self):
        partner = Mock(original=.8)
        partner.agreement.return_value = .95
        evidence = dict(models=['A','B'],independent={},law='absent')
        for n, expected in [(0,'strict'),(2,'reject')]:
            row = dict(index=0,status='proved')
            probes = dict(rows=n,regressions=None)
            with patch.object(select.parent,'directed',return_value=probes):
                select.review({},['v'],'initial',partner,evidence,None,[row])
            self.assertEqual(row['decision'],expected)

    def test_all_slots_and_same_byte_dedup(self):
        item = fixture.ITEM
        good = fixture.CODE
        bad = good.replace("3'd2","3'd3")
        codes = [bad,bad,'',good,bad,good]
        ctrl = dict(turns=2,native=0,pool=[select.base.digest(s) for s in codes])
        prev = dict(original=ctrl['pool'][0],selected='prior')
        ev = dict(gate='proved',initial='proved',models=[fixture.definition()]*2,
                  law='absent',law_kind='none',independent={},spec_calls=0,property_calls=0)
        signals = select.pair.sim.stimuli(fixture.HEADER,42)
        ref = """class TopModule:
    def eval(self,inputs):
        return {'parcel':[inputs['ink'],2,7,4][inputs['stamp']]}
"""
        partner = Partner(ref,signals,select.pair.sim.python(ref,signals),.7)
        with TemporaryDirectory() as tmp, patch.object(select.base,'pool_codes',return_value=codes), \
                patch.object(select.old.partners,'partner',return_value=partner):
            row = select.work(Path(tmp)/'a','synth',item,ctrl,ev,prev)
            self.assertEqual((row['slots'],row['unique'],row['checked'],row['proved']),(6,2,2,1))
            self.assertEqual(row['strict'],ctrl['pool'][3])
            self.assertEqual(row['pool'],ctrl['pool'][3])
            self.assertEqual(row['combined'],'prior')
            self.assertFalse((Path(tmp)/'a/v3/B').exists())
            self.assertFalse((Path(tmp)/'a/v5').exists())
            row = select.work(Path(tmp)/'b','synth',item,ctrl,dict(ev,gate='conflict',models=[]),prev)
            self.assertEqual(row['checked'],0)
            self.assertEqual(row['pool'],row['baseline'])

    def test_first_proof_does_not_end_search(self):
        codes=['a','b','c']
        ctrl=dict(native=0,turns=1,pool=list(map(select.base.digest,codes)))
        prev=dict(original=ctrl['pool'][0],selected=ctrl['pool'][0])
        ev=dict(gate='proved',initial='proved',models=['A','B'],law='absent',law_kind='none',
                independent={},spec_calls=0,property_calls=0)
        def verify(folder,k,item,code,model,index):
            self.assertEqual(model,'A')
            return dict(index=index,digest=select.base.digest(code),status='proved')
        with TemporaryDirectory() as tmp, patch.object(select.base,'pool_codes',return_value=codes), \
                patch.object(select,'verify_candidate',side_effect=verify) as checked:
            row=select.work(Path(tmp),'synth',fixture.ITEM,ctrl,ev,prev)
            self.assertEqual(checked.call_count,3)
            self.assertEqual(row['reason'],'incumbent_proved')
            self.assertEqual(row['pool'],row['baseline'])


if __name__=='__main__':
    unittest.main()
