"""Synthetic native module import checks, independent of all benchmark data."""
from pathlib import Path
import tempfile
import unittest

import dual_checks as check
from select_import import canonical, signature
import tri_import


HEADER = 'module invert(input [1:0] a, output [1:0] y);'
DUT = HEADER+' wire [1:0] invert_path = ~a; assign y=invert_path; endmodule'
REG = 'module sync_reg(input clk, input [1:0] a, output reg [1:0] y);'
REGISTER = REG+' always @(posedge clk) y <= a; endmodule'


class TestPrivateImport(unittest.TestCase):
    def test_real_import(self):
        for header, code in ((HEADER,DUT), (REG,REGISTER)):
            with self.subTest(header=header), tempfile.TemporaryDirectory() as tmp:
                item = dict(header=header)
                original = code.encode()
                sig = signature(item)
                copy = canonical(item,code)
                self.assertEqual(original,code.encode())
                self.assertEqual(copy,code.replace(header.split()[1].split('(')[0],'TopModule',1))
                path = Path(tmp)
                result = tri_import.translate(path,sig,copy)
                self.assertEqual(result['status'],'imported')
                self.assertEqual((path/'Design.sv').read_text(),copy)
                self.assertTrue((path/'Circuit.lean').exists())

    def test_signature(self):
        self.assertEqual(signature(dict(header=REG)),
                         check.Interface([('a',2),('previous',2)],[('y',2)],'clk'))
        renamed = dict(header=REG.replace('sync_reg','TopModule'))
        self.assertEqual(signature(renamed),check.interface(renamed))
        self.assertEqual(canonical(renamed,REGISTER.replace('sync_reg','TopModule')),
                         REGISTER.replace('sync_reg','TopModule'))
        param = dict(header='module foo #(parameter W=5)(input [W-1:0] a, output y);')
        self.assertEqual(signature(param),check.Interface([('a',5)],[('y',1)],None))
        with self.assertRaises(check.Invalid):
            canonical(param,param['header']+' assign y=a[0]; endmodule')
        with self.assertRaises(check.Invalid):
            signature(dict(header='module foo(input clk,input previous,output z);'))

    def test_fail_closed(self):
        for invalid in ('', '   ', DUT.replace('module invert','module adder'),
                        DUT.replace('module invert','module TopModule'),
                        DUT.replace('invert_path','TopModule'),
                        DUT.replace('invert_path','invert'),
                        DUT.replace('~a','remote.a'),
                        DUT.replace('~a','2\'bx'),
                        DUT.replace('~a','"a"'),
                        DUT.replace('~a','`macro'),
                        DUT.replace('~a','/* note */a'),
                        DUT.replace('~a','// note\na'),
                        DUT.replace('~a','\\fake '),
                        DUT.replace('~a','$random'),
                        DUT.replace('~a','~'),
                        DUT.replace('output [1:0] y','output y'),
                        DUT.replace('input [1:0] a','input [1:0] b'),
                        DUT.replace('input [1:0] a','inout [1:0] a'),
                        DUT.replace('input [1:0] a, output [1:0] y','output [1:0] y, input [1:0] a'),
                        DUT+' module dummy(); endmodule',
                        DUT+' : invert',
                        HEADER+' peer other(a,y); endmodule',
                        HEADER+' initial y=0; endmodule'):
            with self.subTest(code=invalid),self.assertRaises(check.Invalid):
                canonical(dict(header=HEADER),invalid)
        for event in ('negedge clk','posedge clk or posedge a','posedge (clk)','posedge other'):
            with self.subTest(event=event),self.assertRaises(check.Invalid):
                canonical(dict(header=REG),REGISTER.replace('posedge clk',event))


if __name__=='__main__':
    unittest.main()
