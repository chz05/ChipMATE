"""Exercise trajectory selection, paired rates and a synthetic private-to-public export."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import export
import scores


def call(seed, **extra):
    return dict(seed=seed, tokens=100, prompt_tokens=250, finish='stop', **extra)


def rtl(seed, check):
    return call(seed, stage='rtl', check=check, mismatches=int(check == 'fail'))


def task(name='vev2/test'):
    return dict(model='goedel', task=name, rewritten=True, rewrite=call(9),
                claims=[call(7, valid=True)], assertions=3,
                design=[rtl(0, 'fail'), rtl(3, 'pass')], first=0, verified=3, selected=3,
                verdicts=dict(first='mismatch', selected='pass'))


class Policies(unittest.TestCase):
    def test_budget_and_fallback(self):
        row = task()
        row.update(claims=[call(7, valid=False), call(8, valid=True)], first=2, selected=2, verified=None,
                   verdicts=dict(first='pass', selected='pass'),
                   design=[call(0, stage='invalid_dsl'), call(1, stage='interface_fail'),
                           rtl(2, 'fail'), rtl(3, 'fail'), rtl(4, 'fail'), rtl(5, 'fail'),
                           call(6, stage='lean_compile_fail')])
        total = scores.summarize([row])['total']
        self.assertEqual((total['calls'], total['output_tokens'], total['input_tokens']), (10, 1000, 2500))
        self.assertEqual((total['repair_calls'], total['fallback'], total['passed']), (4, 1, 1))
        row['design'].append(rtl(7, 'pass'))
        with self.assertRaises(ValueError):
            scores.validate(row)

    def test_paired_rates(self):
        better, worse = task(), task('chipbench/test')
        worse['verdicts'] = dict(first='pass', selected='mismatch')
        missing = task('rtllm/test')
        missing.update(first=None, selected=None, verified=None,
                       design=[call(s, stage='invalid_dsl') for s in range(3)],
                       verdicts=dict(first='no_submission', selected='no_submission'))
        kept = task('cvdp/test')
        kept.update(design=[rtl(0, 'fail'), call(3, stage='keep')], verified=None, selected=0,
                    verdicts=dict(first='pass', selected='pass'))
        groups = scores.summarize([better, worse, missing, kept])
        total = groups['total']
        self.assertEqual((total['rate'], total['first_rate'], total['no_submission']), (0.5, 0.5, 1))
        self.assertEqual((total['gained'], total['lost']), (['vev2/test'], ['chipbench/test']))
        self.assertEqual((total['attempted_repair'], total['accepted_repairs'], total['verified']), (3, 2, 2))
        self.assertEqual(groups['rtllm']['rate'], 0)
        by_suite = scores.by_suite(dict.fromkeys(scores.MODELS, groups))
        self.assertEqual(by_suite.count('| 100.00% | 100.00% | 100.00% | 100.00% |'), 8)
        display = scores.coverage(dict.fromkeys(scores.MODELS, groups))
        self.assertEqual(display.count('| 100.00% | 100.00% | 75.00% | 75.00% | 50.00% |'), 4)

    def test_stop_on_pass_unknown_or_missing_assertions(self):
        for check in ('pass', 'unknown', 'no_claims'):
            row = task()
            row.update(verified=0 if check == 'pass' else None, selected=0, design=[rtl(0, check)],
                       verdicts=dict(first='mismatch', selected='mismatch'))
            if check == 'no_claims':
                row.update(assertions=0, claims=[call(7, valid=False), call(8, valid=False)])
            scores.validate(row)
            row['design'].append(rtl(3, 'pass'))
            with self.assertRaises(ValueError):
                scores.validate(row)

    def test_reject_illegal_traces(self):
        for fragment in (
            dict(design=[rtl(0, 'fail')]), dict(design=[rtl(0, 'fail'), rtl(1, 'pass')]),
            dict(design=[call(0, stage='keep')]), dict(selected=0), dict(first=None),
            dict(verified=0), dict(claims=[call(7, valid=True), call(8, valid=True)]),
            dict(assertions=0), dict(claims=[call(8, valid=True)]),
            dict(rewrite=call(8)), dict(rewrite=dict(call(9), tokens=8193)), dict(prompt='secret'),
            dict(verdicts=dict(first='no_submission', selected='pass')),
        ):
            with self.subTest(fragment=fragment), self.assertRaises(ValueError):
                scores.validate(dict(task(), **fragment))

    def test_exact_question_ids_and_models(self):
        ids, protocol = scores.baseline()
        h = '0'*64
        meta = dict(protocol=protocol, inputs_sha256=h, tasks_sha256=h, scoring_sha256=h, tools={}, scripts={},
                    hashes={k: dict(manifest=h, frozen=h, scores=h) for k in scores.MODELS})
        records = [dict(task(t), model=k) for k in scores.MODELS for t in ids]
        self.assertEqual(len(records), 1188)
        data = scores.compute(records, meta)
        self.assertIn('| Goedel-Prover-V3 | 100.00% |', scores.table(data))
        self.assertIn('| Goedel-Prover-V3 | 0.00% | 100.00% |', scores.table(data, True))
        with self.assertRaises(ValueError):
            scores.compute(records[:-1], meta)
        records[0]['task'] = records[1]['task']
        with self.assertRaises(ValueError):
            scores.compute(records, meta)


def save(path, value):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(value))
    return export.sha(path)


class Export(unittest.TestCase):
    def test_checkpoint_digests_privacy_and_repeatability(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            model, key = 'goedel', 'vev2/test'
            root = out/model
            blank = '0'*64
            _, protocol = scores.baseline()
            name = scores.MODELS[model]
            inputs_hash = save(out/'inputs.json', {key: dict(header='private', question='private')})
            run = dict(protocol, inputs_sha256=inputs_hash, model=model, public_baseline_sha256=protocol['baseline_sha256'],
                       checkpoint=protocol['models'][model], scripts={'property_all': export.sha(export.ROOT/'property_all.py')},
                       iverilog_sha256=blank)

            def private(subdir, item):
                path = root/key/subdir/str(item['seed'])
                path.mkdir(exist_ok=True, parents=True)
                (path/'prompt.txt').write_text('private')
                item['prompt'] = export.sha(path/'prompt.txt')
                ans = dict(seed=item['seed'], model=name, temperature=1.0, content='private', finish='stop',
                           usage=dict(completion_tokens=100, prompt_tokens=250))
                item['answer'] = save(path/'response.json', ans)
                return item

            spec = dict(text='private', calls=[private('structure', call(9))])
            claims = dict(cases=[dict(expected=[None, 42, 43, 44])], calls=[private('properties', call(7))])
            design = private('structured', rtl(0, 'pass'))
            d = root/key/'structured/0'
            save(d/'check.json', dict(status='pass', actual=[[0, 42], [0, 1, 43], [0, 1, 2, 44]]))
            (d/'Design.sv').write_text('private')
            design['design'] = export.sha(d/'Design.sv')
            row = dict(contract=spec, claims=claims, trace=dict(first=0, verified=0, calls=[design]), selected=0)
            save(root/key/'choice.json', row)
            save(root/key/'structure/contract.json', spec)
            save(root/key/'properties/claims.json', claims)

            def write_run(config):
                run_hash = save(root/'manifest.json', config)
                frozen_hash = save(root/'frozen.json', dict(manifest_sha256=run_hash, tasks={key: row}))
                scoring_hash = save(out/'scoring.json', dict(frozen_sha256={model: frozen_hash},
                                    scripts={}, tools=dict(iverilog=blank, vvp=blank)))
                save(root/'scores.json', dict(frozen_sha256=frozen_hash,
                                             tasks={key: dict(first='pass', selected='pass')}))
                save(root/'evaluation'/key/'0/verdict.json', dict(task_id='test', outcome='pass',
                    scoring_sha256=scoring_hash, design_sha256=design['design']))

            write_run(run)
            with patch.object(scores, 'baseline', return_value=({key}, protocol)), \
                    patch.dict(scores.MODELS, {model: name}, clear=True):
                files = export.export(out)
                self.assertEqual(files, export.export(out))
                self.assertNotIn('private', ''.join(files.values()))
                self.assertEqual(json.loads(files['summary.json'])[model]['total']['passed'], 1)
                write_run(dict(run, model='seed_coder'))
                with self.assertRaisesRegex(ValueError, 'Protocol mismatch'):
                    export.export(out)
                write_run(run)
                (d/'Design.sv').write_text('changed')
                with self.assertRaisesRegex(ValueError, 'Changed RTL'):
                    export.export(out)
                (d/'Design.sv').write_text('private')
                (d/'response.json').write_text('changed')
                with self.assertRaisesRegex(ValueError, 'Changed prompt or reply'):
                    export.export(out)
                save(root/'manifest.json', dict(run, model='seed_coder'))
                with self.assertRaisesRegex(ValueError, 'Inconsistent hashes'):
                    export.export(out)


if __name__ == '__main__':
    unittest.main()
