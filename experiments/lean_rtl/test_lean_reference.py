"""Synthetic tests of the Lean behavioral peer. No model or benchmark calls."""
import subprocess
import unittest
from unittest.mock import patch

import lean_reference as ref


MUX = """def step (s : List Nat) (i_a i_b i_sel : Nat) : List Nat × List Nat :=
  let x := if i_sel = 0 then i_a else i_b
  ([], [x, x &&& 1])"""
INPUTS = [('a', 1024), ('b', 1024), ('sel', 1)]
OUTPUTS = [('y', 1024), ('low', 1)]


class TestLeanReference(unittest.TestCase):
    def test_prompt_and_extraction(self):
        text = ref.build_prompt('A multiplexer', INPUTS, OUTPUTS, 0, 'prior', 'diagnosis')
        self.assertIn('A multiplexer', text)
        self.assertIn(MUX.splitlines()[0], text)
        self.assertIn('y [1024], low [1]', text)
        self.assertNotIn('diagnosis', text)
        repair = ref.build_prompt('A multiplexer', INPUTS, OUTPUTS, 1, MUX, 'diagnosis')
        self.assertIn(MUX, repair)
        self.assertIn('diagnosis', repair)
        self.assertEqual(ref.extract(MUX), MUX)
        self.assertEqual(ref.extract('<think>old</think><answer>```lean4\n' + MUX +
                                     '\n```</answer>'), MUX)
        for invalid in ('', None, '```python\npass\n```', '```lean\n' + MUX):
            self.assertEqual(ref.extract(invalid), '')

    def test_mux_wide_word_and_output_order(self):
        hi = (1 << 1023) + 1
        rows = [dict(b=4, sel=i % 2, a=hi) for i in range(1000)]
        values, err = ref.simulate(MUX, INPUTS, OUTPUTS, rows)
        self.assertIsNone(err)
        self.assertEqual(values, [dict(y=hi, low=1), dict(y=4, low=0)] * 500)

    def test_accumulator_warmup_edge_wrap_and_reset(self):
        args = [('reset', 1), ('d', 8)]
        rows = [dict(reset=r, d=d) for r, d in
                [(1, 0)] * 3 + [(0, 0), (0, 255), (0, 5), (1, 7), (0, 9)]]
        text = ref.build_prompt('Accumulator', args, [('q', 8)], 0, '', '')
        values, err = ref.simulate(ref.extract(text), args, [('q', 8)], rows)
        self.assertIsNone(err)
        self.assertEqual(values, [dict(q=v) for v in [0, 0, 0, 0, 255, 4, 0, 9]])

    def test_clock_only_and_nonzero_initial_state(self):
        code = """def step (s : List Nat) : List Nat × List Nat :=
  let old := if s.isEmpty then 3 else reg s 0
  let q := (old + 1) &&& 7
  ([q, old], [q, reg s 1])"""
        values, err = ref.simulate(code, [], [('q', 3), ('delayed', 3)], [{}] * 3)
        self.assertIsNone(err)
        self.assertEqual(values, [dict(q=4, delayed=0), dict(q=5, delayed=3),
                                  dict(q=6, delayed=4)])

    def test_invalid_source_and_stimulus(self):
        for code in ('', 'import Std\n' + MUX, MUX + '\n#check Nat', MUX + '\n' + MUX,
                     MUX + '\nrun_meta pure ()', MUX.replace('i_a else', 'sorry else')):
            result, error = ref.simulate(code, INPUTS, OUTPUTS, [])
            self.assertIsNone(result)
            self.assertIn('pure def step', error)
        for value in (-1, 2, True, '0'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ref.simulate(MUX, INPUTS, OUTPUTS, [dict(a=1, b=3, sel=value)])

    def test_output_shape_diagnostic_and_panic(self):
        base = 'def step (s : List Nat) : List Nat × List Nat := ([], [%s])'
        for expr, fragment in [('1, 2', 'Expected 1 output'), ('unbound', 'unbound'),
                               ('s[1]!', 'PANIC')]:
            values, err = ref.simulate(base % expr, [], [('y', 1)], [{}])
            self.assertIsNone(values)
            self.assertIn(fragment, err)
            self.assertNotIn('backtrace:', err)

    @patch('lean_reference.isolated.run')
    def test_missing_rows_timeout_and_infrastructure(self, run):
        args = (MUX, INPUTS, OUTPUTS, [dict(a=0, b=1, sel=1)])
        run.return_value = subprocess.CompletedProcess([], 0, b'', b'')
        self.assertIn('Expected 1 output rows', ref.simulate(*args)[1])
        run.return_value = subprocess.CompletedProcess([], 1, b'', b'No space left on device')
        with self.assertRaises(RuntimeError):
            ref.simulate(*args)
        run.side_effect = subprocess.TimeoutExpired([], 30)
        self.assertIn('timed out', ref.simulate(*args)[1])


if __name__ == '__main__':
    unittest.main()
