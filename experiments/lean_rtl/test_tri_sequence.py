"""Real Lean check of the visible-state trace theorem on a synthetic enable register."""
import unittest

import tri_sequence as seq
from tri_inputs import check


class TestSequence(unittest.TestCase):
    def test_enabled(self):
        sig = check.Interface([('enable',1),('d',3),('previous',3)], [('q',3)], 'clk')
        body = 'if p_enable == 1#1 then p_d else p_previous'
        defs = ''.join(check.lean._definition(n,sig.inputs,sig.outputs,body) for n in ('circuit','spec'))
        s = check.lean._PRE + defs + '\n' + check.goal(sig) + '\n  intros\n  rfl\n#print axioms verified\n'
        self.assertIn('theorem all_steps',seq.verify(sig,s))

    def test_hidden_state_is_not_a_trace_certificate(self):
        sig = check.Interface([('previous',1)], [('q',3)], 'clk')
        with self.assertRaises((RuntimeError,ValueError,AssertionError)):
            seq.source(sig, '')


if __name__=='__main__':
    unittest.main()
