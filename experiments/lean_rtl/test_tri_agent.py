"""Synthetic decision policies without model inference or benchmark access."""
import json
import unittest

import tri_agent as agent
from tri_vp import Pool, sim


def candidates(outputs, references):
    signals = sim.Signals('TopModule', [('x', 1)], [('y', 1)], [{'x': 0}]*1000, 0, '')

    def trace(value):
        return (None, 'failed') if value is None else ([{'y': value}]*1000, None)

    pool = Pool([], [], signals, list(map(trace, outputs)), list(map(trace, references)), [], 0)
    pool.scores = [pool._score(v) for v in pool.vs]
    pool.pick = max(range(3), key=pool.scores.__getitem__)
    return pool


def proofs(*statuses):
    return [dict(status=status) for status in statuses]


class TestSelection(unittest.TestCase):
    def test_tie_break_requires_proof_and_two_complete_traces(self):
        pool = candidates([0, 0, 1], [0, None, 0])
        self.assertEqual(pool.scores, [2000, 2000, 0])
        self.assertEqual(agent.select(pool, proofs('unknown', 'unknown', 'proved')), 0)
        self.assertEqual(agent.select(pool, proofs('unknown', 'proved', 'unknown')), 1)
        self.assertEqual(agent.select(pool, proofs('proved', 'proved', 'proved')), 0)
        lone = candidates([0, 0, 1], [None, 0, None])
        self.assertEqual(agent.select(lone, proofs('unknown', 'proved', 'unknown')), 0)

    def test_keep_control_even_when_no_proof_is_available(self):
        pool = candidates([1, 0, 0], [0, 1, 0])
        self.assertEqual(pool.pick, 1)
        self.assertEqual(agent.select(pool, proofs('unknown', 'untranslated', 'no_spec')), 1)


class TestAttribution(unittest.TestCase):
    sig = agent.check.Interface([('x', 1)], [('hi', 1), ('lo', 2)], None)
    witness = dict(inputs={'x': 1}, rtl={'hi': 0, 'lo': 3}, spec={'hi': 1, 'lo': 0})
    blame_rtl = json.dumps(dict(fault='RTL', expected=4, reason='Carry into hi sets bit 2.'))
    blame_spec = json.dumps(dict(fault='SPEC', expected=3, reason='The low two bits are set.'))

    def test_direction_and_nonadjacent_votes(self):
        for answer, side, fault in [(self.blame_rtl, 'spec', 'RTL'), (self.blame_spec, 'rtl', 'SPEC')]:
            replies = dict(V=answer, L=answer)
            self.assertEqual(agent.attribute(self.sig, self.witness, [side, 'unknown', side], replies),
                             fault)

    def test_disagreement_missing_judge_and_bad_value_abstain(self):
        good = dict(V=self.blame_rtl, L=self.blame_rtl)
        wrong = json.dumps(dict(fault='RTL', expected=3, reason='Wrong value.'))
        for votes, replies in [
                (['spec', 'other', 'unknown'], good),
                (['rtl', 'spec', 'rtl'], good),
                (['spec']*3, dict(V=self.blame_rtl, L=self.blame_spec)),
                (['spec']*3, dict(V=self.blame_rtl)),
                (['spec']*3, dict(V=self.blame_rtl, L=wrong)),
                (['spec']*3, dict(V=self.blame_rtl, L='unknown'))]:
            with self.subTest(votes=votes, replies=replies):
                self.assertEqual(agent.attribute(self.sig, self.witness, votes, replies), 'AMBIGUOUS')


class TestAcceptance(unittest.TestCase):
    def test_repair_needs_proof_support_and_no_regression(self):
        self.assertTrue(agent.accepted('proved', 2000, 2, 2000))
        self.assertTrue(agent.accepted('proved', 3000, 3, -1))
        self.assertFalse(agent.accepted('proved', 2000, 2, 2001))
        self.assertFalse(agent.accepted('proved', 1999, 1, 1000))
        for status in ('unknown', 'untranslated', 'counterexample', 'no_spec'):
            with self.subTest(status=status):
                self.assertFalse(agent.accepted(status, 3000, 3, 1000))


if __name__ == '__main__':
    unittest.main()
