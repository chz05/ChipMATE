import tempfile
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
import unittest
from unittest.mock import patch

import proof_boundary as demo
import proof_pilot as p


class Fake:
    def __init__(self):
        self.calls=[]

    def submit(self,path,prompt,seed):
        self.calls.append((prompt,seed))
        f=Future()
        if seed<51:
            f.set_result('```verilog\n'+demo.ITEM['header']+" assign y = &x ? x : x + 16'd1; endmodule\n```")
        else:
            f.set_result('```lean\n'+demo.SPEC+'\n```')
        return f


class TestPilot(unittest.TestCase):
    @unittest.skipUnless((p.pair.BASE/'first').is_dir(), 'requires private paired-run artifacts')
    def test_seeded_tasks(self):
        data=p.selection()
        self.assertEqual(len(data),24)
        self.assertTrue(all(k.startswith('vev2/') and not k.startswith('vev2/Prob028_') for k in data))
        self.assertEqual([len(p.initial(k,v)) for k,v in data.items()],[3]*24)

    def test_counterexample_repair(self):
        with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(3) as pool:
            agent=Fake()
            req=demo.Inject(Path(tmp),dict(L=agent,Q=agent))
            initial=['```verilog\n'+demo.BAD_DUT+'\n```']*3
            control,v=p.run_arm('control',demo.ITEM,initial,'',req,pool)
            self.assertFalse(agent.calls)
            self.assertEqual(control['stop'],'random_match')
            self.assertEqual(demo.exhaustive(v),1)
            proof,fixed=p.run_arm('proof',demo.ITEM,initial,demo.SPEC,req,pool)
            self.assertEqual(proof['stop'],'proved_and_matched')
            self.assertEqual(proof['witnesses'],1)
            self.assertEqual(proof['selected'],[1,0])
            self.assertTrue(proof['rounds'][0]['feedback_with_witness'])
            self.assertEqual(len(agent.calls),6)
            self.assertTrue(all('"x": 65535' in text for text,_ in agent.calls))
            self.assertEqual(demo.exhaustive(fixed),0)

    def test_unproven_never_eligible(self):
        for status in ('unknown','counterexample','unchecked'):
            self.assertFalse(p.eligible(dict(status=status,check={'match_rate':1.})))
        r=dict(status='proved',check={'match_rate':1.})
        self.assertTrue(p.eligible(r))
        self.assertFalse(p.eligible(dict(r,rtl_disagreement={'y':1})))
        self.assertFalse(p.eligible(dict(r,replay_error='timeout')))

    def test_invalid_witness(self):
        sig=p.sim.stimuli(demo.ITEM['header'],42,2)
        for vals in ([{}],[{'x':-1}],[{'x':65536}],[{'x':1,'extra':1}]):
            with self.assertRaises(ValueError):
                p.witness_signals(sig,vals)
        with patch.object(p.kernel,'prove',return_value=dict(status='counterexample',row={'x':4})):
            with self.assertRaisesRegex(RuntimeError,'did not replay'):
                p.assess(sig,demo.BAD_DUT,demo.BAD_REF,demo.SPEC,True)

    def test_feedback_no_wrong_values(self):
        obs={'example':None,'check':{'match_rate':1.,'mismatches':[]},'status':'unknown'}
        vm,rm=p.next_prompt(obs,[dict(inputs={'x':4},contract={'y':5},reference={'y':6})])
        for msg in (vm,rm):
            self.assertIn('"x": 4',msg)
            self.assertIn('"y": 5',msg)
            self.assertNotIn('"y": 6',msg)


if __name__=='__main__':
    unittest.main()
