"""Post-hoc relation certificates on a synthetic machine with a redundant bit."""
import unittest

import examples_proof
from cegis_relation import prove
from cegis_diagnose import diagnose
import dual_checks


class Relation(unittest.TestCase):
    def setUp(self):
        self.sig=dual_checks.Interface([('reset',1),('ink',1),('previous',1)],[('hue',1)],'clk')
        self.reset=['reset',1]
        def definition(name,bits,body):
            model=dict(bits=bits,visible=False,body=body)
            return examples_proof._definition(name,self.sig.inputs[:-1],1,model)
        self.circuit=definition('circuit',2,"""let bit := if p_reset = 1#1 then 0#1 else p_ink ^^^ BitVec.extractLsb' 1 1 p_state
bit ++ p_ink ++ bit""")
        self.spec=definition('spec',1,"""let q := if p_reset = 1#1 then 0#1 else p_ink ^^^ p_state
q ++ q""")
        self.bad=definition('spec',1,"p_ink ++ p_ink")

    def test_redundant_state(self):
        result,info=diagnose(self.sig,self.circuit,self.spec,self.reset)
        self.assertTrue(info['proved'])
        self.assertIn((1,0),info['pairs'])
        self.assertIn(self.circuit+self.spec,result)

    def test_negative(self):
        self.assertIsNone(prove(self.sig,self.circuit,self.spec,2,1,self.reset,[(0,0)]))
        self.assertIsNone(prove(self.sig,self.circuit,self.bad,2,1,self.reset,[(1,0)]))
        self.assertIsNone(prove(self.sig,self.circuit,self.spec,2,1,self.reset,[(4,0)]))

    def test_inductive_state_set(self):
        args=(self.sig,self.circuit,self.spec,2,1,self.reset,[])
        self.assertTrue(prove(*args,states=[(0,0),(1,0),(2,1),(3,1)]))
        self.assertFalse(prove(*args,states=[(0,0)]))
        self.assertFalse(prove(*args,states=[]))
        self.assertFalse(prove(*args,states=[(5,1)]))
