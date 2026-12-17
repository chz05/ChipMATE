"""End-to-end formal verification on a fictional lesson, without any benchmark files."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import examples_bank
import examples_state
import examples_temporal

HEADER='module Assay(input clk, input clear, input [1:0] ore, output hit);'
RTL=HEADER+"""
  reg [2:0] mass;
  always @(posedge clk) begin
    if (clear) mass <= 3'd3;
    else mass <= mass + {1'b0,ore};
  end
  assign hit = (mass == 3'd6);
endmodule"""
ITEM=dict(header=HEADER,question='A synchronous assay with a hidden mass register.')


class Integration(unittest.TestCase):
    def test_hidden_state_and_concrete_refutation(self):
        lesson=examples_bank.HIDDEN[0]
        sig=examples_state.signature(ITEM)
        body=f'STATE_BITS 3\nRESET clear 1\n```lean\n{lesson.lean}\n```'
        spec=examples_state.parse(sig,body)
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)
            self.assertTrue(examples_temporal.proof.initialized(
                folder/'spec',sig.inputs[:-1],sig.outputs,spec,spec['reset']))
            correct=examples_temporal.check_candidate(folder/'certified','dummy',ITEM,
                                                       RTL,sig,spec,False,True)
            self.assertEqual(correct['status'],'proved')
            self.assertTrue(correct['has_hidden'])
            self.assertTrue((folder/'certified'/'Proof.lean').exists())
            fault=RTL.replace("3'd6","3'd3")
            invalid=examples_temporal.check_candidate(folder/'rejected','dummy',ITEM,
                                                       fault,sig,spec,False,True)
            self.assertEqual(invalid['status'],'counterexample')
            self.assertTrue((folder/'rejected'/'TraceRefutation.lean').exists())
            self.assertFalse((folder/'rejected'/'Proof.lean').exists())


if __name__=='__main__':
    unittest.main()
