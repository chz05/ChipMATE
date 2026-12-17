"""Synthetic circuits with observable and hidden asynchronous registers."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import sampled_reset as sr


HEADER = 'module kiln(input clk,input rst_n,input [2:0] ore,output reg [2:0] ash);'
ITEM = dict(header=HEADER, question="rst_n is an active-low asynchronous reset that sets ash to 3'd3.")
RTL = HEADER + """
always @(posedge clk or negedge rst_n)
  if (!rst_n) ash <= 3'd3;
  else ash <= ash ^ ore;
endmodule"""


def definition(item, body):
    sig = sr.select_import.signature(item)
    return sr.lean._definition('spec', sig.inputs, sig.outputs, body)


SPEC = definition(ITEM, 'let folded := p_ore ^^^ p_previous\nif p_rst_n = 0#1 then 3#3 else folded')


class SampledReset(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)/'evidence'

    def test_active_low_recurrent_visible_register(self):
        r = sr.verify(self.folder, ITEM, RTL, SPEC)
        self.assertEqual(r['status'], 'proved', r)
        self.assertTrue(r['diagnostic_only'])
        self.assertEqual(r['steps'], 128)
        self.assertIn(SPEC, (self.folder/'VisibleReset.lean').read_text())
        self.assertIn('List Stimulus', (self.folder/'Proof.lean').read_text())
        self.assertTrue((self.folder/'assertion'/'Proof.lean').is_file())

    def test_active_high_packed_outputs(self):
        header = 'module dial(input clk,input rst,input ink,output reg mark,output reg [1:0] hue);'
        item = dict(header=header, question="rst is an active-high asynchronous reset. "
                    "When rst is high, mark is 1. When rst is high, hue is 2'b10.")
        code = header + """
always @(posedge clk or posedge rst)
  if (rst) begin mark <= 1'b1; hue <= 2'd2; end
  else begin mark <= ink; hue <= {mark, hue[1]}; end
endmodule"""
        body = "if p_rst = 1#1 then 6#3 else p_ink ++ BitVec.extractLsb' 1 2 p_previous"
        r = sr.verify(self.folder, item, code, definition(item, body))
        self.assertEqual(r['status'], 'proved', r)

    def test_replayed_logic_counterexample(self):
        r = sr.verify(self.folder, ITEM, RTL.replace('ash ^ ore', 'ash | ore'), SPEC)
        self.assertEqual(r['status'], 'counterexample', r)
        self.assertTrue(r['diagnostic_only'])
        self.assertNotEqual(r['witness']['rtl'], r['witness']['spec'])
        self.assertEqual(r['witness']['rows'][0]['rst_n'], 0)
        self.assertTrue((self.folder/'TraceRefutation.lean').is_file())
        self.assertFalse((self.folder/'Proof.lean').exists())

    def test_refuse_ambiguous_reset_clock_and_hidden_state(self):
        hidden = HEADER + """
reg flash;
always @(posedge clk or negedge rst_n)
  if (!rst_n) begin ash <= 3'd3; flash <= 1'b0; end
  else begin ash <= ash ^ ore ^ {flash,2'b11}; flash <= !flash; end
endmodule"""
        for item, code in [
            (dict(ITEM, question='active low asynchronous reset'), RTL),
            (dict(ITEM, question=ITEM['question'].replace('active-low', 'active-high')), RTL),
            (ITEM, RTL.replace(' or negedge rst_n', '')),
            (ITEM, RTL.replace('posedge clk', 'negedge clk')),
            (ITEM, RTL.replace("3'd3", "3'd5")),
            (ITEM, hidden),
        ]:
            with self.subTest(item=item, code=code):
                r = sr.verify(self.folder, item, code, SPEC)
                self.assertEqual(r['status'], 'unsupported', r)
                self.assertFalse(self.folder.exists())

    def test_refuse_wrong_specification_or_reset(self):
        for spec in [SPEC.replace('3#3', '2#3'), SPEC + '#eval 1\n',
                     SPEC.replace('p_previous', 'p_somewhere')]:
            with self.subTest(spec=spec):
                r = sr.verify(self.folder, ITEM, RTL, spec)
                self.assertIn(r['status'], ('unsupported', 'unknown'), r)
                self.assertFalse(self.folder.exists())

    def test_unconfirmed_async_assertion(self):
        with patch.object(sr.select_reset, 'certify', return_value='unknown'):
            r = sr.verify(self.folder, ITEM, RTL, SPEC)
        self.assertEqual(r['status'], 'unknown')
        self.assertFalse(self.folder.exists())


if __name__ == '__main__':
    unittest.main()
