"""Synthetic Lean certificates, independent of benchmark inputs and designs."""
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import examples_proof as proof


def machine(bits, body, visible=False):
    return dict(bits=bits, body=body, visible=visible)


INPUTS = [('rst', 1), ('a', 2)]
OUTPUTS = [('y', 2)]
RESET = ['rst', 1]
ACCUMULATOR = machine(2, """let val := if p_rst = 1#1 then 0#2 else p_state + p_a
val ++ val""", True)
WIDE = machine(4, """let val := if p_rst = 1#1 then 0#2 else (BitVec.extractLsb' 0 2 p_state) + p_a
(BitVec.zeroExtend 4 val) ++ val""")


class Transducers(unittest.TestCase):
    def compare(self, impl, spec, reset=RESET, horizon=4, inputs=INPUTS, outputs=OUTPUTS):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            result = proof.prove(folder, inputs, outputs, impl, spec, reset, horizon)
            path = folder/'Proof.lean'
            if result['status'] in ('bounded', 'proved'):
                self.assertEqual(result['proof'], sha256(path.read_bytes()).hexdigest())
                self.certificate = path.read_text()
                for name in ('Spec.lean', 'Circuit.lean'):
                    self.assertIn((folder/name).read_text(), self.certificate)
                self.assertIn('#print axioms verified', self.certificate)
                self.assertNotIn('sorry', self.certificate)
            else:
                self.assertFalse(path.exists())
            return result

    def test_full_trace_from_common_arbitrary_state(self):
        alternate = machine(2, ACCUMULATOR['body'].replace('p_state + p_a', 'p_a + p_state'))
        result = self.compare(ACCUMULATOR, alternate, reset=None)
        self.assertEqual(result['status'], 'proved')
        self.assertIn('circuit = spec ∧ observe circuit q xs = observe spec q xs', self.certificate)

    def test_autonomous_machine_and_multiple_outputs(self):
        step = machine(3, "p_state ++ (BitVec.extractLsb' 0 2 p_state)")
        self.assertEqual(self.compare(step, step, inputs=[], outputs=[('state', 1), ('y', 1)],
                                      reset=None)['status'], 'proved')

    def test_different_widths_only_get_bounded_certificate(self):
        result = self.compare(ACCUMULATOR, WIDE)
        self.assertEqual(result['status'], 'bounded')
        self.assertEqual(result['horizon'], 4)
        self.assertIn('(initC : BitVec 2) (initS : BitVec 4)', self.certificate)
        self.assertIn('let y0 := circuit 1#1 x0_1 q', self.certificate)
        self.assertIn('let y3 := spec x3_0 x3_1', self.certificate)
        self.assertEqual(self.compare(ACCUMULATOR, WIDE, reset=None)['status'], 'unknown')

    def test_state_differences_invisible_after_reset(self):
        left = machine(2, 'p_state ++ p_a')
        right = machine(2, '(~~~p_state) ++ p_a')
        self.assertEqual(self.compare(left, right)['status'], 'bounded')
        self.assertEqual(self.compare(left, right, reset=None)['status'], 'unknown')

    def test_negative_cases_include_reset_and_last_cycle(self):
        # First three visible outputs agree. A high bit becomes observable at t=3.
        left = machine(2, 'let v := if p_rst = 1#1 then 0#2 else p_state + 1#2\nv ++ 0#2')
        right = machine(2, left['body'].replace('v ++ 0#2',
                                                'v ++ (if v = 3#2 then 1#2 else 0#2)'))
        self.assertEqual(self.compare(left, right, horizon=3)['status'], 'bounded')
        self.assertEqual(self.compare(left, right, horizon=4)['status'], 'unknown')
        wrong_reset = machine(4, WIDE['body'].replace('then 0#2', 'then 1#2'))
        self.assertEqual(self.compare(ACCUMULATOR, wrong_reset, horizon=1)['status'], 'unknown')

    def test_active_low_and_arbitrary_initial_values(self):
        a = machine(2, ACCUMULATOR['body'].replace('= 1#1', '= 0#1'))
        b = machine(4, WIDE['body'].replace('= 1#1', '= 0#1'))
        self.assertEqual(self.compare(a, b, reset=['rst', 0])['status'], 'bounded')
        self.assertEqual(self.compare(a, b, reset=['rst', 1])['status'], 'unknown')

    def test_reset_independence_includes_output_and_hidden_state(self):
        reset_to_data = machine(2, 'if p_rst = 0#1 then p_a ++ p_a else p_state ++ p_a')
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)/'Initialized.lean'
            for wrong in [machine(2, 'p_state ++ p_a'), machine(2, 'p_a ++ p_state'),
                          machine(2, 'if p_a = 2#2 then p_state ++ p_state else 0#4')]:
                self.assertFalse(proof.initialized(tmp, INPUTS, OUTPUTS, wrong, RESET))
            self.assertFalse(proof.initialized(tmp, INPUTS, OUTPUTS, reset_to_data, RESET))
            self.assertFalse(proof.initialized(tmp, INPUTS, OUTPUTS, reset_to_data, None))
            self.assertFalse(target.exists())
            self.assertTrue(proof.initialized(tmp, INPUTS, OUTPUTS, reset_to_data, ['rst', 0]))
            self.assertIn('stepFn 0#1 arg1 q = stepFn 0#1 arg1 r', target.read_text())
            self.assertTrue(proof.check.check_lean(target.read_text())[0])

    def test_failed_checker_cannot_approve(self):
        with patch.object(proof.check, 'check_lean', return_value=(False, 'timeout')):
            self.assertEqual(self.compare(ACCUMULATOR, ACCUMULATOR)['status'], 'unknown')

    def test_invalid_inputs_rejected_before_compilation(self):
        with patch.object(proof.check, 'check_lean') as checker:
            for reset in (['rst', 2], ['a', 0], ['missing', 1], ['rst', True]):
                self.assertEqual(self.compare(ACCUMULATOR, WIDE, reset=reset)['status'], 'unknown')
            for invalid in (machine(2, '0#4\n#eval 4'), machine(-1, '0#4'),
                            machine(3, '0#5', True), machine(2, 'p_invented')):
                self.assertEqual(self.compare(invalid, WIDE)['status'], 'unknown')
            self.assertEqual(self.compare(ACCUMULATOR, WIDE, horizon=0)['status'], 'unknown')
            checker.assert_not_called()


if __name__ == '__main__':
    unittest.main()
