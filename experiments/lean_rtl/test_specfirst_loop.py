"""Synthetic tests of the two proof obligations and the V+P fallback."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from cegis_partner import Partner
import specfirst_run as run
from specfirst_run import loop, front
import test_upgrade as fixture


class Tests(unittest.TestCase):
    def stop(self,*args):
        self.fail("Unexpected generation")

    def test_blocked(self):
        ctrl=dict(native=0,turns=1,pool=[loop.base.digest(fixture.CODE)])
        with TemporaryDirectory() as d,patch.object(loop.base,'pool_codes',return_value=[fixture.CODE]), \
                patch.object(loop,'check_design',side_effect=self.stop):
            for status in ['unknown','missing','conflict','reset_conflict']:
                record=dict(initial=status,gate=status,spec_calls=0)
                row=run.task(Path(d)/status,'artificial',fixture.ITEM,ctrl,record,None,self.stop)
                self.assertEqual(row['reason'],'spec_gate')
                self.assertEqual(row['original'],row['selected'])
                self.assertEqual((row['attempts'],row['history']),(0,[]))

    def test_one_lemma_and_counterexample_repair(self):
        original=fixture.CODE.replace("3'd2","3'd3")
        signals=loop.pair.sim.stimuli(fixture.HEADER,42)
        ref="""class TopModule:
    def eval(self,inputs):
        return {'parcel':[inputs['ink'],2,7,4][inputs['stamp']]}
"""
        partner=Partner(ref,signals,loop.pair.sim.python(ref,signals),.7)
        codes=[original,fixture.CODE]
        control=dict(native=0,turns=1,pool=[loop.base.digest(v) for v in codes])
        a=fixture.definition()
        b=a.replace('then 2#3','then 3#3')
        new_a=a.replace('then 2#3','then (1#3 + 1#3)')
        self.assertNotEqual(a,b)
        self.assertNotEqual(a,new_a)
        with TemporaryDirectory() as d,patch.object(front,'ROOT',Path(d)), \
                patch.object(loop.base,'pool_codes',return_value=codes), \
                patch.object(loop.old.partners,'partner',return_value=partner), \
                patch.object(front,'obtain',return_value=('ok',new_a)) as derive:
            record=front.resolve(Path(d)/'items/artificial',fixture.ITEM,[a,b],self.stop)
            self.assertEqual((record['initial'],record['gate']),('conflict','proved'))
            self.assertEqual(record['winner'],[0,2])
            self.assertEqual(derive.call_count,1)
            prompt=front.issue_prompt(fixture.ITEM,False,0,derive.call_args.args[5])
            self.assertIn('disagree',prompt)
            self.assertNotIn('def spec',prompt.split('disagree')[-1])
            self.assertNotIn(fixture.CODE,prompt)
            dest=Path(d)/'test'
            row=run.task(dest,'artificial',fixture.ITEM,control,record,None,self.stop)
            self.assertEqual(row['selected'],control['pool'][1])
            self.assertEqual(row['history'][-1]['methods'],['direct'])
            self.assertTrue((dest/'pool_1/A/Proof.lean').exists())
            self.assertFalse((dest/'pool_1/B').exists())
            self.assertEqual(row['attempts'],0)
            record['models']=[b,new_a]
            with self.assertRaises((ValueError,RuntimeError,AssertionError)):
                run.agreement('artificial',fixture.ITEM,record)

    def test_admission(self):
        args=[['proved'],[True],.9,.8,dict(regressions=0),dict(expected=1,paired_python=1)]
        self.assertTrue(loop.allow(*args))
        for i,v in [(0,['bounded']),(0,['unknown']),(0,['proved','proved']),
                    (1,[True,False]),(1,[]),(2,None),(3,None),(4,dict(regressions=1)),
                    (5,dict(expected=1,paired_python=0)),(5,None)]:
            bad=list(args)
            bad[i]=v
            self.assertFalse(loop.allow(*bad))


if __name__=='__main__':
    unittest.main()
