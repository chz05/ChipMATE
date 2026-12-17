"""Synthetic positive and abstention cases for public combinational tables."""
import unittest

import dual_checks as check
from loop_tables import derive


def run(question, sig, header=''):
    return derive(dict(question=question,header=header), sig)


def evaluate(question, sig, header=''):
    body,_ = run(question,sig,header)
    check.lean._definition('spec',sig.inputs,sig.outputs,body)
    return [r[sig.outputs[0][0]] for r in check.values(sig,body,check.domain(sig))]


class TestTables(unittest.TestCase):
    truth = """Implement this truth table.
b | a | y
0 | 0 | 0
0 | 1 | 1
1 | 1 | 0
1 | 0 | 0"""
    pins = check.Interface([('a',1),('b',1)],[('y',1)],None)
    mux = """Implement this Karnaugh map.
xy
z   00  01  11  10
0 |  1 | 0 | 1 | 0 |
1 |  0 | 1 | 0 | 1 |

The mux takes {x,y} and connects bus[3:0].
xy = 00 is connected to bus[0], xy=01 is connected to bus[1], and so on."""
    out = check.Interface([('z',1)],[('bus',4)],None)
    header = 'output [3:0] bus'

    def test_truth_table_header_not_input_order(self):
        self.assertEqual(evaluate(self.truth,self.pins),[0,0,1,0])

    def test_numeric_mux_indices_despite_gray_order(self):
        self.assertEqual(evaluate(self.mux,self.out,self.header),[9,6])

    def test_noncanonical_axis_order(self):
        table = """Karnaugh map
x[0]
x[1] 1 0
1 | 0 | 1 |
0 | 0 | 0 |"""
        sig = check.Interface([('x',2)],[('y',1)],None)
        self.assertEqual(evaluate(table,sig,'input [1:0] x'), [0,0,1,0])
        self.assertIsNone(run(table,sig,'input [0:1] x'))

    def test_ambiguous_or_incomplete_mux(self):
        for bad in [self.mux.replace('bus[0]', 'bus[2]'),self.mux.replace('{x,y}','{y,x}'),
                    self.mux.replace('11  10','11  11'),self.mux.replace('0 |  1','1 |  1'),
                    self.mux.replace('0 |  1','0 |  d'),self.mux.replace('0 |  1','0 |  2'),
                    self.mux.replace('0 |  1','0 |  '),self.mux.split('The mux')[0]]:
            self.assertIsNone(run(bad,self.out,self.header))

    def test_non_total_or_clocked_truth_table(self):
        for bad in [self.truth.replace('b |','c |'), self.truth.replace('0 | 0','0 | 1'),
                    self.truth+'\n0 | 1 | 0', self.truth.rstrip('0'),
                    self.truth+"\nThe last row is a don't-care."]:
            self.assertIsNone(run(bad,self.pins))
        seq = check.Interface(self.pins.inputs,self.pins.outputs,'clock')
        self.assertIsNone(run(self.truth,seq))


if __name__=='__main__':
    unittest.main()
