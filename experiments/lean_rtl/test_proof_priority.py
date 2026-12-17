"""Synthetic decisions. No services, real tasks or benchmark execution."""
from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace

import proof_priority as policy
from results.proof_priority import scores


class TestPolicy(TestCase):
    def setUp(self):
        self.old = dict(index=0, status='counterexample', digest='a')
        self.new = dict(index=2, status='proved', digest='b', method='direct',
                        replayed=True, after=0.3, before=1., decision='reject')
        self.row = dict(gate='proved', law='partial', baseline='a', history=[self.old,self.new])

    def test_python_cannot_veto(self):
        self.assertEqual(policy.alternatives(self.row), [self.new])
        self.assertEqual(policy.picks(0, 'trace', [2]), (2,2,2))
        self.new.update(after=None, method='induction')
        self.assertEqual(policy.alternatives(self.row), [self.new])

    def test_guards(self):
        for update in [dict(gate='unknown'), dict(law='conflict'), dict(baseline='missing')]:
            self.assertFalse(policy.alternatives(self.row | update))
        for change in [dict(replayed=False),dict(status='bounded'),dict(method='bounded')]:
            self.assertFalse(policy.alternatives(self.row | dict(history=[self.old,self.new|change])))
        self.old.update(status='proved')
        self.assertFalse(policy.alternatives(self.row))

    def test_missing_witness_is_not_a_successful_replay(self):
        self.old.update(status='invalid')
        kind = policy.witness_kind(self.old, {}, None)
        self.assertEqual(policy.picks(0, kind, [2]), (0,2,0))
        self.old.update(status='counterexample')
        with self.assertRaises(ValueError):
            policy.witness_kind(self.old, {}, None)
        self.old.update(witness=dict(rtl={'y':1},spec={'y':1},inputs={'en':1}))
        with self.assertRaises(ValueError):
            policy.witness_kind(self.old, {}, None)

    def test_reset_and_step_are_distinct(self):
        w = dict(rtl={'y':0},spec={'y':1},rows=[{'rst':0}])
        old = self.old | dict(witness=w)
        self.assertEqual(policy.witness_kind(old, {}, dict(reset=['rst',0])), 'trace')
        with self.assertRaises(ValueError):
            policy.witness_kind(old, {}, dict(reset=['rst',1]))
        old['witness'] = dict(rtl={'y':0},spec={'y':1},inputs={'previous':1})
        with patch.object(policy.select,'signature',return_value=SimpleNamespace(clock='clk')):
            self.assertEqual(policy.witness_kind(old, {}, None), 'step')

    def test_rank_is_only_among_proved_alternatives(self):
        other = self.new | dict(digest='c', index=1, after=0.2)
        self.row['history'].append(other)
        order = [h['index'] for h in policy.alternatives(self.row)]
        self.assertEqual(policy.picks(0, 'comb', order), (2,2,1))
        self.new['after'] = 0.2
        self.assertEqual(policy.alternatives(self.row)[0], other)


class TestJoin(TestCase):
    def test_no_score_driven_fallback(self):
        old = dict(task='t', baseline='pass', pool='pass', combined='pass',
                   gate='proved', law='partial', proved='1')
        choice = dict(task='t', native='0', eligible='1:direct', witness='comb',
                      original_status='counterexample', witness_pick='1', relaxed_pick='1',
                      first_pick='1')
        prev = dict(task='t', replaced='0', final='pass')
        slot = dict(task='t', native='0', outcomes='pass|mismatch|pass')
        self.assertEqual(scores.join(choice,old,prev,slot)['new'], 'mismatch')
        inherited = scores.join(choice,old,prev | dict(replaced='1'),slot)
        self.assertEqual((inherited['new'],inherited['witness']), ('pass','mismatch'))
        for changed in [dict(witness_pick='2'),dict(eligible='1:bounded'),
                        dict(witness='none'),dict(original_status='invalid')]:
            with self.assertRaises(ValueError):
                scores.join(choice | changed,old,prev,slot)
