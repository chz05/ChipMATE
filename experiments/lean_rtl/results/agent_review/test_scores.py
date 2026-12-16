"""Check final selection, denominator and paired review outcomes offline."""
import copy
import unittest

import scores


def step(n, action, stage, *, selected=0, verdict='', decision=''):
    return dict(round=n, action=action, stage=stage, selected=selected,
                tokens=100, prompt_tokens=300, verdict=verdict, decision=decision)


class Scoring(unittest.TestCase):
    def setUp(self):
        self.paths = {
            ('vev2', 'corrected'): [
                step(1, 'initial', 'rtl', verdict='mismatch'),
                step(2, 'review', 'rtl', decision='FIX', selected=1, verdict='pass')],
            ('chipbench', 'regressed'): [
                step(1, 'initial', 'rtl', verdict='pass'),
                step(2, 'review', 'rtl', decision='FIX', selected=1, verdict='mismatch')],
            ('cvdp', 'rollback'): [
                step(1, 'initial', 'invalid_dsl'),
                step(2, 'repair', 'rtl', selected=1, verdict='pass'),
                step(3, 'review', 'lean_compile_fail', decision='FIX')],
            ('rtllm', 'unfinished'): [step(i, 'repair' if i > 1 else 'initial', 'invalid_dsl')
                                      for i in range(1, 11)]}
        self.baseline = {key: [trace[0].copy()] for key, trace in self.paths.items()}

    def test_changes_and_all_task_denominator(self):
        summary = scores.summarize(self.paths, self.baseline)
        row = summary['total']
        self.assertEqual(row['calls'], 17)
        self.assertEqual(row['rtl'], 3)
        self.assertEqual(row['previous_rate'], .25)
        self.assertEqual(row['before_rate'], .5)
        self.assertEqual(row['functional_rate'], .5)
        self.assertEqual(row['gained_in_review'], ['vev2/corrected'])
        self.assertEqual(row['lost_in_review'], ['chipbench/regressed'])
        self.assertEqual(row['accepted_fixes'], 2)
        self.assertEqual(row['failed_fixes'], 1)
        self.assertEqual(summary['rtllm']['functional_rate'], 0)

    def test_retained_candidate(self):
        for decision in ('KEEP', 'UNKNOWN', 'INVALID'):
            with self.subTest(decision=decision):
                self.paths['cvdp', 'rollback'][-1] = step(3, 'review', 'retained', decision=decision)
                row = scores.summarize(self.paths, self.baseline)['cvdp']
                self.assertEqual(row['passed'], 1)
                self.assertEqual(row['before_review'], 1)
                self.assertEqual(row['reviews'], 1)
                self.assertEqual(row['accepted_fixes'] + row['failed_fixes'], 0)

    def test_first_build_on_last_turn(self):
        path = self.paths['rtllm', 'unfinished']
        path[-1] = step(10, 'repair', 'rtl', selected=1, verdict='pass')
        row = scores.summarize(self.paths, self.baseline)['rtllm']
        self.assertEqual((row['calls'], row['reviews']), (10, 0))
        self.assertEqual((row['before_review'], row['passed']), (1, 1))
        path.append(step(11, 'review', 'retained', decision='KEEP'))
        with self.assertRaises(ValueError):
            scores.validate(self.paths, self.baseline)

    def test_restart_after_failed_repair_and_lint_rollback(self):
        path = self.paths['cvdp', 'rollback']
        path[1:] = [
            step(2, 'repair', 'invalid_dsl'),
            step(3, 'restart', 'rtl', selected=1, verdict='pass'),
            step(4, 'review', 'lint_fail', decision='FIX')]
        row = scores.summarize(self.paths, self.baseline)['cvdp']
        self.assertEqual(row['actions']['restart'], 1)
        self.assertEqual((row['passed'], row['failed_fixes']), (1, 1))
        path[1]['action'] = 'restart'
        with self.assertRaises(ValueError):
            scores.validate(self.paths, self.baseline)

    def test_seed_zero_must_match_baseline(self):
        for field, value in [('tokens', 101), ('stage', 'lint_fail'), ('verdict', 'pass')]:
            paths = copy.deepcopy(self.paths)
            paths['vev2', 'corrected'][0][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'Seed 0 mismatch'):
                scores.validate(paths, self.baseline)

    def test_two_timeouts_do_not_count_as_a_change_in_pass_status(self):
        path = self.paths['cvdp', 'rollback']
        path[1:] = [
            step(2, 'repair', 'rtl', verdict='timeout'),
            step(3, 'review', 'rtl', selected=1, verdict='timeout', decision='FIX')]
        row = scores.summarize(self.paths, self.baseline)['cvdp']
        self.assertEqual(row['final_outcomes'], {'timeout': 1})
        self.assertEqual((row['before_review'], row['passed']), (0, 0))
        self.assertEqual(row['gained_in_review'], [])
        self.assertEqual(row['lost_in_review'], [])

    def test_bad_trace(self):
        for key, n, edits in [
                (('vev2', 'corrected'), 0, dict(selected=1)),
                (('vev2', 'corrected'), 1, dict(decision='UNKNOWN')),
                (('vev2', 'corrected'), 1, dict(action='repair')),
                (('cvdp', 'rollback'), 1, dict(selected=0)),
                (('rtllm', 'unfinished'), 9, dict(tokens=8193)),
                (('rtllm', 'unfinished'), 2, dict(verdict='pass'))]:
            paths = copy.deepcopy(self.paths)
            paths[key][n].update(edits)
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                scores.validate(paths, self.baseline)
        for n in (9, 11):
            paths = copy.deepcopy(self.paths)
            paths['rtllm', 'unfinished'] = [step(i, 'initial' if i == 1 else 'repair', 'invalid_dsl')
                                           for i in range(1, n+1)]
            with self.assertRaises(ValueError):
                scores.validate(paths, self.baseline)


if __name__ == '__main__':
    unittest.main()
