"""Offline fixture. No model calls or benchmark records are needed."""
import gzip
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import property_all_score as scorer
from agent_a import read, sha
from batch import write_json


class TestOfflineScoring(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(scorer.batch, 'generate', side_effect=AssertionError))
        self.enterContext(patch.object(scorer.batch, 'verify_service', side_effect=AssertionError))
        self.enterContext(patch.object(scorer.batch, 'SIZES', {'toy': 4}))
        self.enterContext(patch.object(scorer, 'environment', return_value={}))

        def metadata(out, model):
            return dict(model=model, inputs_sha256=sha(out/'inputs.json'))

        self.enterContext(patch.object(scorer.property_all, 'manifest', metadata))
        self.sims = []
        public = dict(question='Copy x to y.', header='module Top(input x, output y);')

        def simulate(task, design, dest):
            self.sims.append(dest)
            return 'pass' if design == 'correct' else 'mismatch'

        traces = {
            'repair': ([(0, 'fail'), (3, 'pass')], 0, 3),
            'fallback': ([(0, 'fail'), (3, 'keep')], 0, None),
            'zero': ([(0, 'pass')], 0, 0),
            'absent': ([(s, 'invalid_dsl') for s in range(3)], None, None),
        }
        group = [('toy', dict(id=name, **public), None, None, simulate) for name in traces]
        self.collect = self.enterContext(patch.object(scorer.batch, 'collect', return_value={'toy': group}))
        write_json(self.out/'inputs.json', {'toy/'+name: public for name in traces})
        for model in scorer.MODELS:
            root = self.out/model
            root.mkdir()
            write_json(root/'manifest.json', metadata(self.out, model))
            tasks = {}
            for name, (steps, first, verified) in traces.items():
                folder = root/'toy'/name
                contract = dict(calls=[self.call(folder/'structure', 9)])
                claims = dict(calls=[self.call(folder/'properties', 7)])
                calls = []
                for seed, status in steps:
                    call = self.call(folder/'structured', seed)
                    if status in ('pass', 'fail'):
                        code = folder/'structured'/str(seed)/'Design.sv'
                        code.write_text('wrong' if name == 'repair' and seed == 0 else 'correct')
                        call.update(stage='rtl', check=status, design=sha(code))
                    else:
                        call.update(stage=status)
                    calls.append(call)
                trace = dict(calls=calls, first=first, verified=verified)
                row = dict(trace=trace, contract=contract, claims=claims,
                           selected=verified if verified is not None else first)
                write_json(folder/'choice.json', row)
                tasks['toy/'+name] = row
            write_json(root/'frozen.json', dict(tasks=tasks, manifest_sha256=sha(root/'manifest.json')))

    @staticmethod
    def call(root, seed):
        dest = root/str(seed)
        dest.mkdir(parents=True)
        (dest/'prompt.txt').write_text('public')
        write_json(dest/'response.json', dict(seed=seed))
        return dict(seed=seed, prompt=sha(dest/'prompt.txt'), answer=sha(dest/'response.json'))

    def test_paired_verdicts_and_resume(self):
        scorer.score(self.out, 3)
        for model in scorer.MODELS:
            data = read(self.out/model/'scores.json')
            self.assertEqual(data['frozen_sha256'], sha(self.out/model/'frozen.json'))
            self.assertEqual(data['tasks'], {
                'toy/repair': dict(first='mismatch', selected='pass'),
                'toy/fallback': dict(first='pass', selected='pass'),
                'toy/zero': dict(first='pass', selected='pass'),
                'toy/absent': dict(first='no_submission', selected='no_submission'),
            })
        self.assertEqual(len(self.sims), 16)
        (self.sims[0]/'verdict.json').unlink()
        scorer.score(self.out, 3)
        self.assertEqual(len(self.sims), 17)

    def test_missing_freeze_or_changed_design_blocks_every_score(self):
        root = self.out/'oprover'
        freeze = root/'frozen.json'
        freeze.rename(root/'unfinished')
        with self.assertRaises(FileNotFoundError):
            scorer.score(self.out, 1)
        (root/'unfinished').rename(freeze)
        (root/'toy/repair/structured/0/Design.sv').write_text('changed')
        with self.assertRaisesRegex(ValueError, 'Frozen RTL changed'):
            scorer.score(self.out, 1)
        self.collect.assert_not_called()
        self.assertFalse((self.out/'scoring.json').exists())

    def test_incorrect_replacement_rejected_before_benchmark_load(self):
        root = self.out/'seed_coder'
        frozen = read(root/'frozen.json')
        row = frozen['tasks']['toy/repair']
        row['selected'] = 0
        write_json(root/'toy/repair/choice.json', row)
        write_json(root/'frozen.json', frozen)
        with self.assertRaisesRegex(ValueError, 'Incorrect fallback'):
            scorer.score(self.out, 1)
        self.collect.assert_not_called()

    def test_public_identity_mismatch_prevents_simulation(self):
        self.collect.return_value['toy'][0][1]['header'] = 'changed'
        with self.assertRaisesRegex(ValueError, 'Scoring inputs differ'):
            scorer.score(self.out, 1)
        self.assertFalse(self.sims)

    def test_environment_errors_never_become_verdicts(self):
        dest = self.out/'error'

        def fail(task, design, path):
            (path/'compile.log').write_text('No space left on device')
            return 'compile_fail'

        with self.assertRaisesRegex(RuntimeError, 'simulator environment'):
            scorer.evaluate(dest, dict(id=1), fail, 'body', 'a')
        self.assertFalse((dest/'verdict.json').exists())
        with self.assertRaisesRegex(RuntimeError, 'evaluation_error'):
            scorer.evaluate(self.out/'other', dict(id=1), lambda *_: 'evaluation_error', 'body', 'a')

    def test_timeout_preserved_and_stale_cache_rejected(self):
        dest = self.out/'timeout'
        log = b'waiting\n' * (1024**2 + 1)

        def timeout(task, design, path):
            (path/'cvdp.log').write_bytes(log)
            return 'timeout'

        self.assertEqual(scorer.evaluate(dest, dict(id=1), timeout, 'body', 'a'), 'timeout')
        with gzip.open(dest/'cvdp.log.gz') as f:
            self.assertEqual(f.read(), log)
        for task, design, scoring_hash in [(2, 'body', 'a'), (1, 'other', 'a'), (1, 'body', 'b')]:
            with self.assertRaisesRegex(ValueError, 'Stale verdict'):
                scorer.evaluate(dest, dict(id=task), timeout, design, scoring_hash)


class TestIndependentVerilogEval(unittest.TestCase):
    def test_runner_status_includes_compile_failure(self):
        from bench_vev2 import synth_tb
        from property_all_vev2 import simulate
        ref = 'module RefModule(input x, output y); assign y=x; endmodule'
        tb = synth_tb(ref)
        self.assertEqual(simulate(ref, ref, tb)[0], 'pass')
        self.assertEqual(simulate(ref.replace('=x', '=~x'), ref, tb)[0], 'mismatch')
        status, error = simulate(ref.replace('=x', '=**'), ref, tb)
        self.assertEqual(status, 'compile_fail')
        self.assertTrue(error.strip())

    def test_infrastructure_error_is_not_a_verdict(self):
        import subprocess
        from property_all_vev2 import simulate
        proc = subprocess.CompletedProcess(['iverilog'], 1, b'', b'Error opening temporary file')
        with patch.object(subprocess, 'run', return_value=proc), self.assertRaises(RuntimeError):
            simulate('module T(); endmodule', 'module R(); endmodule', '')


if __name__ == '__main__':
    unittest.main()
