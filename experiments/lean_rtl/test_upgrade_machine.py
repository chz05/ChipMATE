from pathlib import Path
import tempfile
import unittest
import upgrade_machine as m

HEADER='module Stamp(input clk,input [1:0] ink,input clear,output reg [2:0] hue);'
ITEM=dict(header=HEADER,question='A synchronous stamp shows one of four shades after each rising edge.')
RTL=HEADER+"""
always @(posedge clk)
 if (clear) hue <= 3'd2;
 else case (ink)
  0: hue <= 3'd7;
  1: hue <= 3'd6;
  2: hue <= 3'd5;
  3: hue <= 3'd4;
 endcase
endmodule"""
MODEL=dict(bits=3,visible=True,reset=['clear',1],body='let y := if p_clear = 1#1 then 2#3 else 7#3 - BitVec.zeroExtend 3 p_ink\ny ++ y')


class Explicit(unittest.TestCase):
    def test_total_and_wrong(self):
        with tempfile.TemporaryDirectory() as tmp:
            evidence=dict(initialization_checked=True,agreement=False)
            correct=m.verify(Path(tmp)/'yes','test',ITEM,RTL,MODEL,evidence)
            self.assertEqual(correct['status'],'proved',correct)
            wrong=m.verify(Path(tmp)/'no','test',ITEM,RTL.replace("3'd6","3'd3"),MODEL,evidence)
            self.assertEqual(wrong['status'],'counterexample',wrong)

    def test_missing_event(self):
        with self.assertRaises(ValueError):
            m.translate(ITEM,RTL.replace('posedge','negedge'))


if __name__=='__main__':
    unittest.main()
