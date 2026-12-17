"""Purely synthetic edge-alignment and formal checking tests."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import select_wave as wave


HEADER='module TopModule(input clk,input a,output reg q);'
ITEM=dict(header=HEADER,question="""Positive edge simulation waveform
time clk a q
0ns 0 x x
5ns 1 0 0
10ns 0 0 0
15ns 1 1 0
20ns 0 1 0
25ns 1 0 1
30ns 0 0 1
35ns 1 1 0""")
CODE=HEADER+' always @(posedge clk) q <= a; endmodule'


class TestWave(unittest.TestCase):
    def test_all_steps_and_replay(self):
        with TemporaryDirectory() as tmp:
            self.assertEqual(wave.certify(Path(tmp)/'a',ITEM,CODE),'proved')
            self.assertEqual(wave.certify(Path(tmp)/'b',ITEM,CODE.replace('<= a','<= ~a')),'refuted')
            self.assertEqual((Path(tmp)/'a/Proof.lean').read_text().count('circuit '),4)

    def test_unavailable_lean(self):
        with TemporaryDirectory() as tmp, patch.object(wave.check,'check_lean',return_value=(False,'')):
            self.assertEqual(wave.certify(tmp,ITEM,CODE),'unknown')

    def test_invalid_traces(self):
        for bad in ['20ns 0 x 0','20ns 0 1 1','20ns 0 1 x','15ns 0 1 0']:
            item=dict(ITEM,question=ITEM['question'].replace('20ns 0 1 0',bad))
            with self.assertRaises(ValueError):
                wave._steps(item,wave.check.interface(item))


if __name__=='__main__':
    unittest.main()
