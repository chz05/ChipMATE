"""Synthetic counterexamples and certificates only."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

import cegis_state as cs
from test_examples_replay import HEADER, DESIGN, SPEC, STEP
import test_upgrade_machine as guarded


ITEM = dict(header=HEADER)
RESET = ['clr_n', 0]
MODEL = dict(STEP, reset=RESET)
FAULT = DESIGN.replace('stash ^ code', 'stash + code')


class CegisState(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)

    def run_one(self, location, code=DESIGN, model=MODEL, item=ITEM):
        return cs.check_state(self.work / location, 'synthetic', item, code, model)

    def test_frozen_spec_and_trace(self):
        original = deepcopy(MODEL)
        wrong = self.run_one('fault', FAULT)
        self.assertEqual(wrong['status'], 'counterexample', wrong)
        witness = wrong['witness']
        self.assertGreater(len(witness['rows']), 1)
        self.assertTrue((self.work/'fault'/'TraceRefutation.lean').exists())
        self.assertFalse(cs.holds(ITEM, FAULT, witness))
        self.assertTrue(cs.holds(ITEM, DESIGN, witness, RESET))
        self.assertFalse(cs.holds(ITEM, DESIGN, witness, ['clr_n', 1]))
        self.assertFalse(cs.holds(ITEM, DESIGN, dict(witness, rows=[{'bad': 0}])))
        self.assertTrue(cs.holds(ITEM, DESIGN, witness))
        fixed = self.run_one('fixed')
        self.assertEqual(fixed['status'], 'proved', fixed)
        self.assertEqual(MODEL, original)
        self.assertEqual((self.work/'fault'/'Spec.lean').read_bytes(),
                         (self.work/'fixed'/'Spec.lean').read_bytes())
        for cert in ['Proof.lean', 'spec/Initialized.lean', 'circuit/Initialized.lean']:
            self.assertTrue((self.work/'fixed'/cert).exists())

    def test_no_promotion_of_bounded(self):
        row = self.run_one('padded', model=dict(SPEC, reset=RESET))
        self.assertEqual(row['status'], 'bounded', row)

    def test_synchronous_guarded(self):
        broken = guarded.RTL.replace("3'd6", "3'd3")
        wrong = self.run_one('wrong', broken, guarded.MODEL, guarded.ITEM)
        self.assertEqual(wrong['status'], 'counterexample', wrong)
        good = self.run_one('good', guarded.RTL, guarded.MODEL, guarded.ITEM)
        self.assertEqual(good['status'], 'proved', good)
        self.assertEqual(good['route'], 'guarded')
        self.assertTrue(cs.holds(guarded.ITEM, guarded.RTL, wrong['witness']))
        self.assertFalse(cs.holds(guarded.ITEM, broken, wrong['witness'], ['clear', 1]))

    def test_bad_reset(self):
        self.assertEqual(self.run_one('missing', model=dict(MODEL, reset=None))['status'],
                         'unsupported')
        bad_model = dict(MODEL, body=MODEL['body'].replace('then 3#2', 'then p_state'))
        self.assertEqual(self.run_one('badSpec', model=bad_model)['reason'], 'spec_initialization')
        code = DESIGN.replace(' or negedge clr_n', '').replace("<= 2'd3", '<= stash')
        self.assertNotEqual(self.run_one('badRTL', code)['status'], 'proved')


if __name__ == '__main__':
    unittest.main()
