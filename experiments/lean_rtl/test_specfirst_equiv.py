"""Synthetic, standalone specification agreement checks."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import specfirst_equiv as gate


STATIC = {'header': 'module M(input wire [2:0] x, output wire [2:0] y);'}
CLOCKED = {'header': 'module M(input clk, input rst, input x, output y);'}
STEP = dict(bits=1, reset=['rst', 1], visible=True, body=(
    'let n := if p_rst = 1#1 then 0#1 else (p_state ^^^ p_x)\nn ++ n'))


def visible(body):
    return gate.check.lean._definition('spec', [('x', 3)], [('y', 3)], body)


class PairTest(unittest.TestCase):
    def run_pair(self, item, models, expected):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            record = gate.check_pair(root, item, models)
            self.assertEqual(record['status'], expected, record)
            for status, cert in [('proved', 'Agreement.lean'), ('conflict', 'Conflict.lean')]:
                path = root / cert
                self.assertEqual(path.is_file(), status == expected)
                if path.is_file():
                    self.assertTrue(gate.check.check_lean(path.read_text())[0])
            return record.get('witness')

    def test_visible_equivalence(self):
        models = [visible('p_x'), visible('let t := p_x + 1#3\nt - 1#3')]
        self.run_pair(STATIC, models, 'proved')

    def test_packed_witness(self):
        models = [visible('p_x'), visible('if p_x = 6#3 then 4#3 else p_x')]
        witness = self.run_pair(STATIC, models, 'conflict')
        self.assertEqual(witness, {'inputs': {'x': 6}, 'A': 6, 'B': 4})

    def test_same_state(self):
        self.run_pair(CLOCKED, [STEP, STEP], 'proved')

    def test_different_memory_sizes(self):
        extra = dict(STEP, bits=2, visible=False, body=(
            "let q := BitVec.extractLsb' 0 1 p_state\n"
            "let n := if p_rst = 1#1 then 0#1 else (q ^^^ p_x)\n"
            "0#1 ++ n ++ n"))
        self.run_pair(CLOCKED, [STEP, extra], 'proved')

    def test_late_disagreement(self):
        machine = dict(STEP, bits=5, visible=False, body=(
            'let n := if p_rst = 1#1 then 0#5 else p_state + 1#5\n'
            'n ++ (if n = 27#5 then 1#1 else 0#1)'))
        other = dict(machine, body=machine['body'].replace('then 1#1', 'then 0#1'))
        witness = self.run_pair(CLOCKED, [machine, other], 'conflict')
        self.assertEqual(len(witness['rows']), 28)
        self.assertEqual(witness['rows'][0]['rst'], 1)
        self.assertEqual((witness['A'], witness['B']), (1, 0))

    def test_missing_invalid_or_reset_disagreement(self):
        self.run_pair(STATIC, [visible('p_x')], 'missing')
        self.run_pair(STATIC, [visible('p_x'), visible('p_x') + '#eval 0\n'], 'unknown')
        self.run_pair(CLOCKED, [STEP, dict(STEP, reset=['rst', 0])], 'reset_conflict')
        self.run_pair(CLOCKED, [dict(STEP, reset=None)] * 2, 'reset_conflict')

    def test_no_proof_from_samples(self):
        with patch.object(gate.check, 'check_lean', return_value=(False, 'timeout')), \
             patch.object(gate.check, 'domain', return_value=[{'x': 0}]), \
             patch.object(gate.check, 'values', return_value=[{'y': 0}]):
            self.run_pair(STATIC, [visible('p_x'), visible('0#3')], 'unknown')


if __name__ == '__main__':
    unittest.main()
