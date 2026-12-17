"""Synthetic default-only adapters, real import, and width/side-effect rejection."""
from pathlib import Path
import tempfile
import unittest

import dual_checks as check
from select_default import adapt
from select_import import signature
import tri_import


HEADER = ('module invert #(parameter W=3, parameter NUM=1) '
          '(input wire [W-1:0] a, output wire [W*NUM-1:0] b);')
BODY = ' wire [W-1:0] a_bar = ~a; assign b=a_bar; endmodule'
DUT = HEADER+BODY


class TestSpecialization(unittest.TestCase):
    def test_import(self):
        original = dict(header=HEADER, question='Bitwise inversion')
        item, code = adapt(original, DUT)
        self.assertEqual(original['header'], HEADER)
        self.assertEqual(item['question'], original['question'])
        self.assertEqual(item['header'], 'module TopModule (input wire [2:0] a, output wire [2:0] b);')
        self.assertIn('localparam W = 3;',code)
        self.assertTrue(code.endswith(BODY))
        self.assertEqual(signature(original), signature(item))
        native = check.sim.stimuli(HEADER,42)
        adapted = check.sim.stimuli(item['header'],42)
        self.assertEqual(native.rows,adapted.rows)
        self.assertEqual(check.sim.verilog(DUT,native),check.sim.verilog(code,adapted))
        sig = signature(item)
        rows = check.domain(sig)
        expected = [dict(b=v['a']^7) for v in rows]
        self.assertEqual(check.simulate(sig,code,rows),(expected,None))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            self.assertEqual(tri_import.translate(path,sig,code)['status'],'imported')
            body = (path/'Circuit.lean').read_text().split(':=',1)[1].strip()
            self.assertEqual(check.values(sig,body,rows),expected)

    def test_same_width_different_default_is_rejected(self):
        header = 'module gated #(parameter ENABLE=1)(input x, output y);'
        code = header+' assign y=ENABLE ? x : 0; endmodule'
        _, copy = adapt(dict(header=header),code)
        self.assertIn('localparam ENABLE = 1;',copy)
        with self.assertRaises(check.Invalid):
            adapt(dict(header=header),code.replace('ENABLE=1','ENABLE=0'))

    def test_rejected(self):
        for candidate in (
            DUT.replace('W-1:0] a','W:0] a'), DUT.replace('W-1:0] a','0:W-1] a'),
            DUT.replace('a, output','x, output'), DUT.replace('invert','wrong_name'),
            DUT.replace('parameter W','parameter signed W'), DUT.replace('wire [','wire signed ['),
            DUT.replace('parameter W=3','parameter W=$random'), DUT.replace('W=3','W=2+1'),
            DUT.replace('W-1:0','W**9:0'), DUT.replace('W=3','W=10000000000'),
            DUT.replace('assign b', 'defparam W=4; assign b'),
            DUT.replace('assign b', 'initial $display("unsafe"); assign b'),
            DUT.replace('assign b', 'assign #1 b'),
            DUT.replace('assign b=a_bar','always @(negedge a) b=a_bar'),
            DUT.replace('assign b','// assign b'), DUT+' module other; endmodule',
        ):
            with self.subTest(candidate=candidate),self.assertRaises(check.Invalid):
                adapt(dict(header=HEADER),candidate)


if __name__=='__main__':
    unittest.main()
