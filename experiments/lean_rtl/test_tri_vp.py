"""Synthetic circuits only. No model server or benchmark inputs."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from dual_checks import Interface
import tri_vp as vp


HEADER = 'module TopModule(input [1:0] x, output [1:0] a, output b);'
ITEM = dict(question='Two outputs.', header=HEADER)
RTL = HEADER+' assign a=x; assign b=x[0]; endmodule'
FLIP = RTL.replace('b=x[0]', 'b=~x[0]')


def vtext(code):
    return '```verilog\n'+code+'\n```'


def ptext(expr):
    src = 'class TopModule:\n    def eval(self, inputs):\n        x = inputs["x"]\n        return '+expr
    return '```python\n'+src+'\n```'


GOOD = ptext('dict(a=x, b=x&1)')
OPPOSITE = ptext('dict(a=x, b=1-(x&1))')


class TestPool(unittest.TestCase):
    def test_pool_and_witness(self):
        codes = [vtext(FLIP), vtext(RTL.replace('TopModule', 'RefModule')), vtext(RTL)]
        class_attr = ptext('dict(a=x, b=x&TopModule.MASK)').replace(
            'class TopModule:', 'class TopModule:\n    MASK = 1')
        obj = vp.pool(ITEM, codes, [GOOD, class_attr, OPPOSITE])
        self.assertEqual(obj.record(), dict(pick=1, scores=[1000, 2000, 2000],
                                             support=[1, 2, 2], v_failed=[False]*3, p_failed=[False]*3))
        self.assertNotIn('RefModule', obj.codes[1])
        self.assertNotIn('TopModule', json.dumps(obj.record()))
        score, v = obj.evaluate(RTL)
        self.assertEqual((score, obj.support(v)), (2000, 2))
        self.assertEqual(obj.evaluate('')[0], -1)
        witness = dict(inputs={'x':3}, rtl={'a':3,'b':0}, spec={'a':3,'b':1})
        sig = Interface([('x',2)], [('a',2),('b',1)], None)
        saved = deepcopy(witness)
        self.assertEqual(obj.votes(sig, witness), ['spec', 'spec', 'rtl'])
        self.assertEqual(saved, witness)
        self.assertEqual(obj.votes(sig, dict(witness, inputs={'x':4})), ['unknown']*3)
        self.assertEqual(obj.votes(sig, dict(witness, spec=witness['rtl'])), ['unknown']*3)

    def test_malformed_rows_and_failures(self):
        obj = vp.pool(ITEM, ['', vtext(RTL), ''], [
            ptext('dict(a=x, b=x&1, extra=0)'), ptext('dict(a=x, b=2)'), ptext('dict(a=x, b=str(x&1))')])
        self.assertEqual(obj.scores, [-1, 0, -1])
        self.assertEqual(obj.pick, 1)
        self.assertEqual(obj.support(obj.vs[1]), 0)
        for row in [dict(a=0, b=None), dict(a=0,b=-1), dict(a=4,b=0),
                    dict(a=1,b=2), dict(a=0,c=0), dict(a=True,b=0)]:
            with self.subTest(row=row):
                invalid = ([row]*1000, None)
                obj.ps = [invalid]*3
                self.assertEqual(obj._score(invalid), 0)
                self.assertEqual(obj.support(invalid), 0)

    def test_all_invalid(self):
        obj = vp.pool(ITEM, ['', vtext(HEADER+' bad syntax; endmodule'), ''], ['']*3)
        self.assertEqual((obj.pick, obj.scores), (1, [-1]*3))
        self.assertEqual(obj.record()['p_failed'], [True]*3)
        self.assertEqual(obj.evaluate(RTL)[0], 0)
        with self.assertRaises(ValueError):
            vp.pool(ITEM, [], ['']*3)


class TestObservedState(unittest.TestCase):
    def test_vote_requires_unambiguous_reachable_transition(self):
        x = {'x':1}
        # The first two inputs are warm-up only. There is no output stored for either.
        signal = vp.sim.Signals('TopModule', [('x',1)], [('a',2), ('b',1)],
                                [x, x, {'x':0}, x, {'x':0}, x], 2, '')
        sig = Interface([('x',1), ('previous',3)], signal.outputs, 'clk')
        prev, rtl, spec = dict(a=1,b=0), dict(a=2,b=0), dict(a=3,b=1)
        witness = dict(inputs=dict(x=1,previous=2), rtl=rtl, spec=spec)
        ps = [([prev, rtl, prev, spec], None), ([prev, spec, prev, spec], None),
              ([dict(a=None,b=0), spec, rtl, spec], None)]
        obj = vp.Pool([], ['']*3, signal, [], ps, [], 0)
        with patch.object(vp.sim, 'python', side_effect=AssertionError('no state injection')):
            self.assertEqual(obj.votes(sig, witness), ['unknown', 'spec', 'unknown'])
            self.assertEqual(obj.votes(sig, dict(witness, inputs=dict(x=0, previous=2))),
                             ['unknown']*3)
            obj.ps = [([prev, prev, prev, prev], None), (None, 'failed'),
                      ([prev, rtl, prev, rtl], None)]
            self.assertEqual(obj.votes(sig, witness), ['other', 'unknown', 'rtl'])


if __name__ == '__main__':
    unittest.main()
