"""Synthetic tests only. No simulator, service, or real task outcomes."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import scores


def call(seed, **fields):
    return dict(seed=seed, tokens=10+seed, prompt_tokens=100+seed, finish='stop', **fields)


def reject(seed):
    return call(seed, stage='invalid_dsl')


def rtl(seed, status):
    return call(seed, stage='rtl', check=status, mismatches=int(status == 'fail'))


def row(name='vev2/toy', model='goedel'):
    return dict(model=model, task=name, rewrite=call(9), rewritten=True, assertions=3,
                claims=[call(7, valid=True)], design=[rtl(0, 'fail'), rtl(3, 'pass')],
                first=0, verified=3, selected=3, verdicts=dict(first='mismatch', selected='pass'))


def extend(r, extra=None, **changes):
    record = {field: r[field] for field in ('model', 'task', 'first', 'verified', 'selected', 'verdicts')}
    return dict(record, extra=[] if extra is None else extra, **changes)


def absent():
    return dict(row(), design=[reject(i) for i in (0, 1, 2)], first=None, selected=None, verified=None,
                verdicts={'first': 'no_submission', 'selected': 'no_submission'})


class TestBudget(unittest.TestCase):
    def test_predefined_tolerance_and_paired_test(self):
        import recommend
        def outcome(b, r, n, cost):
            return dict(passed=n, tasks=297, calls=cost, output_tokens=cost*100,
                        builds=b, repairs=r, max_calls=3+b+r)
        data = recommend.recommend({'toy': {'3+4': outcome(3, 4, 77, 900),
                                            '4+3': outcome(4, 3, 78, 1100),
                                            '8+9': outcome(8, 9, 80, 1300)}})
        self.assertEqual(data['cost_choice']['passed'], 78)
        self.assertEqual(data['peak_choice']['passed'], 80)
        self.assertEqual(recommend.paired(0, 0), 1)
        self.assertAlmostEqual(recommend.paired(6, 0), 0.03125)
        self.assertAlmostEqual(recommend.paired(1, 5), 0.21875)

    def test_split_caps_reach_build_and_repair_independently(self):
        import allocation
        requests = [call(7), call(9), reject(0), reject(1), reject(2), rtl(10, 'fail'),
                    reject(3), reject(4), reject(5), reject(6), rtl(15, 'pass')]
        self.assertEqual(allocation.stage_prefix(requests, 3, 9), requests[:5])
        self.assertEqual(allocation.stage_prefix(requests, 8, 0), requests[:6])
        self.assertEqual(allocation.stage_prefix(requests, 8, 4), requests[:10])
        self.assertEqual(allocation.stage_prefix(requests, 8, 9), requests)
        self.assertEqual(allocation.stage_prefix(requests[:5], 8, 9), requests[:5])

    def test_caps_include_both_roles_and_a_degrading_repair(self):
        better, worse = row('vev2/better'), row('cvdp/worse')
        worse.update(claims=[call(7, valid=False), call(8, valid=True)],
                     verdicts=dict(first='pass', selected='timeout'))
        traces = {r['task']: scores.trajectory(r) for r in (better, worse)}
        d = scores.curve(traces, 10)
        # The third call is still the rewrite for the second task.
        self.assertEqual((d['3']['calls'], d['3']['submitted'], d['3']['passed']), (6, 1, 0))
        self.assertEqual(d['3']['output_tokens'], 6*10 + 7+9+0 + 7+8+9)
        self.assertEqual(d['3']['input_tokens'], 6*100 + 7+9+0 + 7+8+9)
        self.assertEqual((d['4']['gained'], d['4']['lost'], d['4']['rate']), (2, 0, 1.0))
        self.assertEqual((d['5']['gained'], d['5']['lost'], d['5']['rate']), (0, 1, 0.5))
        self.assertEqual(d['10']['calls'], 9)
        self.assertEqual(d['10']['output_tokens'], d['5']['output_tokens'])

    def test_early_reallocation_creates_first_build(self):
        r = absent()
        extra = extend(r, [rtl(10, 'fail'), reject(3), rtl(4, 'pass')],
                       first=10, verified=4, selected=4, verdicts=dict(first='pass', selected='mismatch'))
        d = scores.curve({'k': scores.trajectory(r, extra)}, 20, {'k': scores.trajectory(r)})
        self.assertEqual(d['5']['submitted'], 0)
        self.assertEqual(d['6']['passed'], 1)
        self.assertEqual(d['7']['vs_original'], dict(cap=7, gained=1, lost=0, calls=2,
                                                    input_tokens=213, output_tokens=33))
        self.assertEqual(d['8']['lost'], 1)
        self.assertEqual(d['20']['vs_original']['cap'], 10)
        self.assertEqual(d['20']['vs_original']['calls'], 3)
        self.assertEqual(d['20']['passed'], 0)

    def test_full_budget_respects_seed_order_and_falls_back(self):
        r = dict(absent(), claims=[call(7, valid=False), call(8, valid=True)])
        attempts = ([reject(i) for i in range(10, 14)] + [rtl(14, 'fail')] +
                    [rtl(i, 'fail') for i in (3, 4, 5, 6, 15, 16, 17, 18)] + [reject(19)])
        e = extend(r, attempts, first=14, selected=14, verdicts=dict(first='pass', selected='pass'))
        d = scores.curve({'k': scores.trajectory(r, e)}, 20, {'k': scores.trajectory(r)})
        self.assertEqual(d['10']['submitted'], 0)
        self.assertEqual(d['11']['passed'], 1)
        self.assertEqual(d['20']['passed'], 1)
        self.assertEqual(d['20']['calls'], 20)
        self.assertEqual(d['20']['output_tokens'], 200+sum(range(20)))
        self.assertEqual(d['20']['vs_original']['calls'], 14)
        for calls in [attempts[:-1], attempts + [reject(20)], attempts[:1] + [reject(16)] + attempts[2:]]:
            with self.assertRaises(ValueError):
                scores.trajectory(r, dict(e, extra=calls))

    def test_exhausted_extension_and_no_submission(self):
        r = absent()
        truncated = dict(reject(11), stage='generation_limit', finish='length', tokens=8192)
        extra = [reject(10), truncated, reject(12), reject(13), reject(14)]
        traces = {'k': scores.trajectory(r, extend(r, extra))}
        end, passed = scores.snapshot(traces, 20)
        self.assertEqual((end['calls'], end['submitted'], passed), (10, 0, set()))
        with self.assertRaises(ValueError):
            scores.validate_extension(r, extend(r, extra[:2]))
        with self.assertRaises(ValueError):
            scores.validate_extension(r, extend(r, extra, verdicts=dict(first='timeout', selected='timeout')))

    def test_extended_repairs_and_stopping(self):
        r = dict(row(), design=[rtl(0, 'fail'), reject(3), reject(4), reject(5), reject(6)],
                 verified=None, selected=0, verdicts=dict(first='pass', selected='pass'))
        for stop in (call(15, stage='keep'), rtl(15, 'unknown')):
            scores.trajectory(r, extend(r, [stop]))
            with self.assertRaises(ValueError):
                scores.trajectory(r, extend(r, [stop, reject(16)]))
        e = extend(r, [reject(15), rtl(16, 'pass')], verified=16, selected=16,
                   verdicts=dict(first='pass', selected='compile_fail'))
        d = scores.curve({'k': scores.trajectory(r, e)}, 20, {'k': scores.trajectory(r)})
        self.assertEqual((d['8']['passed'], d['9']['passed'], d['9']['vs_original']['lost']), (1, 0, 1))
        for update in [dict(selected=0), dict(verified=None), dict(first=False),
                       dict(verdicts=dict(first='timeout', selected='pass')), dict(extra=[])]:
            with self.assertRaises(ValueError):
                scores.trajectory(r, dict(e, **update))

    def test_reject_ineligible_changes_and_extra_data(self):
        r = row()
        scores.trajectory(r, extend(r))
        for update in [dict(extra=[reject(15)]), dict(verdicts=dict(first='pass', selected='pass')),
                       dict(verdicts=dict(first='mismatch', selected='timeout')), dict(unexpected='private')]:
            with self.assertRaises(ValueError):
                scores.trajectory(r, extend(r, **update))
        for call_data in [call(10, stage='keep'), rtl(10, 'no_claims'),
                          dict(reject(10), finish='length'), dict(rtl(10, 'pass'), mismatches=1),
                          dict(rtl(10, 'pass'), raw='private'), dict(rtl(10, 'pass'), tokens=8193),
                          dict(rtl(10, 'pass'), tokens=True), dict(rtl(10, 'pass'), prompt_tokens=24577)]:
            with self.assertRaises(ValueError):
                scores.trajectory(absent(), extend(absent(), [call_data], first=10, selected=10,
                                                   verified=10, verdicts=dict(first='pass', selected='pass')))
        r = dict(absent(), claims=[call(7, valid=False), call(8, valid=False)], assertions=0)
        scores.trajectory(r, extend(r, [rtl(10, 'no_claims')], first=10, selected=10,
                                    verdicts=dict(first='timeout', selected='timeout')))

    def test_complete_roster_and_validation(self):
        ids = {f'{suite}/synthetic_{n}' for suite, size in scores.base.SIZES.items() for n in range(size)}
        rows = [row(k, model) for model in scores.MODELS for k in ids]
        extra = [extend(r) for r in rows if r['model'] in scores.EXTENDED]
        with patch.object(scores.base, 'baseline', return_value=(ids, {})):
            result = scores.compute(rows, extra)
            self.assertEqual(result['original']['oprover']['10']['tasks'], 297)
            self.assertNotIn('oprover', result['extended'])
            self.assertEqual(len(scores.table(result['original']).splitlines()), 10)
            self.assertEqual(len(scores.table(result['extended']).splitlines()), 20)
            self.assertIn('| 3 | 0.00% | 0.00% | 0.00% |', scores.table(result['extended']))
            self.assertIn('| 20 | 100.00% | 100.00% | 100.00% |', scores.table(result['extended']))
            for subset, extensions in [(rows[:-1], extra), (rows, extra[:-1]), (rows, extra+[extra[0]]),
                                       (rows, extra+[extend(rows[-1])])]:
                with self.assertRaises(ValueError):
                    scores.compute(subset, extensions)

    def test_write_check_and_detect_drift_in_memory(self):
        rows = [row(model=m) for m in scores.MODELS]
        extensions = [extend(r) for r in rows if r['model'] in scores.EXTENDED]
        files = {scores.base.HERE/'tasks.json': rows, scores.base.HERE/'manifest.json': dict(tasks_sha256='a'),
                 scores.base.HERE/'summary.json': {}, scores.HERE/'tasks.json': extensions,
                 scores.HERE/'manifest.json': dict(tasks_sha256='b', baseline_tasks_sha256='a')}
        page = {scores.HERE/'README.md': '\n'.join(m+'\n'+m for m in scores.MARKERS.values())}

        def read(path):
            return files[path] if path in files else json.loads(page[path])

        with patch.object(scores.base, 'baseline', return_value=({'vev2/toy'}, {})), \
                patch.object(scores.base, 'compute', return_value={}), \
                patch.object(scores, 'read', side_effect=read), \
                patch.object(scores, 'digest', side_effect=lambda p: 'b' if p.parent == scores.HERE else 'a'), \
                patch.object(Path, 'read_text', lambda p, **kwargs: page[p]), \
                patch.object(Path, 'write_text', lambda p, s, **kwargs: page.update({p:s})):
            self.assertEqual(scores.report(write=True), scores.report(check=True))
            old = page.copy()
            for path in (scores.HERE/'README.md', scores.HERE/'summary.json'):
                page[path] = 'Stale' if path.suffix == '.md' else '{}'
                with self.assertRaises(ValueError):
                    scores.report(check=True)
                page.update(old)
            files[scores.HERE/'manifest.json']['baseline_tasks_sha256'] = 'drift'
            with self.assertRaises(ValueError):
                scores.report(check=True)


if __name__ == '__main__':
    unittest.main()
