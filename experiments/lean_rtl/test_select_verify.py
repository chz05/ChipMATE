"""Synthetic checks of the fixed-pool selection gates."""
import unittest

from select_verify import (check, choose, declaration, interface_theorem, reason,
                           refutation, confirmed, startup)


def entry(status='unknown', **fields):
    return dict(dict(abi='proved',reset='unknown',status=status,startup=False),**fields)


class Policy(unittest.TestCase):
    def test_two_certificates(self):
        old=entry('counterexample')
        correct=entry('proved')
        self.assertEqual(reason(old,correct,'table'),'full')
        for kind in ['agreement','single','unresolved','conflicting']:
            self.assertIsNone(reason(old,correct,kind))
        old['votes']=['spec','rtl','unknown']
        self.assertIsNone(reason(old,correct,'agreement'))
        old['votes'][2]='spec'
        self.assertEqual(reason(old,correct,'agreement'),'full')
        for r in [entry(),entry('proved',startup=True),entry('proved',reset='refuted'),
                  entry('proved',abi='unknown')]:
            self.assertIsNone(reason(old,r,'agreement'))
        self.assertIsNone(reason(entry('proved'),correct,'table'))

    def test_only_the_same_component(self):
        self.assertEqual(reason(entry(abi='refuted'),entry(),'unresolved'),'abi')
        self.assertIsNone(reason(entry(reset='refuted'),entry(),'unresolved'))
        self.assertEqual(reason(entry(reset='refuted'),entry(reset='proved'),'single'),'reset')
        self.assertIsNone(reason(entry('untranslated'),entry('proved'),'table'))

    def test_pool_bound_and_ranking(self):
        rs=[entry('counterexample'),entry('unknown'),entry('missing'),entry('proved'),entry('proved')]
        self.assertEqual(choose(0,3,rs,'table',lambda _:10),(0,'unchanged'))
        self.assertEqual(choose(0,5,rs,'table',lambda i:i),(4,'full'))
        self.assertEqual(choose(0,5,rs,'table',lambda i:0),(3,'full'))
        self.assertEqual(choose(0,5,rs,'table',lambda i:-1),(0,'unchanged'))

    def test_port_equality(self):
        a=declaration('module xor1(input a, output b);')
        b=declaration('module xor1(output b, input a);')
        c=declaration('module xor1(input [1:0] a, output b);')
        self.assertEqual(a,b)
        self.assertNotEqual(b,c)
        for x in [b,c]:
            self.assertTrue(check.check_lean(interface_theorem(a,x))[0])

    def test_startup(self):
        self.assertTrue(startup('initial x = 1;'))
        self.assertTrue(startup('reg [7:0] q = 0;'))
        self.assertFalse(startup('reg q; always @(posedge clk) q <= x;'))

    def test_witness_needs_both_values(self):
        sig=check.Interface([('a',1)],[('y',1)],None)
        spec='def spec (p_a : BitVec 1) : BitVec 1 := p_a\n'
        code='module TopModule(input a,output y); assign y=~a; endmodule'
        w=dict(inputs={'a':1},rtl={'y':0},spec={'y':1})
        self.assertTrue(confirmed(sig,code,spec,w))
        self.assertIsNone(confirmed(sig,code.replace('~a','a'),spec,w))
        self.assertIsNone(refutation(sig,spec.replace(':= p_a',':= 0#1'),w))


if __name__=='__main__':
    unittest.main()
