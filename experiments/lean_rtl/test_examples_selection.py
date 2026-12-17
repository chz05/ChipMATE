"""Synthetic decision gates. No paths to model runs, benchmarks or grades are used."""
import unittest

from examples_freeze import temporal_pick
from examples_limit import sample


class Selection(unittest.TestCase):
    def setUp(self):
        self.b=dict(records=[dict(status='unknown',abi='proved',reset='unknown',startup=False)
                             for _ in range(6)])
        self.c=dict(agreement=True,records=[dict(status='counterexample',votes=['spec','spec','rtl']),
               dict(status='matched'),dict(status='bounded'),dict(status='proved'),
               dict(status='proved'),dict(status='counterexample')])

    def pick(self,bound=6):
        return temporal_pick(0,bound,self.b,self.c,lambda i:i)

    def test_restrict_candidates(self):
        self.assertEqual(self.pick(),4)
        self.assertEqual(self.pick(3),0)
        self.b['records'][4]['startup']=True
        self.assertEqual(self.pick(),3)
        self.b['records'][3]['reset']='refuted'
        self.assertEqual(self.pick(),0)

    def test_protect_earlier_proof(self):
        self.b['records'][0]['status']='proved'
        self.assertEqual(self.pick(),0)

    def test_evidence_required(self):
        self.c['agreement']=False
        self.assertEqual(self.pick(),0)
        self.c['agreement']=True
        self.c['records'][0]['votes']=['spec','rtl','unknown']
        self.assertEqual(self.pick(),0)
        self.c['records'][0]['votes']=['spec']*3
        self.c['records'][0]['status']='unknown'
        self.assertEqual(self.pick(),0)

    def test_cap_sample(self):
        d={f'{s}/name_{n}':dict(header='module m(input clk,input a,output y);')
           for s in ('chipbench','cvdp','rtllm','vev2') for n in range(12)}
        d.update({'vev2/other':dict(header='module m(input a,output y);')})
        chosen=sample(d)
        self.assertNotIn('vev2/other',chosen)
        self.assertEqual(len(set(chosen)),40)
        self.assertEqual(chosen,sample(dict(reversed(list(d.items())))))
