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
        self.baseline = {key: [trace[0]] for key, trace in self.paths.items()}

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
