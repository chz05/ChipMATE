"""Only handwritten synthetic modules, including both polarities and abstention."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import select_reset as reset


HEADER = 'module unit(input clk,input rst_n,input [2:0] d,output reg [2:0] q);'
LAW = "rst_n is an active-low asynchronous reset that sets q to 3'b101."
ITEM = dict(header=HEADER,question=LAW)
GOOD = HEADER+" always @(posedge clk or negedge rst_n) if (!rst_n) q<=3'd5; else q<=d; endmodule"


def certify(code,item=ITEM):
    with TemporaryDirectory() as tmp:
        status = reset.certify(tmp,item,code,reset.async_law(item))
        if status!='unknown':
            assert (Path(tmp)/'Proof.lean').is_file()
            assert (Path(tmp)/'reset.json').is_file()
        return status


class ResetTests(unittest.TestCase):
    def test_nonzero_reset(self):
        self.assertEqual(reset.async_law(ITEM),dict(reset='rst_n',active=0,outputs={'q':5}))
        self.assertEqual(certify(GOOD),'proved')
        self.assertEqual(certify(GOOD.replace("3'd5","3'd3")),'refuted')

    def test_high_and_multiple_outputs(self):
        item = dict(header='module top(input clk,input rst,input in,output reg flag,output reg [1:0] count);',
                    question='rst is an active high asynchronous reset. While rst is high, all outputs are 0.')
        code = item['header']+""" always @(posedge clk or posedge rst) begin
             if (rst) begin count <= 2'd0; flag <= 0; end
             else begin flag <= in; count <= count+1; end end
             endmodule"""
        self.assertEqual(reset.async_law(item)['outputs'],{'flag':0, 'count':0})
        self.assertEqual(certify(code,item),'proved')
        self.assertEqual(certify(code.replace("2'd0","2'd2"),item),'refuted')

    def test_ambiguous_text(self):
        for q in [LAW.split(' that')[0], LAW.replace('asynchronous','synchronous'),
                  LAW.replace('active-low ',''),LAW.replace('101','1x1'),
                  LAW.replace("3'b101","2'b11"), LAW+' q is 0 while rst_n is low.',
                  LAW+' rst_n is an active-high asynchronous reset.']:
            self.assertIsNone(reset.async_law(dict(ITEM,question=q)),q)
        self.assertIsNone(reset.async_law(dict(ITEM,header=HEADER.replace('input clk','input clk,input rst'))))

    def test_bad_register_paths(self):
        for code in [GOOD.replace(' or negedge rst_n',''),
                     GOOD.replace('negedge rst_n','posedge rst_n').replace('!rst_n','rst_n'),
                     GOOD.replace("3'd5","3'b0x1"), GOOD.replace("3'd5","d"),
                     GOOD.replace("3'd5","q"), GOOD.replace("3'd5","q + 1'b1"),
                     GOOD.replace('output reg','output wire').split(' always')[0]+' assign q=d; endmodule',
                     GOOD.replace('input [2:0] d','input [1:0] d')]:
            self.assertEqual(certify(code),'unknown',code)

    def test_requires_replay_and_lean(self):
        with patch.object(reset.sim,'verilog',return_value=([{'q':0},{'q':0}],None)):
            self.assertEqual(certify(GOOD),'unknown')
        with patch.object(reset.check,'check_lean',return_value=(False,'')):
            self.assertEqual(certify(GOOD),'unknown')

    def test_law_identity(self):
        with TemporaryDirectory() as tmp:
            self.assertEqual(reset.certify(tmp,ITEM,GOOD,dict(reset='rst_n',active=0,outputs={'q':1})),
                             'unknown')


if __name__=='__main__':
    unittest.main()
