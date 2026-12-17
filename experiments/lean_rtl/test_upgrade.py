"""Synthetic stage and selection checks. No model service or benchmark data needed."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import upgrade_specs as u
import upgrade_prove as prove
import upgrade_routes as routes
import upgrade_obligations as spec
import upgrade_feedback as feedback
import upgrade_policy as policy

HEADER='module TopModule(input [1:0] stamp,input [2:0] ink,output reg [2:0] parcel);'
ITEM=dict(header=HEADER,question='Classify a ceramic stamp with three dots of ink.')
CODE=HEADER+"""
always @(*) case (stamp)
 0: parcel=ink;
 1: parcel=3'd2;
 2: parcel=3'd7;
 3: parcel=3'd4;
endcase
endmodule"""
BODY='if p_stamp = 0#2 then p_ink else if p_stamp = 1#2 then 2#3 else if p_stamp = 2#2 then 7#3 else 4#3'


def definition():
    sig=u.signature(ITEM)
    return u.check.lean._definition('spec',sig.inputs,sig.outputs,BODY)


class Policy(unittest.TestCase):
    def setUp(self):
        self.meta=[dict(abi='proved',startup=False,reset='unknown') for _ in range(3)]
        self.groups={'B':dict(spec=True,agreement=True,records=[
            dict(status='counterexample'),dict(status='proved'),dict(status='bounded')])}
        self.votes=['spec','spec','unknown']

    def pick(self):
        return policy.decide(0,self.groups,self.meta,lambda *args:self.votes,lambda i:i)

    def test_evidence_required(self):
        self.assertEqual(self.pick(),(1,'B'))
        for votes in [['spec','unknown','rtl'],['rtl','rtl','spec'],[]]:
            self.votes=votes
            self.assertEqual(self.pick(),(0,None))

    def test_cannot_mix_obligations(self):
        self.groups['B']['records'][1]['status']='unknown'
        self.groups['C']=dict(spec=True,agreement=True,records=[
            dict(status='unreplayed'),dict(status='proved'),dict(status='unknown')])
        self.assertEqual(self.pick(),(0,None))

    def test_never_replace_a_proof(self):
        self.groups['C']=dict(spec=True,agreement=False,records=[dict(status='proved')]*3)
        self.assertEqual(self.pick(),(0,None))

    def test_diagnostic_only(self):
        self.groups['B']['records'][1]['diagnostic_only']=True
        self.assertEqual(self.pick(),(0,None))

    def test_active_evidence_gate(self):
        self.groups['B']['agreement']=False
        self.assertEqual(self.pick(),(0,None))
        self.groups['B']['agreement']=True
        for field,value in [('reset','refuted'),('startup',True),('abi','unknown')]:
            old=self.meta[1][field]
            self.meta[1][field]=value
            self.assertEqual(self.pick(),(0,None))
            self.meta[1][field]=old

    def test_disagreeing_alternative(self):
        self.groups['C']=dict(spec=True,agreement=False,records=[
            dict(status='unknown'),dict(status='counterexample'),dict(status='bounded')])
        self.assertEqual(self.pick(),(0,None))

    def test_preserve_certificate(self):
        with self.assertRaises(ValueError):
            policy.enhanced(self.groups,{'B':[None,dict(status='counterexample'),None]})

    def test_extend_preserves_interface_and_startup(self):
        for meta,row in zip(self.meta,self.groups['B']['records']):
            row.update(meta)
        result=policy.enhanced(self.groups,{'B':[None,None,dict(status='proved')]})
        self.assertEqual(result['B']['records'][2]['abi'],'proved')
        self.assertFalse(result['B']['records'][2]['startup'])
        self.assertEqual(self.groups['B']['records'][2]['status'],'bounded')

    def test_conflicting_admissible_witnesses(self):
        self.groups['D']=self.groups['B']
        def votes(a,i,r):
            return ['rtl','rtl'] if a=='D' else ['spec','spec']
        self.assertEqual(policy.decide(0,self.groups,self.meta,votes,lambda i:i),(0,None))

    def test_python_only_routes(self):
        self.assertEqual(policy.attribute(['rtl','rtl','other']),'suspect_spec')
        self.assertEqual(policy.attribute(['other','other','rtl']),'ambiguous')
        self.assertFalse(policy.coverage(2,self.groups)['proved'])


class Process(unittest.TestCase):
    def test_budget_and_truncation(self):
        self.assertEqual(u.LIMIT,16384)
        self.assertEqual(u.classify('B',ITEM,'UNSUPPORTED','length'),('limit',None))
        self.assertEqual(u.classify('B',ITEM,'UNSUPPORTED','stop'),('unsupported',None))
        self.assertEqual(u.classify('B',ITEM,'','stop'),('invalid',None))

    def test_long_records_replay(self):
        with TemporaryDirectory() as tmp:
            prompt='Specification of a stamp'
            req=u.payload('I',prompt,830,u.LIMIT)
            def ask(path,q,seed,limit):
                raw=dict(payload=u.payload('I',q,seed,limit),finish='stop',content='UNSUPPORTED',tokens=2)
                u.pair.seal(path,raw)
                return raw['content']
            record=u.process(Path(tmp),'B/mock/puzzle/0',ITEM,req,ask)
            self.assertEqual(record['status'],'unsupported')
            self.assertEqual(record,u.process(Path(tmp),'B/mock/puzzle/0',ITEM,req,ask))

    def test_dispute_isolation(self):
        event=dict(name='B',witness={'inputs':{'stamp':2,'ink':7},'rtl':{'parcel':1},
                                    'spec':{'parcel':4}})
        pool=SimpleNamespace(item=ITEM,sig=u.signature(ITEM),key='dummy')
        with patch.object(routes,'definition',return_value='earlier pending description'):
            a,b=feedback.repair_prompts(pool,event)
        self.assertIn('earlier pending description',a)
        self.assertNotIn('earlier pending description',b)
        self.assertNotIn('Disagreement:',b)

    def test_visible_merge(self):
        earlier={'B':{'s':dict(kind='unresolved',readings=[])},'C':{'s':{}}}
        with TemporaryDirectory() as tmp, patch.object(spec,'new_value',
              side_effect=lambda _r,a,k,i:definition() if a=='B' else None):
            row=spec.prepare(Path(tmp),'s',ITEM,{},earlier)
            self.assertEqual(row['visible'],'agreement')
            self.assertTrue((Path(tmp)/'Agreement.lean').is_file())

    def test_real_guarded_import(self):
        with TemporaryDirectory() as tmp:
            row=routes.verify_one(Path(tmp),ITEM,CODE,definition(),u.signature(ITEM))
            self.assertEqual(row['status'],'proved',row)
            self.assertEqual(row['route'],'livehd_guarded')


if __name__=='__main__':
    unittest.main()
