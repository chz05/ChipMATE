import unittest
import chipmate_v_compat as compat
from chipmate_v_compat import normalize,pair


class TestNames(unittest.TestCase):
    def test_declaration(self):
        for header in ('','// module other\n','`timescale 1ns/1ps\n'):
            code = header+'module RefModule(input x,output y); assign y=x; endmodule : RefModule'
            self.assertEqual(normalize(code,'D'), 'module D(input x,output y); assign y=x; endmodule : D')

    def test_reject_external(self):
        for code in ('module TopModule(); RefModule ref1(); endmodule',
                     'module RefModule(); RefModule x(); endmodule',
                     'module RefModule(); endmodule module Other(); endmodule',
                     'module RefModule(); initial $finish; endmodule',
                     'module RefModule(); stim_tb x(); endmodule'):
            self.assertEqual(normalize(code,'TopModule'),'')

    def test_local_override(self):
        code = 'module RefModule(); endmodule'
        self.assertFalse(pair.sim.prepare_dut(code,'TopModule'))
        with compat.adapter():
            self.assertEqual(pair.sim.prepare_dut(code,'TopModule'),'module TopModule(); endmodule')
        self.assertFalse(pair.sim.prepare_dut(code,'TopModule'))


if __name__=='__main__':
    unittest.main()
