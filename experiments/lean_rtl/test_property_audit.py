"""Synthetic circuits only. No benchmark data or model requests."""
import tempfile
import unittest

from property_audit import audit
from rtlflow import interface


class TestPropertyAudit(unittest.TestCase):
    def check(self, ports, rtl, cases, counts):
        io = interface(f'module TopModule({ports});')
        task = {'ref': f'module RefModule({ports});\n{rtl}\nendmodule'}
        with tempfile.TemporaryDirectory() as folder:
            result = audit(task, io, cases, folder)
        self.assertEqual(result, dict(zip(('matched', 'mismatched', 'unknown'), counts), reason=''))

    def test_comb_packed_outputs_and_ignored_sample(self):
        self.check('input [1:0] a, input b, output [1:0] hi, output lo',
                   'assign hi = a; assign lo = b;',
                   [dict(inputs=[[2, 1], [3, 0], [1, 0]], expected=[5, None, 1])], (1, 1, 0))

    def test_clock_consumes_previous_sample_and_fresh_state(self):
        self.check('input clk, input [2:0] d, output reg [2:0] q, output live',
                   'always @(posedge clk) q <= d; assign live = d[0];',
                   [dict(inputs=[[2], [3], [4]], expected=[0, 5, 6]),
                    dict(inputs=[[7], [2]], expected=[6, 14])], (3, 0, 2))

    def test_z_and_partial_unknown(self):
        self.check('input a, output [1:0] y', "assign y = {a, 1'bz};",
                   [dict(inputs=[[1]], expected=[3])], (0, 0, 1))

    def test_large_values(self):
        high = 1 << 255
        self.check('input [255:0] a, output y', 'assign y = a[255];',
                   [dict(inputs=[[high], [high-1]], expected=[1, 0])], (2, 0, 0))

    def test_empty_and_invalid(self):
        for cases in ([], [dict(inputs=[[0]], expected=[None])]):
            self.check('input a, output y', 'assign y = a;', cases, (0, 0, 0))
        for case in [dict(inputs=[[2]], expected=[0]), dict(inputs=[[]], expected=[0]),
                     dict(inputs=[[0]], expected=[2]), dict(inputs=[[0]], expected=[]),
                     dict(inputs=[[0]] * 21, expected=[0] * 21)]:
            with self.subTest(case=case), self.assertRaises(ValueError):
                self.check('input a, output y', 'assign y = a;', [case], (0, 0, 0))


if __name__ == '__main__':
    unittest.main()
