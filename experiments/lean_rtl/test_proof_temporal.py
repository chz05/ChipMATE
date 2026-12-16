"""Synthetic bounded checks with Lean 4.36, no model or benchmark inputs."""
from dataclasses import replace
import subprocess
import unittest
from unittest.mock import patch

import proof_temporal as temporal

DELAY = """let old := BitVec.extractLsb' 0 8 p_state
let next := if p_rst_n = 0#1 then 0#8 else p_d
BitVec.zeroExtend 1024 next ++ old"""
ZERO = '0#1024 ++ 0#8'


def signals():
    return temporal.sim.stimuli(
        'module TopModule(input clk, rst_n, input [7:0] d, output [7:0] q);', 42, 3)


class TestTemporal(unittest.TestCase):
    def test_delay_and_active_low_reset(self):
        sig = signals()
        rows = [dict(rst_n=rn, d=d) for rn, d in ((1, 3), (1, 7), (0, 100), (1, 4), (1, 2))]
        result, err = temporal.evaluate(sig, DELAY, rows)
        self.assertIsNone(err)
        self.assertEqual(result, [dict(q=v) for v in [0, 3, 7, 0, 4]])

    def test_second_edge_witness(self):
        sig = signals()
        outcome = temporal.prove(sig, DELAY, ZERO)
        self.assertEqual(outcome['status'], 'counterexample', outcome)
        rows = outcome['rows']
        self.assertEqual([r['rst_n'] for r in rows], [1, 1])
        self.assertNotEqual(rows[0]['d'], 0)
        outputs, err = temporal.evaluate(sig, DELAY, sig.rows[:sig.offset] + rows)
        self.assertIsNone(err)
        self.assertEqual(outputs, [dict(q=0)]*5 + [dict(q=rows[0]['d'])])

    def test_output_equivalence_ignores_different_state_and_warmup_output(self):
        sig = signals()
        body = "p_state + 1#1024 ++ (if p_rst_n = 0#1 then 1#8 else 0#8)"
        result = temporal.prove(sig, body, ZERO)
        self.assertEqual(result['status'], 'proved', result)

    def test_two_symbolic_data_cycles_and_packed_outputs(self):
        sig = temporal.sim.stimuli(
            'module TopModule(input clk, input [7:0] a,b, output [3:0] hi,lo);', 42, 2)
        lhs = 'p_state ++ ((p_a &&& p_b) + (p_a ||| p_b))'
        rhs = '0#1024 ++ (p_a + p_b)'
        result = temporal.prove(sig, lhs, rhs)
        self.assertEqual(result['status'], 'proved', result)
        self.assertEqual(temporal.evaluate(sig, lhs, [dict(a=245, b=35)]),
                         ([dict(hi=1, lo=8)], None))

    def test_counter_includes_four_warmup_steps(self):
        sig = signals()
        # State at the two symbolic steps is 4 and 5. The third would differ.
        body = """let x := BitVec.extractLsb' 0 8 p_state
(p_state + 1#1024) ++ (if x = 6#8 then p_d else 0#8)"""
        result = temporal.prove(sig, body, ZERO)
        self.assertEqual(result['status'], 'proved', result)
        values, err = temporal.evaluate(sig, body, sig.rows[:4] + [dict(rst_n=1, d=9)]*3)
        self.assertIsNone(err)
        self.assertEqual(values[-3:], [dict(q=0), dict(q=0), dict(q=9)])
        outcome = temporal.prove(sig, body.replace('6#8', '4#8'), ZERO)
        self.assertEqual(outcome['status'], 'counterexample', outcome)
        self.assertNotEqual(outcome['rows'][0]['d'], 0)

    def test_invalid_expression_and_interface(self):
        sig = signals()
        for bad in ['sorry', '0#1032\nrun_meta x', 'p_state']:
            self.assertIsNotNone(temporal.evaluate(sig, bad, sig.rows)[1])
            self.assertEqual(temporal.prove(sig, bad, ZERO)['status'], 'unknown')
        with self.assertRaises(ValueError):
            temporal.evaluate(sig, ZERO, [dict(d=256, rst_n=1)])
        invalid = replace(sig, offset=0)
        self.assertEqual(temporal.prove(invalid, ZERO, ZERO)['status'], 'unknown')

    def test_no_false_success_or_unreplayed_disagreement(self):
        sig = signals()
        with patch.object(temporal.kernel, '_check', return_value=(0, "'verified' depends on axioms: [sorryAx]")):
            self.assertEqual(temporal.prove(sig, ZERO, ZERO)['status'], 'unknown')
        with patch.object(temporal.kernel, '_check', side_effect=subprocess.TimeoutExpired('lean', 25)):
            self.assertEqual(temporal.prove(sig, ZERO, ZERO)['status'], 'unknown')
        fake = 'The prover found a counterexample\nx0_1 = 1#8'
        with patch.object(temporal.kernel, '_check', return_value=(1, fake)):
            self.assertEqual(temporal.prove(sig, ZERO, ZERO)['status'], 'unknown')


if __name__ == '__main__':
    unittest.main()
