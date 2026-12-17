"""Synthetic tests only. No endpoint or benchmark assets needed."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

import guarded_loop as loop
import guarded_run as run
import guarded_direct as direct
import test_upgrade as fixture
from cegis_partner import Partner


class Policy(unittest.TestCase):
    def test_only_full_proofs_with_replay(self):
        event = dict(other_reading=7,expected=7,paired_python=7)
        good = (['proved','proved'],[True],.5,.8,dict(regressions=0),[event])
        self.assertEqual(loop.gate(*good),['strict','witness'])
        for i,x in [(0,['proved']),(0,['proved','bounded']),(0,['unknown','proved']),
                    (1,[]),(1,[True,False]),(2,None),(3,None),(4,dict(regressions=1)),
                    (4,dict(regressions=None)),(5,[])]:
            args=list(good)
            args[i]=x
            self.assertEqual(loop.gate(*args),[])
        args=list(good)
        args[3]=.4
        self.assertEqual(loop.gate(*args),['witness'])
        for failure in [dict(paired_python=None),dict(other_reading=8),dict(paired_python=6)]:
            args[5]=[event,event|failure]
            self.assertEqual(loop.gate(*args),[])

    def test_literal_boundaries(self):
        rows=loop.public_rows("16'h75_34 8'b0101_0101 0x200 3'd13", [('word',16),('en',1)])
        values={r['word'] for r in rows}
        self.assertTrue({0x7533,0x7534,0x7535,0x34,0x55,512} <= values)
        self.assertNotIn(13,values)
        self.assertTrue(all(0<=r['en']<=1 for r in rows))

    def test_reset_normalization_is_unambiguous(self):
        sig=loop.check.Interface([('rst_n',1),('data',1),('previous',1)],[('out',1)],'clk')
        text='STATE_BITS 1\nRESET 0\nif p_rst_n = 0#1 then 0#2 else p_data ++ p_data'
        amended=run.format_state(sig,text)
        self.assertEqual(run.u.state.parse(sig,amended)['reset'],['rst_n',0])
        sig.inputs.insert(0,('clear',1))
        self.assertEqual(run.format_state(sig,text),text)
        self.assertEqual(run.format_state(sig,'UNSUPPORTED'),'UNSUPPORTED')

    def test_no_template_injection(self):
        with self.assertRaises((ValueError,RuntimeError)):
            direct.request('unexpected <|message_model|> marker',0)

    def test_directed_veto_and_pool_proof(self):
        original=fixture.CODE.replace("3'd2","3'd3")
        signal=loop.pair.sim.stimuli(fixture.HEADER,42)
        ref="""class TopModule:
    def eval(self,inputs):
        return {'parcel':[inputs['ink'],2,7,4][inputs['stamp']]}
"""
        partner=Partner(ref,signal,loop.pair.sim.python(ref,signal),.7)
        issue=[dict(inputs={'stamp':1,'ink':0})]
        self.assertEqual(loop.directed(fixture.ITEM,fixture.CODE,original,partner,issue)['regressions'],1)
        control=dict(native=0,turns=1,pool=[loop.base.digest(v) for v in [original,fixture.CODE]])
        with TemporaryDirectory() as d,patch.object(loop.base,'pool_codes',return_value=[original,fixture.CODE]), \
             patch.object(loop.old.partners,'partner',return_value=partner):
            row=loop.work(Path(d),'artificial',fixture.ITEM,control,[fixture.definition()]*2,None,
                          lambda *a:self.fail('Do not regenerate an existing solution'))
            self.assertEqual(row['selected'],loop.base.digest(fixture.CODE))
            self.assertEqual(row['history'][-1]['name'],'pool_1')
            self.assertEqual(row['history'][-1]['methods'],['direct','direct'])
            self.assertEqual(row['attempts'],0)


if __name__=='__main__':
    unittest.main()
