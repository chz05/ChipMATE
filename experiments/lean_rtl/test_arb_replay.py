"""Grade-independent tests for arbitration, plus integrity checks on public results."""
import unittest
from unittest.mock import patch

from arb_policy import choose, supported
from arb_decide import admit
from results.arb_replay import scores


def candidate(digest='fix', **kwargs):
    return dict(dict(source='cegis', digest=digest, status='proved', method='induction',
                     certificate='proof', replayed=True, after=0.3, prefix=None,
                     partner='rtl', votes=['rtl','rtl','other']), **kwargs)


def task(**kwargs):
    return dict(dict(baseline='old', inherited='old', witness='trace', law='partial',
                     before=1., covered=False, candidates=[candidate()]), **kwargs)


class Rules(unittest.TestCase):
    def test_no_approval_from_python_alone(self):
        for bad in [dict(status='bounded'),dict(status='unknown'),dict(certificate=None),
                    dict(method='sampled'),dict(replayed=False)]:
            c = candidate(**bad,partner='spec',votes=['spec']*3,after=1.)
            self.assertFalse(supported(task(),c,'uniform'))
            self.assertFalse(admit(task(),c,None,'guarded_step'))
        for bad in [dict(law='conflict'),dict(witness='none')]:
            self.assertEqual(choose(task(**bad),'uniform'),'old')

    def test_pool_before_repairs_and_order(self):
        t = task(candidates=[candidate(after=1.),candidate('p0',source='pool'),
                             candidate('p1',source='pool')])
        self.assertEqual(choose(t,'uniform'),'p0')
        self.assertEqual(choose(t,'nondecreasing'),'fix')
        self.assertEqual(choose(t,'paired'),'old')

    def test_grandfathering_is_an_explicit_control(self):
        t = task(inherited='prior',law='conflict')
        for name in ('published','extend','extend_reachable'):
            self.assertEqual(choose(t,name),'prior')
        self.assertEqual(choose(t,'uniform'),'old')
        self.assertEqual(choose(t,'pool'),'old')

    def test_two_distinct_programs_required(self):
        self.assertFalse(supported(task(),candidate(votes=['spec','abstain']),'majority'))
        self.assertTrue(supported(task(),candidate(votes=['spec','spec','rtl']),'majority'))
        self.assertFalse(supported(task(),candidate(votes=['rtl','rtl']),'unanimous_veto'))

    def test_a_reachable_disagreement_is_not_an_approval(self):
        t = task(witness='step')
        c = candidate(prefix=0)
        s = dict(edges=5,votes=['rtl','rtl'])
        self.assertTrue(admit(t,c,s,'wider_search'))
        self.assertFalse(admit(t,c,s,'guarded_step'))
        self.assertTrue(admit(t,c,dict(s,votes=['spec','spec']),'guarded_step'))
        self.assertFalse(admit(t,c,dict(s,votes=['spec','spec']),'reset_or_comb'))
        self.assertFalse(admit(dict(t,law='proved'),c,dict(edges=0),'guarded_step'))
        self.assertTrue(admit(dict(t,law='proved'),c,s,'guarded_step'))

    def test_every_recovered_prefix_must_be_supported(self):
        t = task(witness='step')
        c = candidate(prefix=4,votes=['spec','spec'])
        self.assertFalse(admit(t,c,dict(edges=3,votes=['spec','rtl']),'guarded_step'))
        self.assertTrue(admit(t,c,dict(edges=3,votes=['spec','spec']),'guarded_step'))

    def test_public_archive(self):
        stats = scores.analyze()
        self.assertEqual(stats['passed']['all']['published'],202)
        self.assertEqual(stats['passed']['all']['uniform'],203)
        self.assertEqual(stats['passed']['all']['guarded_step'],204)
        self.assertEqual(stats['changes']['guarded_step']['vs_previous']['lost'],[])
        self.assertEqual(stats['changes']['guarded_step']['paired_p_vs_previous'],0.5)
        self.assertEqual(stats['verification']['refuted'],25)

    def test_grade_does_not_enter_decisions(self):
        with patch.object(scores,'controls',side_effect=AssertionError):
            tasks,choices = scores.validated()
            extra = scores.arb_decide.build()['selections']
        self.assertEqual(len(tasks),25)
        self.assertEqual(len(choices),297)
        self.assertEqual(choices.keys(),extra.keys())


if __name__=='__main__':
    unittest.main()
