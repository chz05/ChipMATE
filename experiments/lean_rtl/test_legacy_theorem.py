"""Synthetic tests for direct legacy Nat/List vs BitVec agreement, no model calls."""
from dataclasses import replace
from itertools import product
import subprocess
import unittest
from unittest.mock import patch

import legacy_theorem as tool


def signals(header):
    return tool.sim.stimuli('module Logic('+header+');',42,3)


OLD = '''def step (s : List Nat) (i_x : Nat) : List Nat × List Nat :=
  ([], [(i_x + 1) &&& 65535])'''
ACC = '''def step (s : List Nat) (i_d i_rst_n : Nat) : List Nat × List Nat :=
  let old := reg s 0
  let y := if i_rst_n = 0 then 0 else old
  let nxt := if i_rst_n = 0 then 0 else i_d
  ([nxt], [y])'''
DELAY = """let old := BitVec.extractLsb' 0 2 p_state
let nxt := if p_rst_n = 0#1 then 0#2 else p_d
let y := if p_rst_n = 0#1 then 0#2 else old
(BitVec.zeroExtend 1024 nxt) ++ y"""


class LegacyTheorem(unittest.TestCase):
    def test_domain(self):
        for bits in range(1,19):
            sig=signals(f'input [{bits-1}:0] x, output y')
            values=[row['x'] for row, in tool.domain_rows(sig)]
            size=1 << min(bits,10)
            self.assertEqual(len(values),size)
            self.assertEqual(len(set(values)),size)
            self.assertTrue(all(0<=v<1<<bits for v in values))
            self.assertEqual(values[:2],[0,(1<<bits)-1])

    def test_full_combinational_domain(self):
        sig=signals('input [7:0] a, input [1:0] b, output [1:0] high, output [7:0] low')
        cases=tool.domain_rows(sig)
        self.assertEqual({(r['a'],r['b']) for r, in cases},set(product(range(256),range(4))))
        old='def step (s : List Nat) (i_b i_a : Nat) : List Nat × List Nat := ([], [i_b, i_a])'
        r=tool.decide(sig,old,'p_b ++ p_a')
        self.assertEqual((r['status'],r['domain'],r['size']),('proved','full',1024),r)

    def test_coincidence_and_hidden_error(self):
        sig=signals('input [15:0] x, output [15:0] y')
        r=tool.decide(sig,OLD,'p_x + 1#16')
        self.assertEqual((r['status'],r['domain'],r['size']),('proved','bounded',1024),r)
        r=tool.decide(sig,OLD,'if p_x = 65535#16 then p_x else p_x + 1#16')
        self.assertEqual(r['status'],'counterexample',r)
        self.assertEqual(r['rows'],[dict(x=65535)])
        self.assertEqual(r['reference'],[dict(y=0)])
        self.assertEqual(r['contract'],[dict(y=65535)])

    def test_two_data_cycles(self):
        sig=signals('input clk, input [1:0] d, input rst_n, output [1:0] q')
        cases=tool.domain_rows(sig)
        self.assertEqual({(x['d'],y['d']) for x,y in cases},set(product(range(4),repeat=2)))
        self.assertTrue(all(r['rst_n']==1 for rows in cases for r in rows))
        r=tool.decide(sig,ACC,DELAY)
        self.assertEqual((r['status'],r['bits'],r['size']),('proved',4,16),r)
        r=tool.decide(sig,ACC,'0#1024 ++ 0#2')
        self.assertEqual(r['status'],'counterexample',r)
        self.assertEqual(r['reference'][0],r['contract'][0])
        self.assertNotEqual(r['reference'][1],r['contract'][1])
        self.assertEqual(r['reference'][1]['q'],r['rows'][0]['d'])

    def test_fixed_input(self):
        sig=signals('input clk, input rst, output [3:0] y')
        code='''def step (s : List Nat) (i_rst : Nat) : List Nat × List Nat :=
  let n := if i_rst = 1 then 0 else (reg s 0 + 1) % 16
  ([n], [n])'''
        spec="""let n := if p_rst = 1#1 then 0#4 else BitVec.extractLsb' 0 4 p_state + 1#4
(BitVec.zeroExtend 1024 n) ++ n"""
        self.assertEqual(tool.domain_rows(sig),[[dict(rst=0),dict(rst=0)]])
        r=tool.decide(sig,code,spec)
        self.assertEqual((r['status'],r['bits'],r['size']),('proved',0,1),r)
        with self.assertRaises(ValueError):
            tool.domain_rows(replace(sig,rows=[dict(rst=0)]*7))

    def test_not_masking_out_of_range_or_wrong_length(self):
        sig=signals('input x, output y')
        code='def step (s : List Nat) (i_x : Nat) : List Nat × List Nat := ([], [i_x+2])'
        self.assertEqual(tool.decide(sig,code,'p_x')['status'],'counterexample')
        malformed=code.replace('[i_x+2]','[i_x,0]')
        self.assertEqual(tool.decide(sig,malformed,'p_x')['status'],'unknown')

    def test_reject_commands_and_proofs(self):
        sig=signals('input [15:0] x, output [15:0] y')
        with patch.object(tool,'_check',side_effect=AssertionError('must reject before Lean')):
            for suffix in ('\n  #eval 1','\n  theorem q : True := by trivial','\n  set_option linter.all false',
                           '\n  run_meta skip','\n  axiom fake : False','\n  abbrev secret := 1'):
                self.assertEqual(tool.decide(sig,OLD+suffix,'p_x')['status'],'unknown')
            self.assertEqual(tool.decide(sig,OLD,'p_x\n#eval 0')['status'],'unknown')

    def test_untrusted_proofs(self):
        sig=signals('input [15:0] x, output [15:0] y')
        good=("'step' does not depend on any axioms\nWITNESS none\n"
              "'verified' depends on axioms: [verified._native.native_decide.ax_1_1]")
        for text in (good+'\nwarning: test',good.replace('native_decide','different'),
                     good.replace('[verified.', '[sorryAx, verified.'),good.replace('none','(some 3)')):
            with patch.object(tool,'_check',return_value=(0,text,'')):
                self.assertEqual(tool.decide(sig,OLD,'p_x')['status'],'unknown')
        with patch.object(tool,'_check',side_effect=subprocess.TimeoutExpired('lean',1)):
            self.assertEqual(tool.decide(sig,OLD,'p_x')['status'],'unknown')
        false="\n".join(good.splitlines()[:1])+'''\nWITNESS (some 0)
Compare.lean:4:2: error: Tactic `native_decide` evaluated that the proposition
  ∀ (x : Fin 1024), legacyTrace x = formalTrace x
is false'''
        with patch.object(tool,'_check',return_value=(1,false,'')):
            self.assertEqual(tool.decide(sig,OLD,'p_x + 1#16')['status'],'unknown')


if __name__=='__main__':
    unittest.main()
