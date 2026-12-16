"""Synthetic scoring fixtures. No inference, simulator or real benchmark data."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import property_budget_score as runner
from batch import write_json
from property_budget_score import EXTENDED, read, scores, sha


def call(seed, **fields):
    return dict(seed=seed, tokens=17, prompt_tokens=90, finish='stop', **fields)


def rtl(seed, check):
    return call(seed, stage='rtl', check=check, mismatches=int(check == 'fail'))


def failed(seed):
    return call(seed, stage='invalid_dsl')


class BudgetScoring(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.base, self.out = directory/'base', directory/'out'
        self.archive = directory/'published'
        self.archive.mkdir()
        self.enterContext(patch.object(runner, 'PUBLIC', self.archive))
        self.enterContext(patch.object(runner, 'CONTROL', self.base))
        self.enterContext(patch.object(runner.batch, 'generate', side_effect=AssertionError))
        self.enterContext(patch.object(runner.batch, 'verify_service', side_effect=AssertionError))
        self.seen = []

        def simulate(task, design, dest):
            self.seen.append((task['id'], dest.name))
            return 'pass' if design == 'good' else 'mismatch'

        absent = ([failed(i) for i in range(3)], None, None, 'no_submission')
        spent = ([rtl(0, 'fail'), *[failed(i) for i in range(3, 7)]], 0, None, 'pass')
        solved = ([rtl(0, 'pass')], 0, 0, 'pass')
        # An extension that finds its first build after seed 2 goes back to repair seed 3.
        scenarios = {
            'vev2/shared': (solved, [], 0, 0),
            'cvdp/new': (absent, [rtl(10, 'fail'), rtl(3, 'pass')], 10, 3),
            'rtllm/lost': (spent, [rtl(15, 'pass')], 0, 15),
            'chipbench/fallback': (absent, [rtl(10, 'fail'), call(3, stage='keep')], 10, None),
            'vev2/absent': (absent, [failed(i) for i in range(10, 15)], None, None),
            'vev2/retained': (spent, [call(15, stage='keep')], 0, None),
        }
        inputs, jobs = {}, {}
        for name in scenarios:
            suite, task = name.split('/')
            inputs[name] = dict(question='Public', header='Header')
            jobs.setdefault(suite, []).append((suite, dict(id=task, **inputs[name]), None, None, simulate))
        self.collect = self.enterContext(patch.object(runner.batch, 'collect', return_value=jobs))
        self.enterContext(patch.object(scores.base, 'baseline', return_value=(set(inputs), {})))
        records, controls = [], {}
        protocol = dict(models=scores.MODELS, params=dict(max_tokens=8192), temperature=1.0)
        for model in scores.MODELS:
            old, rows = {}, {}
            for key, (prior, steps, first, verified) in scenarios.items():
                design, original_first, original_verified, outcome = prior
                records.append(dict(model=model, task=key, design=design, claims=[call(7, valid=True)],
                                    rewrite=call(9), rewritten=True, assertions=3, first=original_first,
                                    verified=original_verified, selected=original_first,
                                    verdicts=dict(first=outcome, selected=outcome)))
                if model not in EXTENDED:
                    continue
                old[key] = dict(claims=dict(cases=[dict(expected=[None, 1, 2, 3])]))
                path = self.out/model/key
                path.mkdir(parents=True)
                calls = [self.record(path/'extra', model, c) for c in steps]
                rows[key] = dict(extra=calls, first=first, verified=verified,
                                 selected=first if verified is None else verified)
                write_json(path/'choice.json', rows[key])
            if model not in EXTENDED:
                continue
            (self.base/model).mkdir(parents=True)
            write_json(self.base/model/'frozen.json', dict(tasks=old))
            controls[model] = sha(self.base/model/'frozen.json')
            run = dict(model=model, checkpoint=protocol['models'][model], base_sha256=controls[model],
                       params=protocol['params'], temperature=1.0, script_sha256=sha(runner.ROOT/'property_budget.py'),
                       build=list(scores.BUILDS), repair=list(scores.REPAIRS), limit=20)
            write_json(self.out/model/'manifest.json', run)
            write_json(self.out/model/'frozen.json',
                       dict(manifest_sha256=sha(self.out/model/'manifest.json'), tasks=rows))
        write_json(self.base/'tasks.json', records)
        public = dict(protocol=protocol, tasks_sha256=sha(self.base/'tasks.json'))
        write_json(self.base/'manifest.json', public)
        write_json(self.base/'scoring.json', {})
        self.control = self.enterContext(patch.object(runner, 'baseline',
                                         return_value=(inputs, controls, {}, records, public)))

    @staticmethod
    def record(root, model, call_data):
        c = dict(call_data)
        path = root/str(c['seed'])
        path.mkdir(parents=True)
        (path/'prompt.txt').write_text('secret prompt')
        content = 'KEEP' if c['stage'] == 'keep' else 'secret completion'
        ans = dict(seed=c['seed'], model=scores.MODELS[model], temperature=1.0, content=content,
                   finish='stop', usage=dict(completion_tokens=c['tokens'], prompt_tokens=c['prompt_tokens']))
        write_json(path/'response.json', ans)
        c.update(prompt=sha(path/'prompt.txt'), answer=sha(path/'response.json'), error='secret diagnostic')
        if c['stage'] == 'rtl':
            (path/'Design.sv').write_text('good' if c['seed'] == 3 else 'bad')
            c['design'] = sha(path/'Design.sv')
            actual = [[1], [2], [3-c['mismatches']]]
            write_json(path/'check.json', dict(actual=actual, status=c['check']))
        return c

    def run_score(self, check=False):
        runner.score(self.out, self.base, 1, check)

    def test_reuse_first_selected_and_fallback(self):
        self.run_score()
        self.assertEqual(len(self.seen), 4*len(EXTENDED))
        self.assertEqual(self.seen[:6], [('new', '10'), ('new', '3')]*3)
        rows = read(self.archive/'tasks.json')
        self.assertEqual(len(rows), 6*len(EXTENDED))
        for model in EXTENDED:
            results = {r['task']: r['verdicts'] for r in rows if r['model'] == model}
            self.assertEqual(results, {
                'cvdp/new': dict(first='mismatch', selected='pass'),
                'vev2/shared': dict(first='pass', selected='pass'),
                'rtllm/lost': dict(first='pass', selected='mismatch'),
                'chipbench/fallback': dict(first='mismatch', selected='mismatch'),
                'vev2/absent': dict(first='no_submission', selected='no_submission'),
                'vev2/retained': dict(first='pass', selected='pass'),
            })
        for path in self.archive.glob('*.json'):
            self.assertNotIn('secret', path.read_text())
            self.assertNotIn(str(self.out), path.read_text())
        meta = read(self.archive/'manifest.json')
        self.assertEqual(meta['tasks_sha256'], sha(self.archive/'tasks.json'))
        self.assertEqual(meta['baseline_tasks_sha256'], sha(self.base/'tasks.json'))
        self.collect.reset_mock()
        self.run_score(check=True)
        self.collect.assert_not_called()
        self.assertEqual(len(self.seen), 12)

    def test_missing_freeze_prevents_access_to_baseline(self):
        (self.out/'seed_coder/frozen.json').unlink()
        with self.assertRaises(FileNotFoundError):
            self.run_score()
        self.control.assert_not_called()
        self.collect.assert_not_called()

    def test_tampered_selection_rejected_before_simulation(self):
        root = self.out/'goedel'
        frozen = read(root/'frozen.json')
        item = frozen['tasks']['cvdp/new']
        item['selected'] = 10
        write_json(root/'cvdp/new/choice.json', item)
        write_json(root/'frozen.json', frozen)
        with self.assertRaisesRegex(ValueError, 'Wrong selected'):
            self.run_score()
        self.collect.assert_not_called()

    def test_changed_response_or_diagnostic_rejected(self):
        path = self.out/'pythagoras/cvdp/new/extra/10'
        for name in ('response.json', 'prompt.txt', 'Design.sv', 'check.json'):
            artifact = path/name
            data = artifact.read_bytes()
            artifact.write_text('{"status":"unknown"}')
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.run_score()
            artifact.write_bytes(data)
        self.collect.assert_not_called()

    def test_archive_is_never_overwritten(self):
        (self.archive/'manifest.json').write_text('unrelated')
        with self.assertRaisesRegex(ValueError, 'Changed archive'):
            self.run_score()
        self.assertEqual((self.archive/'manifest.json').read_text(), 'unrelated')
        self.assertFalse((self.archive/'tasks.json').exists())

    def test_resume_and_changed_verdict_cache(self):
        self.run_score()
        verdict = self.out/'seed_coder/evaluation/cvdp/new/3/verdict.json'
        verdict.unlink()
        with self.assertRaisesRegex(ValueError, 'Missing cached'):
            self.run_score(check=True)
        self.run_score()
        self.assertEqual(len(self.seen), 13)
        data = read(verdict)
        write_json(verdict, dict(data, task_id='wrong'))
        with self.assertRaisesRegex(ValueError, 'Stale verdict'):
            self.run_score(check=True)


if __name__ == '__main__':
    unittest.main()
