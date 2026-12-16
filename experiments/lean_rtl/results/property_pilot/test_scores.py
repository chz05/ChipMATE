"""Exercise gate and fallback accounting with synthetic records."""
import unittest

import scores


def paths():
    init = dict(seed=0, stage='rtl', check='fail', tokens=6)
    repaired = dict(seed=3, stage='rtl', check='pass', tokens=6)
    return dict(original=[init, repaired], clean=[init], structured=[init, dict(seed=3, stage='keep', tokens=4)],
                claims=[dict(tokens=12)], rewrite=[dict(tokens=10)], clocked=False, expected=3,
                rewritten=True, feedback=dict(original={}, structured={}), audit=dict(matched=3, mismatched=0, unknown=0),
                verdicts=dict(original_first='mismatch', original_verified='pass', clean_first='pass',
                              structured_first='pass', structured_verified='no_submission'))


class TestPolicies(unittest.TestCase):
    def test_distinct_criteria_and_costs(self):
        plan = scores.policies(paths())
        self.assertEqual(plan['original_gate'][0], 'pass')
        self.assertEqual(plan['original_fallback'][0], 'pass')
        self.assertEqual(plan['structured_gate'][0], 'no_submission')
        self.assertEqual(plan['structured_fallback'][0], 'pass')
        self.assertEqual(len(plan['original'][1]), 1)
        self.assertEqual(len(plan['original_gate'][1]), 3)
        self.assertEqual(len(plan['structured'][1]), 2)
        self.assertEqual(len(plan['structured_fallback'][1]), 4)

    def test_no_design_never_becomes_a_submission(self):
        row = paths()
        row['original'] = [dict(seed=n, stage='invalid_dsl', tokens=10) for n in range(3)]
        row['verdicts'].update(original_first='no_submission', original_verified='no_submission')
        for name in ('original', 'original_gate', 'original_fallback'):
            self.assertEqual(scores.policies(row)[name][0], 'no_submission')
        row['verdicts']['original_verified'] = 'pass'
        with self.assertRaises(ValueError):
            scores.policies(row)

    def test_denominator_includes_rejections(self):
        rows = {str(i): dict(paths(), clocked=i < 12) for i in range(24)}
        data = dict(tasks=rows, manifest=dict(questions=list(rows)))
        results = scores.summarize(data)['metrics']
        self.assertEqual(results['structured_gate']['rate'], 0)
        self.assertEqual(results['structured_fallback']['rate'], 1)
        self.assertEqual(len(results['structured_gate']['lost']), 24)
        self.assertEqual(len(results['original_gate']['gained']), 24)
        del rows['0']
        with self.assertRaises(ValueError):
            scores.summarize(data)


if __name__ == '__main__':
    unittest.main()
