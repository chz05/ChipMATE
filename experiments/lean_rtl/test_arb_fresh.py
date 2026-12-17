"""Synthetic checks for the two interventions. No model service or evaluator."""
import unittest

from arb_fresh import N, acceptable, route, select_at
from arb_trace import bits, resume
from results.arb_fresh.scores import check_history


class TestBranches(unittest.TestCase):
    def test_conflicts_and_prior_choices(self):
        for status in ['unsupported','unknown','invalid','bounded','counterexample']:
            self.assertEqual(route(status,'conflict','partial',True),'keep')
            self.assertEqual(route(status,'proved','conflict',True),'keep')
            self.assertEqual(route(status,'proved','partial',False),'keep')

    def test_missing_evidence_is_not_a_refutation(self):
        for status in ['invalid','bounded','unknown','unsupported']:
            self.assertEqual(route(status,'proved','unknown',True),'promote')
        for status in ['proved','unchecked']:
            self.assertEqual(route(status,'proved','unknown',True),'keep')
        self.assertEqual(route('counterexample','proved','partial',True),'generate')

    def test_no_selection_without_qualification(self):
        r = dict(control='original',promotion=[],attempts=[dict(accepted=False,digest='x')]*N)
        self.assertEqual(select_at(r),'original')
        self.assertEqual(select_at(dict(r,control='old',attempts=[])),'old')

    def test_promotion_at_zero_new_calls(self):
        r = dict(control='original',promotion=[dict(digest='one'),dict(digest='two')],attempts=[])
        self.assertEqual(select_at(r,True,0),'one')
        self.assertEqual(select_at(r,False,N),'original')

    def test_first_success_only_counts_in_its_prefix(self):
        r = dict(control='original',promotion=[],attempts=[
            dict(accepted=False),dict(accepted=False),dict(accepted=True,digest='z')])
        self.assertEqual(select_at(r,False,1),'original')
        self.assertEqual(select_at(r,True,2),'original')
        self.assertEqual(select_at(r,False,3),'z')
        self.assertEqual(select_at(r,True,5),'z')

    def test_every_discrepancy_requires_a_native_replay(self):
        t = dict(law='partial',witness='trace')
        h = dict(status='proved',method='induction',certificate='cert',replayed=True,
                 replays=[True,True],votes=[])
        self.assertTrue(acceptable(t,h))
        for fields in (dict(replays=[]),dict(replays=[True,False]),dict(status='bounded'),
                       dict(certificate=None),dict(replayed=False),dict(method='sampled')):
            self.assertFalse(acceptable(t,h|fields))

    def test_new_rtl_cannot_bypass_visible_state_checks(self):
        t = dict(law='partial',witness='step',covered=False)
        h = dict(status='proved',method='direct',certificate='cert',replayed=True,
                 replays=[True],votes=['spec','spec'],prefix=0,stress=dict(edges=0))
        self.assertFalse(acceptable(t,h))
        self.assertTrue(acceptable(t,h|dict(prefix=2)))
        self.assertFalse(acceptable(t,h|dict(prefix=2,stress=dict(edges=4,votes=['spec','rtl']))))


class TestDetailedFeedback(unittest.TestCase):
    def test_differing_output_bits(self):
        self.assertEqual(bits(dict(a=19,b=0),dict(a=25,b=0)),{'a':[1,3]})
        self.assertEqual(bits(dict(y=0),dict(y=1<<99)),{'y':[99]})

    def test_continuation_is_disjoint_from_rejected_proofs(self):
        row = dict(action='generate',attempts=[dict(status='counterexample')]*5)
        self.assertTrue(resume(row))
        self.assertFalse(resume(row|dict(action='promote')))
        self.assertFalse(resume(row|dict(attempts=[dict(status='proved',accepted=False)])))

    def test_continuation_must_repair_the_first_batch_too(self):
        t = dict(baseline='base',candidates=[],law='unknown',witness='comb')
        first = [dict(status='counterexample',digest='bad')]
        h = dict(digest='new',finish='stop',tokens=1,status='proved',certificate='proof',
                 method='direct',replayed=True,replays=[True],votes=[],accepted=True)
        check_history([h|dict(prior_replays=[True])],t,first)
        with self.assertRaises(ValueError):
            check_history([h|dict(prior_replays=[False])],t,first)
        with self.assertRaises(ValueError):
            check_history([h|dict(prior_replays=[])],t,first)
        with self.assertRaises(ValueError):
            check_history([h|dict(digest='bad',prior_replays=[True])],t,first)


if __name__=='__main__':
    unittest.main()
