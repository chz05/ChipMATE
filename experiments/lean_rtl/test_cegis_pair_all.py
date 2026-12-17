"""Frozen baseline edge cases independent of benchmark content."""
import unittest

import cegis_pair_all as cp


class Fallback(unittest.TestCase):
    def test_true_zero_and_failure(self):
        row = dict(rates=[0.] * 3, errors=[None, 'sv_error', 'py_error'])
        n = cp.pair.sim.NUM_TESTS
        clean = dict(match_rate=0., num_tests=n, mismatched=n, total_checks=n)
        self.assertEqual(cp._rate(clean, row, 0, 'v', 'p'), 0.)
        for j, error in enumerate(['sv_error', 'py_error'], 1):
            failed = dict(match_rate=0., num_tests=n, **{error: 'unavailable'})
            self.assertIsNone(cp._rate(failed, row, j, 'v', 'p'))
        with self.assertRaises(ValueError):
            cp._rate(dict(clean, mismatched=0), row, 0, 'v', 'p')
        with self.assertRaises(ValueError):
            cp._rate(clean, row, 1, 'v', 'p')

    def test_empty_extraction(self):
        row = dict(rates=[0.], errors=['meta_error'])
        out = dict(match_rate=0., meta_error='invalid extracted code')
        self.assertIsNone(cp._rate(out, row, 0, 'v', ''))
        with self.assertRaises(ValueError):
            cp._rate(dict(out, num_tests=cp.pair.sim.NUM_TESTS), row, 0, 'v', 'p')
        un = cp.Unavailable()
        self.assertIsNone(un.original)
        self.assertIsNone(un.observe(dict(inputs={})))
        self.assertIsNone(un.agreement('any'))

    def test_last_nonempty_fallback(self):
        codes = ['', '', 'v1', '', '', 'v2', 'v3', 'v4', '']
        ctrl = dict(pool=list(map(cp.base.digest, codes)), turns=3, native=5)
        history = [dict(picked=2, rates=[0., 0., 0.])] * 3
        choice = dict(history=history, best=-1., selected=[1, 2], design=ctrl['pool'][5])
        self.assertEqual(cp._selection(ctrl, choice, codes), [1, 2])
        with self.assertRaises(ValueError):
            cp._selection(dict(ctrl, native=2), choice, codes)
        with self.assertRaises(ValueError):
            cp._selection(ctrl, dict(choice, best=0.), codes)

    def test_no_selection(self):
        codes = [''] * 3
        ctrl = dict(pool=[None] * 3, turns=1, native=0)
        choice = dict(history=[dict(picked=2, rates=[0., 0., 0.])],
                      best=-1., selected=None, design=None)
        self.assertIsNone(cp._selection(ctrl, choice, codes))


if __name__ == '__main__':
    unittest.main()
