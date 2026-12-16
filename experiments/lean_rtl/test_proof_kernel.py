"""Synthetic tests only. Requires Lean 4.36 and locally bundled CaDiCaL."""
import subprocess
import unittest
from unittest.mock import patch

import proof_kernel as kernel


class TestKernel(unittest.TestCase):
    def test_selector(self):
        ins = [('sel',1), ('a',8), ('b',8)]
        outs = [('out',8)]
        body = "if p_sel = 1#1 then p_a else p_b"
        specification = "if p_sel == 0#1 then p_b else p_a"
        rows = [dict(sel=x,a=255,b=42) for x in [0,1]]
        self.assertEqual(kernel.evaluate(ins,outs,body,rows),([{'out':42},{'out':255}],None))
        self.assertEqual(kernel.prove(ins,outs,body,specification)['status'],'proved')

    def test_real_lrat(self):
        # Requires SAT solving and LRAT checking, not just simplification.
        result = kernel.prove([('x',16),('y',16)],[('out',16)],
                              '(p_x &&& p_y) + (p_x ||| p_y)', 'p_x + p_y')
        self.assertEqual(result['status'],'proved',result)

    def test_saturation_counterexample(self):
        result = kernel.prove([('x',16),('unused',8)],[('out',16)],
                              'p_x + 1', 'if p_x = 65535#16 then p_x else p_x + 1')
        self.assertEqual(result['status'],'counterexample',result)
        self.assertEqual(result['row']['x'],65535)
        self.assertIn('unused',result['row'])

    def test_let_and_packing(self):
        inputs = [('a',8),('s',1)]
        outputs = [('hi',4),('lo',4),('carry',1)]
        body = """let v : BitVec 8 := p_a + 1
let carry := BitVec.ofBool (v == 0#8)
v.extractLsb' 4 4 ++ (BitVec.extractLsb' 0 4 v) ++ carry"""
        rows = [dict(a=255,s=1),dict(a=0xa5,s=0)]
        expected = [dict(hi=0,lo=0,carry=1),dict(hi=10,lo=6,carry=0)]
        self.assertEqual(kernel.evaluate(inputs,outputs,body,rows),(expected,None))
        self.assertEqual(kernel.prove(inputs,outputs,body,
                         '(p_a + 1#8) ++ (if p_a = 0xff#8 then 1#1 else 0#1)')['status'],'proved')

    def test_wide_shift_and_clockless_constant(self):
        self.assertEqual(kernel.evaluate([], [('a',1)], '1#1', [{},{}]),
                         ([{'a':1},{'a':1}],None))
        self.assertEqual(kernel.prove([], [('a',1)], '0#1', '0#1')['status'],'proved')
        x = 1 << 1012
        result = kernel.evaluate([('v',1024),('sh',10)], [('y',1)],
                                 "(p_v >>> p_sh).extractLsb' 0 1",
                                 [dict(v=x,sh=4),dict(v=x,sh=1012)])
        self.assertEqual(result,([dict(y=0),dict(y=1)],None))

    def test_rejection(self):
        for bad in ['sorry','admit','1#1\n#eval 0','1#1\nrun_meta x','IO.println 1',
                    '0#1\naxiom gotcha : Nat', 'let run_meta := 0#1\nrun_meta x',
                    'def step := 1#1','import Foo','(by decide)','(1#1 : BitVec 1)\nend',
                    '1#1\nset_option debug.skipKernelTC true','0#1 /- separator -/']:
            with self.subTest(bad=bad):
                self.assertEqual(kernel.prove([], [('a',1)],bad,'1#1')['status'],'unknown')
        self.assertEqual(kernel.prove([], [('a',1)],'1#8','1#8')['status'],'unknown')

    def test_no_untrusted_proofs(self):
        for text in ["'verified' depends on axioms: [sorryAx]",
                     "'verified' depends on axioms: [vacuous]",
                     "'verified' depends on axioms: [propext]\nwarning: unsupported",
                     ""]:
            with patch.object(kernel,'_check',return_value=(0,text)):
                self.assertEqual(kernel.prove([], [('a',1)],'1#1','1#1')['status'],'unknown')

    def test_inconclusive(self):
        with patch.object(kernel,'_check',return_value=(1,'None of the hypotheses are in the supported BitVec fragment')):
            self.assertEqual(kernel.prove([], [('a',1)],'0#1','1#1')['status'],'unknown')
        with patch.object(kernel,'_check',side_effect=subprocess.TimeoutExpired('lean',1)):
            self.assertEqual(kernel.prove([], [('a',1)],'1#1','0#1')['status'],'unknown')
        with patch.object(kernel,'_check',return_value=(1,'The prover found a counterexample\np_v = 1#1')):
            self.assertEqual(kernel.prove([('v',1)], [('a',1)],'p_v','p_v')['status'],'unknown')


if __name__=='__main__':
    unittest.main()
