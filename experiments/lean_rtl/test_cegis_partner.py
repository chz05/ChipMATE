"""Small independent native and Python snippets for the frozen partner adapter."""
import unittest

from cegis_partner import Partner, _winner, pair


HEADER = 'module Pebble(input [1:0] hue,output [1:0] shade,output flag);'
RTL = HEADER + ' assign shade = hue; assign flag = hue[0]; endmodule'
REF = """class TopModule:
    def eval(self, inputs):
        return dict(shade=inputs['hue'], flag=inputs['hue'] & 1)
"""
SYNC = 'module Etch(input clk,input clear,input tick,output mint);'
REF_SYNC = """class TopModule:
    def __init__(self):
        self.mint = 0
    def eval(self, inputs):
        self.mint = 0 if inputs['clear'] else self.mint ^ inputs['tick']
        return dict(mint=self.mint)
"""


def instance(header, ref):
    signal = pair.sim.stimuli(header, pair.SEED + 2)
    return Partner(ref, signal, pair.sim.python(ref, signal), 1.)


class Matched(unittest.TestCase):
    def test_output_agreement(self):
        match = instance(HEADER, REF)
        self.assertEqual(match.agreement(RTL), 1.)
        self.assertEqual(match.agreement(RTL.replace('= hue[0]', '= ~hue[0]')), .5)
        self.assertIsNone(match.agreement(''))
        self.assertEqual(match.observe({'inputs': {'hue': 3}}), {'shade': 3, 'flag': 1})
        self.assertIsNone(match.observe({'inputs': {'hue': 4}}))
        self.assertIsNone(match.observe({'rows': [{'hue': 1}]}))

    def test_restarts_for_each_counterexample(self):
        match = instance(SYNC, REF_SYNC)
        rows = [dict(clear=1, tick=1), dict(clear=0, tick=1)]
        self.assertEqual(match.observe(dict(rows=rows)), {'mint': 1})
        self.assertEqual(match.observe(dict(rows=rows + rows[1:])), {'mint': 0})
        self.assertEqual(match.observe(dict(rows=rows)), {'mint': 1})
        self.assertIsNone(match.observe(dict(rows=[])))
        self.assertIsNone(match.observe(dict(inputs=rows[0])))

    def test_first_best_and_all_zero(self):
        history = [dict(picked=1, rates=[.2,.9,.9]), dict(picked=2, rates=[.8,.7,.9])]
        self.assertEqual(_winner(history, ['v'] * 6), ([0, 1], .9))
        self.assertEqual(_winner([dict(picked=2, rates=[0.,0.,0.])], ['v'] * 3),
                         ([0, 2], -1.))


if __name__ == '__main__':
    unittest.main()
