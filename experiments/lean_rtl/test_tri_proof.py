"""Synthetic RTL, real import and Lean kernel. Only the model call is stubbed."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import tri_proof as proof


HEADER = 'module TopModule(input [1:0] a, input [1:0] b, output [1:0] y);'
XOR = HEADER + ' assign y = a ^ b; endmodule'
AND = HEADER + ' assign y = a & b; endmodule'


class TestTriProof(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.sig = proof.check.interface(dict(header=HEADER))
        folder = cls.root / 'import'
        imported = proof.rtl.translate(folder, cls.sig, XOR)
        cls.code, cls.circuit = proof.candidate(folder, imported)

    def attempt(self, expr, tactic='decide +kernel'):
        folder = self.root / self._testMethodName
        spec = proof.check.lean._definition('spec', self.sig.inputs, self.sig.outputs, expr)
        ask = Mock(return_value=f'```lean\n{tactic}\n```')
        result = proof.theorem(folder, self.sig, self.code, self.circuit, spec, ask, 141)
        ask.assert_called_once_with(folder/'tactic.json',
                                    proof.dual.proof_request(self.sig, self.circuit, spec),
                                    141, 1024)
        return folder, spec, result

    def test_proof_and_reimport(self):
        folder, spec, result = self.attempt('p_b ^^^ p_a')
        self.assertEqual(self.code, XOR)
        self.assertEqual((result['status'], result['method']), ('proved', 'agent'))
        self.assertIn(proof.check.goal(self.sig), (folder/'Proof.lean').read_text())
        proof.verify_bundle(folder, self.sig, XOR, spec, result, reimport=True)

        # Even a well-formed proof for another implementation must be rejected.
        (folder/'Design.sv').write_text(AND)
        with self.assertRaisesRegex(ValueError, 'Import replay differs'):
            proof.verify_bundle(folder, self.sig, AND, spec, result, reimport=True)

    def test_counterexample_on_original_rtl(self):
        folder, _, result = self.attempt('p_a &&& p_b')
        self.assertEqual(result['status'], 'counterexample')
        witness = result['witness']
        x = witness['inputs']
        self.assertEqual(witness['spec'], {'y': x['a'] & x['b']})
        self.assertEqual(witness['rtl'], {'y': x['a'] ^ x['b']})
        self.assertNotEqual(witness['spec'], witness['rtl'])
        self.assertEqual(proof.check.simulate(self.sig, XOR, [x]), ([witness['rtl']], None))
        self.assertFalse((folder/'Proof.lean').exists())

    def test_unsafe_tactic_and_rehashed_weakened_goal(self):
        folder, spec, result = self.attempt('p_a ^^^ p_b', 'sorry')
        self.assertEqual(result['status'], 'proved')
        self.assertIn(result['method'], ('solver', 'kernel'))
        path = folder/'Proof.lean'
        source = path.read_text()
        self.assertNotIn('sorry', source)
        prefix = source.split(proof.check.goal(self.sig))[0]
        path.write_text(prefix + 'theorem verified : True := by\n  trivial\n#print axioms verified\n')
        with self.assertRaisesRegex(ValueError, 'Certificate identity changed'):
            proof.verify_bundle(folder, self.sig, XOR, spec, result)
        with self.assertRaisesRegex(ValueError, 'Edited theorem or functions'):
            proof.verify_bundle(folder, self.sig, XOR, spec, dict(result, proof=proof.pair.sha(path)))


if __name__ == '__main__':
    unittest.main()
