"""Synthetic traces only. Run with the pinned Sparkle build and Lean toolchain."""
from pathlib import Path
import tempfile
import unittest

from property_lean import check
from rtlflow import body_from, interface


class TestLeanProperties(unittest.TestCase):
    def setUp(self):
        self.dest = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def run_case(self, header, expression, cases):
        io = interface(header)
        body = body_from(expression, io)
        return check(body, io, cases, self.dest)

    def test_packing_and_mask(self):
        row = self.run_case('module Top(input [2:0] x, input y, output [2:0] a, output b);',
                            'p_x ++ p_y', [dict(inputs=[[3, 1], [4, 0]], expected=[7, None])])
        self.assertEqual(row['status'], 'pass')
        self.assertEqual(row['actual'], [[7, 8]])

    def test_feedback_counter_resets_between_traces(self):
        body = '''Signal.loop fun (q : Signal dom (BitVec 5)) =>
  Signal.register 0#5 (q + p_x)'''
        cases = [dict(inputs=[[31], [3], [4]], expected=[0, 31, 2]),
                 dict(inputs=[[5], [6]], expected=[0, 5])]
        header = 'module Top(input clk, input [4:0] x, output [4:0] y);'
        self.assertEqual(self.run_case(header, body, cases)['status'], 'pass')
        cases[1]['expected'][1] = 6
        row = self.run_case(header, body, cases)
        self.assertEqual(row['status'], 'fail')
        self.assertEqual(row['actual'], [[0, 31, 2], [0, 5]])

    def test_no_inputs_and_wide_integers(self):
        n = (1 << 255) + 1
        cases = [dict(inputs=[[]], expected=[n])]
        row = self.run_case('module Top(output [255:0] y);', f'Signal.pure {n}#256', cases)
        self.assertEqual(row['status'], 'pass')
        self.assertEqual(row['actual'], [[n]])

    def test_no_vacuous_pass_or_untrusted_source(self):
        io = interface('module Top(input x, output y);')
        for cases in ([], [dict(inputs=[[1]], expected=[None])]):
            self.assertEqual(check('p_x', io, cases, self.dest)['status'], 'unknown')
        for inputs, expected in [([['1']], [1]), ([[True]], [1]), ([[0, 1]], [0]),
                                 ([[1]], [2]), ([[1]], []), ([[1]], [-1]), ([[2]], [0])]:
            with self.subTest(inputs=inputs, expected=expected), self.assertRaises(ValueError):
                check('p_x', io, [dict(inputs=inputs, expected=expected)], self.dest)
        self.assertFalse((self.dest / 'Properties.lean').exists())


if __name__ == '__main__':
    unittest.main()
