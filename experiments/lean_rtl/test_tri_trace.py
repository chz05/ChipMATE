"""Synthetic evidence gates for independent Python predictions."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import tri_trace as trace
from test_tri_vp import FLIP, GOOD, ITEM, OPPOSITE, RTL, vtext


class Reply:
    def ask(self, *args):
        return vtext(RTL)


class TestTrace(unittest.TestCase):
    def setUp(self):
        self.pool = trace.tri_vp.pool(ITEM, [vtext(FLIP)]*3, [GOOD, OPPOSITE, GOOD])

    def test_consensus_requires_the_same_pair_on_both_traces(self):
        (a,b),i = trace.divergence(self.pool,0)
        self.assertEqual((a,b,i), (0,2,0))
        self.assertIsNone(trace.divergence(self.pool_with_unknown(),0))
        other = deepcopy(self.pool.ps)
        other[2][0][-1]['a'] = None
        self.assertFalse(trace.matches(self.pool.signal, self.pool.ps[0], other, (a,b)))

    def pool_with_unknown(self):
        revised = deepcopy(self.pool)
        revised.ps[0][0][10]['a'] = None
        return revised

    def test_full_matches_still_do_not_prove_a_theorem(self):
        with TemporaryDirectory() as tmp:
            record = dict(index=0, control=self.pool.record(), typed=False)
            log = []
            choice = trace.revise(Path(tmp), 'I', 'synthetic', ITEM, record, self.pool,
                                  {'V':Reply()}, log)
            self.assertEqual(choice['action'], 'python_repair')
            self.assertEqual(choice['status'], 'no_spec')
            self.assertNotIn('proof', choice)
            self.assertEqual(log[-1]['pair'], [0,2])


if __name__=='__main__':
    unittest.main()
