"""Offline tests with a hand-specified incrementer and deterministic model stubs."""
from concurrent.futures import ThreadPoolExecutor,Future
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import legacy_proof as m

HEADER = 'module TopModule(input [15:0] x, output [15:0] y);'
QUESTION = 'Return the unsigned saturating increment of the input.'
SPEC = 'if p_x = 65535#16 then 65535#16 else p_x + 1#16'
BAD_R = """def step (s : List Nat) (i_x : Nat) : List Nat × List Nat :=
  ([], [(i_x + 1) &&& 65535])"""
GOOD_R = BAD_R.replace('(i_x + 1) &&& 65535','min (i_x + 1) 65535')
BAD_V = HEADER+" assign y = x + 16'd1; endmodule"
GOOD_V = HEADER+" assign y = &x ? x : x + 16'd1; endmodule"


def item():
    return dict(header=HEADER,question=QUESTION,selected=[0,0],code=BAD_V,
                ref=BAD_R,candidates=[],rate=1.)


class Back:
    def __init__(self,prediction='[{"y":65535}]'):
        self.prediction=prediction
        self.requests=[]

    def submit(self,path,prompt,seed):
        self.requests.append((seed,prompt))
        if seed in m.pilot.SPEC_SEEDS:
            value='```lean\n'+SPEC+'\n```'
        elif seed in m.BLIND_SEEDS:
            value=self.prediction
        elif 1401<=seed<=1403:
            value='```verilog\n'+GOOD_V+'\n```'
        else:
            value='```lean\n'+GOOD_R+'\n```'
        payload=dict(model=m.pair.MODELS[path.name[0]][0],seed=seed,
                     chat_template_kwargs=dict(enable_thinking=False),**m.pair.PARAMS,
                     messages=[dict(role='user',content=prompt)])
        m.seal(path,dict(content=value,tokens=99,finish='stop',payload=payload))
        future=Future()
        future.set_result(value)
        return future


class TestAugment(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.pool=self.enterContext(ThreadPoolExecutor(3))

    def run_one(self,current,back):
        return m.run_task(self.root,'toy',current,dict(Q=back,L=back),self.pool)

    def test_true_repair_and_replay(self):
        agent=Back()
        original=item()
        result=self.run_one(original,agent)
        self.assertEqual(result[2],'repaired')
        self.assertEqual(result[0]['proof'],m.digest(GOOD_V))
        self.assertEqual(result[0]['baseline'],m.digest(BAD_V))
        self.assertEqual(len(agent.requests),8)
        for seed,prompt in agent.requests[:2]:
            self.assertNotIn(BAD_V,prompt)
            self.assertNotIn(BAD_R,prompt)
            self.assertNotIn(SPEC,prompt)
        self.assertIn('"x": 65535',agent.requests[1][1])
        self.assertNotIn('"y": 65535',agent.requests[1][1])
        self.assertEqual(result,m.run_task(self.root,'toy',original,None,self.pool))
        (self.root/'toy/Design.sv').write_text(BAD_V)
        with self.assertRaises(ValueError):
            m.run_task(self.root,'toy',original,None,self.pool)

    def test_disputed_evidence_preserves_baseline(self):
        back=Back('[{"y":0}]')
        result=self.run_one(item(),back)
        self.assertEqual(result[2],'unconfirmed')
        self.assertEqual(result[0]['baseline'],result[0]['proof'])
        self.assertEqual(len(back.requests),2)

    def test_no_change_if_only_reference_wrong(self):
        back=Back()
        result=self.run_one(dict(item(),code=GOOD_V),back)
        self.assertEqual(result[2],'rtl_agrees_with_contract')
        self.assertEqual(len(back.requests),1)

    def test_proved_reference_allows_archived_repair(self):
        back=Back()
        original=dict(item(),ref=GOOD_R,
                      candidates=[dict(turn=0,index=1,code=GOOD_V,ref='',rate=0.)])
        result=self.run_one(original,back)
        self.assertEqual(result[2],'archived')
        self.assertEqual(result[0]['proof'],m.digest(GOOD_V))
        self.assertEqual(len(back.requests),2)

    def test_bad_prediction_rejected(self):
        sig=m.sim.stimuli(HEADER,42,1)
        for text in ('[]','[{"y":0,"y":1}]','[{"y":true}]','[{"y":-1}]',
                     '[{"y":65536}]','[{"y":1,"z":2}]','unknown'):
            self.assertIsNone(m.parse_prediction(text,sig,1))
        self.assertEqual(m.parse_prediction('[{"y":65535}]',sig,1),[{'y':65535}])

    def test_missing_and_unresolved_cases(self):
        agent=Back()
        for fields,expected in [({'code':''},'no_submission'),({'ref':''},'no_reference')]:
            initial=dict(item(),**fields)
            code,status,_=m.augment('toy',initial,None,self.pool)
            self.assertEqual((code,status),(initial['code'],expected))
        with patch.object(m.theorem,'decide',return_value={'status':'unknown'}):
            self.assertEqual(self.run_one(item(),agent)[2],'unknown')
        self.assertEqual(len(agent.requests),1)

    def test_fail_closed(self):
        params=item()
        sig=m.sim.stimuli(HEADER,42,2)
        ex=dict(rows=[{'x':65535}],contract=[{'y':65535}])
        self.assertEqual(m.vet('toy',params,sig,BAD_V,BAD_R,SPEC,ex),'rtl_witness_fail')
        self.assertEqual(m.vet('toy',params,sig,GOOD_V,BAD_R,SPEC,ex),'lean_witness_fail')
        with patch.object(m.theorem,'decide',return_value={'status':'unknown'}):
            self.assertEqual(m.vet('toy',params,sig,GOOD_V,GOOD_R,SPEC,ex),'proof_fail')


if __name__=='__main__':
    unittest.main()
