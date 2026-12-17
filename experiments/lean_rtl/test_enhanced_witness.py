"""Synthetic solver and RTL replays, independent of model and benchmark files."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import dual_checks as check
import enhanced_witness as recovery
import proof_kernel


SIG = check.Interface([('kiln', 13), ('ore', 7), ('rune', 3)], [('hot', 1)], None)
RTL = """module TopModule(input [12:0] kiln, input [6:0] ore, input [2:0] rune, output hot);
  assign hot = 1'b0;
endmodule"""
CIRCUIT = proof_kernel._definition('circuit', SIG.inputs, SIG.outputs, '0#1')
SPEC = proof_kernel._definition('spec', SIG.inputs, SIG.outputs,
                                 'if p_kiln = 31#13 ∧ p_ore = 31#7 then 1#1 else 0#1')
HEADER = 'Proof.lean:11:2: error: The prover found a counterexample, consider the following assignment:\n'
LOG = HEADER + 'p_kiln✝ = 31#13\np_ore✝ = 31#7'
ROW = {'kiln': 31, 'ore': 31, 'rune': 0}


class Witness(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)/'witness'

    def test_actual_solver_and_native_replay(self):
        for intro in ['intros', 'intro' + check.arguments(SIG)]:
            with self.subTest(intro=intro):
                source = (proof_kernel._PRE + CIRCUIT + SPEC + check.goal(SIG) +
                          f'\n  {intro}\n  unfold circuit spec\n  bv_decide\n#print axioms verified\n')
                ok, log = check.check_lean(source)
                self.assertFalse(ok)
                self.assertEqual('✝' in log, intro == 'intros', log)
                result = recovery.recover(self.folder, SIG, RTL, CIRCUIT, SPEC, log)
                self.assertEqual(result, dict(inputs=ROW, rtl={'hot': 0}, spec={'hot': 1}), log)
                proof = (self.folder/'Refutation.lean').read_text()
                self.assertTrue(proof.startswith(proof_kernel._PRE + SPEC))
                self.assertTrue(check.check_lean(proof)[0])

    def test_malformed_or_ambiguous(self):
        for log in [None, '', HEADER, LOG.split('\n', 1)[1], LOG + '\n' + LOG,
                    LOG + '\np_ore = 31#7', LOG + '\np_other = 0#1',
                    LOG + "\n'verified' depends on axioms: [sorryAx]\np_ore = 31#7",
                    LOG.replace('31#7', '31#8'), LOG.replace('31#7', '128#7'),
                    LOG.replace('31#7', '-1#7'), LOG.replace('✝', '✝✝'),
                    LOG.replace('31#7', '0x1f#7'), LOG + '\n#eval 1']:
            with self.subTest(log=log):
                self.assertIsNone(recovery._assignment(SIG, log))

    def test_no_disagreement(self):
        log = LOG.replace('31#7', '29#7')
        self.assertIsNone(recovery.recover(self.folder, SIG, RTL, CIRCUIT, SPEC, log))
        self.assertFalse(self.folder.exists())

    def test_import_not_faithful(self):
        native = RTL.replace("1'b0", "1'b1")
        self.assertIsNone(recovery.recover(self.folder, SIG, native, CIRCUIT, SPEC, LOG))
        self.assertFalse(self.folder.exists())

    def test_rejected_certificate(self):
        with patch.object(check, 'check_lean', return_value=(False, 'untrusted')):
            self.assertIsNone(recovery.recover(self.folder, SIG, RTL, CIRCUIT, SPEC, LOG))
        self.assertFalse(self.folder.exists())

    def test_invalid_definition(self):
        for circuit in ['', SPEC, CIRCUIT + '\n#eval 1', CIRCUIT.replace('13', '11')]:
            with self.subTest(circuit=circuit):
                self.assertIsNone(recovery.recover(self.folder, SIG, RTL, circuit, SPEC, LOG))
        self.assertFalse(self.folder.exists())


if __name__ == '__main__':
    unittest.main()
