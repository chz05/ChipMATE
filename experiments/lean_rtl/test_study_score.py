"""Exercise both offline study formats without opening any benchmark task."""
from contextlib import redirect_stdout
import csv
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from batch import write_json
import study_score as study


class TestStudyScore(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(study, 'ARCHIVE', self.out/'archive'))
        study.ARCHIVE.mkdir()
        self.ids = {s: {f't{i}': None for i in range(n)} for s, n in study.SIZES.items()}
        write_json(study.ARCHIVE/'manifest.json', dict(prompts=self.ids))
        write_json(self.out/'manifest.json', {'run': 'synthetic'})
        self.enterContext(patch.object(study.legacy, 'environment', side_effect=lambda: {'scripts': {}}))
        self.loader = self.enterContext(patch.object(study, 'inputs', side_effect=self.inputs))
        self.calls = []

    def inputs(self, single, ids, dataset):
        def simulate(task, design, dest):
            self.calls.append((task['key'], design))
            if design == 'disk-error':
                (dest/'compile.log').write_text('Error opening temporary file')
                return 'compile_fail'
            return design

        jobs = {key: (dict(id=key.split('/')[1], key=key), simulate) for key in ids}
        nv = {key: ('', '', b'', b'') for key in ids
              if dataset is not None and key.startswith('vev2/')}
        return jobs, nv

    def freeze(self, single=False, status='pass'):
        rows = {}
        for suite in study.suites(single):
            for name in self.ids[suite]:
                key = suite+'/'+name
                code = 'timeout' if suite == 'cvdp' else status
                folder = self.out/key
                if single:
                    rows[key] = dict(design=None)
                    if name == 't0':
                        folder.mkdir(parents=True)
                        (folder/'Design.sv').write_text(code)
                        rows[key]['design'] = study.sha(folder/'Design.sv')
                else:
                    calls = [dict(round=1, stage='plan')]
                    rows[key] = dict(first=None, selected=None, calls=calls)
                    if name == 't0':
                        for i, body in enumerate(['mismatch', code], 2):
                            path = folder/f'round_{i}'/'Design.sv'
                            path.parent.mkdir(parents=True)
                            path.write_text(body)
                            calls.append(dict(round=i, stage='rtl', design=study.sha(path)))
                        rows[key].update(first=2, selected=3)
        write_json(self.out/'frozen.json', dict(manifest_sha256=study.sha(self.out/'manifest.json'),
                                                 tasks=rows))

    def test_selected_only_resume_and_denominators(self):
        self.freeze()
        report = study.score(self.out, workers=1)
        with (self.out/'scores.csv').open() as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 141)
        self.assertEqual(report['csv_sha256'], study.sha(self.out/'scores.csv'))
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.calls[0], ('cvdp/t0', 'timeout'))
        self.assertNotIn('mismatch', [body for _, body in self.calls])
        self.assertEqual(report['tasks']['rtllm/t0']['selected_round'], 3)
        self.assertEqual(report['summary']['chipmate']['combined'],
                         dict(pass_rate=2/141, outcomes={'pass': 2, 'timeout': 1, 'no_submission': 138}))
        self.assertEqual(study.score(self.out), report)
        self.assertEqual(len(self.calls), 3)
        path = self.out/'evaluation/rtllm/t0/verdict.json'
        path.unlink()
        self.assertEqual(study.score(self.out), report)
        self.assertEqual(self.calls[3:], [('rtllm/t0', 'pass')])
        write_json(path, dict(study.read(path), design_sha256='stale'))
        with self.assertRaisesRegex(ValueError, 'Stale verdict'):
            study.score(self.out)

    def test_single_optional_upstream_is_separate(self):
        self.freeze(single=True)
        with patch.object(study.ve, 'upstream_sim', return_value=('mismatch', '')) as sim:
            result = study.score(self.out, single=True, dataset=self.out)
            self.assertEqual(study.score(self.out, single=True, dataset=self.out), result)
            sim.assert_called_once()
        self.assertEqual(len(result['tasks']), 297)
        self.assertEqual(result['summary']['chipmate']['combined']['pass_rate'], 3/297)
        self.assertEqual(result['summary']['verilogeval']['vev2']['outcomes'],
                         {'no_submission': 155, 'mismatch': 1})
        self.assertIsNone(result['tasks']['cvdp/t0']['verilogeval'])
        self.assertEqual(result['tasks']['vev2/t0']['chipmate'], 'pass')
        self.assertEqual(result['tasks']['vev2/t0']['verilogeval'], 'mismatch')
        with self.assertRaisesRegex(ValueError, 'Frozen artifact changed'):
            study.score(self.out, single=True)

    def test_reject_invalid_freeze_before_loading_data(self):
        self.freeze()
        with self.assertRaisesRegex(ValueError, 'Incomplete freeze'):
            study.score(self.out, single=True)
        frozen = self.out/'frozen.json'
        doc = study.read(frozen)
        doc['tasks']['rtllm/t0']['selected'] = 1
        write_json(frozen, doc)
        with self.assertRaisesRegex(ValueError, 'Selection'):
            study.score(self.out)
        doc['tasks']['rtllm/t0']['selected'] = 3
        write_json(frozen, doc)
        (self.out/'rtllm/t0/round_3/Design.sv').write_text('tampered')
        with self.assertRaisesRegex(ValueError, 'changed design'):
            study.score(self.out)
        self.loader.assert_not_called()

    def test_single_hash_required(self):
        self.freeze(single=True)
        (self.out/'cvdp/t0/Design.sv').write_text('tampered')
        with self.assertRaisesRegex(ValueError, 'changed design'):
            study.score(self.out, single=True)
        self.loader.assert_not_called()

    def test_infrastructure_error_not_cached(self):
        self.freeze(status='disk-error')
        with self.assertRaisesRegex(RuntimeError, 'simulator environment'):
            study.score(self.out, workers=1)
        self.assertFalse((self.out/'evaluation/chipbench/t0/verdict.json').exists())
        self.assertFalse((self.out/'scores.json').exists())

    def test_benchmark_adapters(self):
        import bench_cvdp
        with patch.object(bench_cvdp, '_simulate', return_value='timeout') as sim:
            self.assertEqual(bench_cvdp.score({}, 'toy', self.out), 'timeout')
            self.assertEqual(sim.call_args.kwargs['timeout'], 300)
        ref = 'module RefModule(input x, output y); assign y=x; endmodule'
        task = dict(id='synthetic', ref=ref)
        self.assertEqual(study.chipmate_ve(task, ref, self.out), 'pass')
        self.assertEqual(study.chipmate_ve(task, ref.replace('=x', '=~x'), self.out), 'mismatch')

    def test_missing_python_dependency_is_not_an_hdl_failure(self):
        fn = study.checked_scorer('cvdp', lambda *_: 'compile_fail')
        log = self.out/'cvdp.log'
        log.write_text('ModuleNotFoundError: cocotb')
        with self.assertRaisesRegex(RuntimeError, 'simulator startup'):
            fn({}, 'toy', self.out)
        log.write_text('dut.sv:2: syntax error')
        self.assertEqual(fn({}, 'toy', self.out), 'compile_fail')


if __name__ == '__main__':
    unittest.main()
