"""Only self-contained synthetic transducers. No benchmark artifacts."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import examples_replay as er


HEADER = 'module bead(input clk,input clr_n,input [1:0] code,output [1:0] pigment);'
DESIGN = HEADER + """
reg [1:0] stash;
always @(posedge clk or negedge clr_n)
  if (!clr_n) stash <= 2'd3;
  else stash <= stash ^ code;
assign pigment = stash ^ 2'd2;
endmodule"""
STEP = dict(bits=2, body="""let q := if p_clr_n = 0#1 then 3#2 else p_state ^^^ p_code
q ++ (q ^^^ 2#2)""",visible=False)
IMPORT = dict(STEP, reset=['clr_n',0,3],state=[['stash',2]])
SPEC = dict(bits=3, body="""let saved := BitVec.extractLsb' 0 2 p_state
let q := if p_clr_n = 0#1 then 3#2 else saved ^^^ p_code
(0#1 ++ q) ++ (q ^^^ 2#2)""",visible=False)
ZERO = dict(SPEC,body=SPEC['body'].replace('2#2','0#2'))
LATE = dict(SPEC,body=SPEC['body'].replace('saved ^^^ p_code','saved + p_code'))


class Replay(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def run_case(self,code=DESIGN,circuit=IMPORT,spec=SPEC,reset=('clr_n',0)):
        return er.replay(self.folder,{'header':HEADER},code,circuit,spec,reset)

    def test_async_distinct_states(self):
        self.assertEqual(self.run_case(),dict(status='matched',steps=128))

    def test_mismatch_immediate(self):
        r = self.run_case(spec=ZERO)
        self.assertEqual(r['status'],'counterexample',r)
        self.assertEqual(len(r['witness']['rows']),1)
        self.assertEqual(r['witness']['rtl'],{'pigment':1})
        self.assertEqual(r['witness']['spec'],{'pigment':3})
        proof = (self.folder/'TraceRefutation.lean').read_text()
        self.assertIn('verified (c : BitVec 2) (s : BitVec 3)',proof)

    def test_mismatch_later(self):
        r = self.run_case(spec=LATE)
        self.assertEqual(r['status'],'counterexample',r)
        self.assertGreater(len(r['witness']['rows']),1)

    def test_hidden_state_cross_check(self):
        # With a constant output, only checking the observed internal register
        # can reject this incorrect state update.
        code = DESIGN.replace("stash ^ 2'd2", "2'd0")
        circuit = dict(IMPORT,body='3#2 ++ 0#2')
        self.assertEqual(self.run_case(code,circuit,circuit)['status'],'unknown')

    def test_synchronous(self):
        self.assertEqual(self.run_case(code=DESIGN.replace(' or negedge clr_n',''),
                                       circuit=dict(STEP,reset=None))['status'],'matched')

    def test_import_and_reset_checks(self):
        self.assertEqual(self.run_case(code=DESIGN.replace('2\'d2','2\'d0'))['status'],'unknown')
        self.assertEqual(self.run_case(code=DESIGN.replace(' or negedge clr_n',''))['status'],'unknown')
        self.assertEqual(self.run_case(reset=('clr_n',1))['status'],'unknown')
        self.assertEqual(self.run_case(reset=None)['status'],'unknown')
        self.assertEqual(self.run_case(circuit=dict(IMPORT,reset=['clr_n',0,1]))['status'],'unknown')

    def test_no_refutation_from_ambiguous_reset(self):
        spec = dict(SPEC,body=SPEC['body'].replace('then 3#2','then saved'))
        self.assertEqual(self.run_case(spec=spec)['status'],'unknown')
        self.assertFalse((self.folder/'TraceRefutation.lean').exists())

    def test_failed_proof_or_second_replay(self):
        with patch.object(er.check,'check_lean',return_value=(False,'tool timed out')):
            self.assertEqual(self.run_case(spec=ZERO)['status'],'unknown')
        native = er._native
        def divergent(*args):
            ys = native(*args)
            if len(ys)==1:
                ys[0] ^= 1
            return ys
        with patch.object(er,'_native',side_effect=divergent):
            self.assertEqual(self.run_case(spec=ZERO)['status'],'unknown')
        self.assertFalse((self.folder/'TraceRefutation.lean').exists())

    def test_no_reset_visible(self):
        header = 'module bead(input clk, input pulse, output reg lit);'
        code = header+' always @(posedge clk) lit <= pulse ^ lit; endmodule'
        circuit = dict(bits=1,body='let q := p_state ^^^ p_pulse\nq ++ q',visible=True)
        result = er.replay(self.folder,{'header':header},code,circuit,circuit,None)
        self.assertEqual(result['status'],'matched',result)
        bad = dict(circuit,body='p_state ++ p_state')
        result = er.replay(self.folder,{'header':header},code,circuit,bad,None)
        self.assertEqual(result['status'],'counterexample',result)


if __name__=='__main__':
    unittest.main()
