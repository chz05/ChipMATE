"""Toy submissions and archived verdicts only. No benchmark inputs or inference."""
from collections import Counter
from contextlib import redirect_stdout
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from batch import digest, write_json
import legacy_proof_score as scorer
import study_score

HEADER = 'module TopModule(input x, output y);'
PASS = (HEADER+' assign y=x; endmodule').encode()
FAIL = PASS.replace(b'y=x', b'y=~x')
TIMEOUT = PASS.replace(b'y=x', b'y=0')
V, R, B, C = 'vev2/toy0', 'rtllm/toy0', 'chipbench/toy0', 'cvdp/toy0'
OTHER = 'cvdp/toy1'


class TestLegacyProofScore(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(io.StringIO()))
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.out = root/'trial'
        self.old = root/'baseline'
        self.pub = root/'published.csv'
        self.out.mkdir()
        self.old.mkdir()
        archive = root/'archive'
        archive.mkdir()
        self.enterContext(patch.object(scorer.previous, 'HISTORY', self.old))
        self.enterContext(patch.object(scorer.previous, 'PUBLISHED', self.pub))
        self.enterContext(patch.object(study_score, 'ARCHIVE', archive))
        self.enterContext(patch.object(study_score.legacy, 'environment',
                                       side_effect=lambda: dict(scripts={}, tools={})))
        names = {s: {f'toy{i}': None for i in range(n)} for s, n in scorer.SIZES.items()}
        write_json(archive/'manifest.json', dict(prompts=names))
        self.keys = [s+'/'+name for s in names for name in names[s]]
        self.data = {k: dict(header=HEADER, question=k) for k in self.keys}
        self.loader = self.enterContext(patch.object(study_score, 'inputs', side_effect=self.inputs))
        self.calls = []
        public = digest(json.dumps(self.data, sort_keys=True).encode())
        write_json(self.old/'manifest.json',
                   dict(arm='lean', public_sha256=public,
                        roles=dict(verilog='Q', python='Q', lean='L'),
                        checkpoints={k: scorer.previous.study_summary.CHECKPOINTS[k] for k in 'QL'}))
        write_json(self.out/'manifest.json', dict(ids=self.keys, public_sha256=public))

        old = {V: FAIL, R: PASS, C: PASS, B: PASS}
        new = {V: PASS, R: PASS, C: FAIL, OTHER: TIMEOUT}
        traces, tasks = {}, {}
        for key in self.keys:
            folder = self.out/key
            folder.mkdir(parents=True)
            write_json(folder/'trace.json', dict(task=key))
            traces[key] = scorer.sha(folder/'trace.json')
            tasks[key] = {}
            for arm, codes, base in [('baseline', old, self.old), ('proof', new, self.out)]:
                tasks[key][arm] = None
                if key in codes:
                    (base/key).mkdir(parents=True, exist_ok=True)
                    (base/key/'Design.sv').write_bytes(codes[key])
                    tasks[key][arm] = digest(codes[key])
        write_json(self.out/'traces.json', traces)
        self.frozen = self.out/'frozen.json'
        write_json(self.frozen, dict(tasks=tasks, manifest_sha256=scorer.sha(self.out/'manifest.json'),
                                     traces_sha256=scorer.sha(self.out/'traces.json')))
        past = {k: dict(design=t['baseline']) for k,t in tasks.items()}
        write_json(self.old/'frozen.json', dict(tasks=past,
                                               manifest_sha256=scorer.sha(self.old/'manifest.json')))
        frozen = scorer.sha(self.old/'frozen.json')
        write_json(self.old/'scoring.json', study_score.protocol(frozen, True, True))
        rows = {}
        with self.pub.open('w', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(['task','lean','lean_nvlabs'])
            for key, item in past.items():
                grade = 'no_submission' if key not in old else self.verdict(old[key])
                nv = grade if key.startswith('vev2/') else None
                rows[key] = dict(selected_round=None, design_sha256=item['design'],
                                 chipmate=grade, verilogeval=nv)
                writer.writerow([key,grade,nv])
        study_score.report(self.old, rows, True, True, frozen, scorer.sha(self.old/'scoring.json'))

    def inputs(self, single, keys, dataset):
        self.assertEqual((single, keys, dataset), (True, set(self.keys), None))
        return {k: (dict(self.data[k], id=k.split('/')[1]), self.simulate) for k in keys}, {}

    @staticmethod
    def verdict(code):
        return {PASS:'pass', FAIL:'mismatch', TIMEOUT:'timeout'}[code]

    def simulate(self, task, code, dest):
        key = task['question']
        self.calls.append((key, code.encode()))
        if key == getattr(self, 'interrupt', None):
            raise RuntimeError('synthetic interruption')
        return self.verdict(code.encode())

    def score(self):
        return scorer.score(self.out, workers=1)

    def test_reuse_and_changed_arms(self):
        result = self.score()
        self.assertEqual(self.calls, [(C, FAIL), (OTHER, TIMEOUT), (V, PASS)])
        self.assertEqual(result, scorer.read(self.out/'scores.json'))
        self.assertEqual(result, self.score())
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(result['tasks'][B]['proof']['chipmate'], 'no_submission')
        self.assertEqual(result['tasks'][OTHER]['proof']['chipmate'], 'timeout')
        self.assertEqual(result['tasks'][V]['proof']['chipmate'], 'pass')
        self.assertEqual(result['tasks'][R]['proof'], result['tasks'][R]['baseline'])
        scores = result['summary']['chipmate']
        self.assertEqual(scores['combined']['baseline']['pass_rate'], 3/297)
        self.assertEqual(scores['combined']['proof']['pass_rate'], 2/297)
        self.assertEqual(scores['vev2']['proof']['pass_rate'], 1/156)
        for suite, n in scorer.SIZES.items():
            for arm in scorer.ARMS:
                self.assertEqual(scores[suite][arm]['tasks'], n)
        self.assertTrue(scorer.read(self.out/'scoring.json')['history']['reuse_verdicts'])

    def test_protocol_change_rescores_unique_submissions(self):
        with patch.object(study_score.legacy, 'environment',
                          side_effect=lambda: dict(scripts={}, tools={'vvp':'changed'})):
            report = self.score()
        self.assertEqual(Counter(k for k,_ in self.calls), {V:2, R:1, C:2, B:1, OTHER:1})
        self.assertEqual(report['tasks'][R]['proof'], report['tasks'][R]['baseline'])
        self.assertFalse(scorer.read(self.out/'scoring.json')['history']['reuse_verdicts'])

    def test_resimulate_overrides_compatible_history(self):
        argv = ['legacy_proof_score.py', '--out', str(self.out), '--workers', '1', '--resimulate']
        with (patch('sys.argv', argv), patch.object(scorer.os, 'umask'),
              patch.dict(scorer.os.environ), patch.object(tempfile, 'tempdir', tempfile.tempdir),
              patch.object(self, 'verdict', return_value='mismatch')):
            scorer.main()
        cfg = scorer.read(self.out/'scoring.json')
        self.assertTrue(cfg['history']['reuse_verdicts'])
        self.assertTrue(cfg['resimulate'])
        self.assertCountEqual(self.calls, [(V, FAIL), (V, PASS), (R, PASS), (B, PASS),
                                           (C, PASS), (C, FAIL), (OTHER, TIMEOUT)])
        # Both arms share one design here. Its archived verdict was pass.
        rows = scorer.read(self.out/'scores.json')['tasks'][R]
        for arm in scorer.ARMS:
            self.assertEqual(rows[arm]['chipmate'], 'mismatch')
        with self.assertRaisesRegex(ValueError, 'scoring.json differs'):
            self.score()

    def test_requires_full_set_before_grading(self):
        raw = self.frozen.read_text()
        obj = scorer.read(self.frozen)
        del obj['tasks'][V]
        with patch.object(scorer.previous, 'historical') as history:
            for data in [json.dumps(obj), '{"tasks":{},'+raw[1:]]:
                self.frozen.write_text(data)
                with self.assertRaises(ValueError):
                    self.score()
            history.assert_not_called()
            self.loader.assert_not_called()

    def test_changed_or_missing_trace_blocks_grading(self):
        path = self.out/V/'trace.json'
        path.write_text('{}')
        with patch.object(scorer.previous, 'historical') as history:
            with self.assertRaisesRegex(ValueError, 'changed file'):
                self.score()
            path.unlink()
            with self.assertRaisesRegex(ValueError, 'Missing'):
                self.score()
            history.assert_not_called()
            self.loader.assert_not_called()

    def test_mismatched_baseline_blocks_grading(self):
        (self.old/V/'Design.sv').write_bytes(PASS)
        with patch.object(scorer.previous, 'historical') as history:
            with self.assertRaisesRegex(ValueError, 'changed file'):
                self.score()
            new = scorer.read(self.frozen)
            new['tasks'][V]['baseline'] = digest(PASS)
            write_json(self.frozen, new)
            with self.assertRaisesRegex(ValueError, 'historical freeze'):
                self.score()
            history.assert_not_called()
            self.loader.assert_not_called()

    def test_changed_proof_and_unselected_submission(self):
        path = self.out/B/'Design.sv'
        path.write_bytes(PASS)
        with self.assertRaisesRegex(ValueError, 'unselected RTL'):
            self.score()
        path.unlink()
        path = self.out/V/'Design.sv'
        path.write_bytes(FAIL)
        with self.assertRaisesRegex(ValueError, 'changed file'):
            self.score()
        path.unlink()
        path.symlink_to(self.out/R/'Design.sv')
        with self.assertRaisesRegex(ValueError, 'indirect'):
            self.score()
        self.loader.assert_not_called()

    def test_different_public_task_fails(self):
        self.data[R]['question'] = 'other'
        with self.assertRaisesRegex(ValueError, 'inputs differ'):
            self.score()
        self.assertFalse(self.calls)

    def test_historical_score_must_match_public_archive(self):
        self.pub.write_text(self.pub.read_text().replace(',pass,', ',mismatch,'))
        with self.assertRaisesRegex(ValueError, 'archived'):
            self.score()
        self.loader.assert_not_called()

    def test_interruption_and_stale_cache(self):
        self.interrupt = OTHER
        with self.assertRaisesRegex(RuntimeError, 'synthetic interruption'):
            self.score()
        self.assertFalse((self.out/'scores.json').exists())
        self.interrupt = None
        self.score()
        self.assertEqual(self.calls.count((C, FAIL)), 1)
        saved = self.out/'evaluation'/V/digest(PASS)/'verdict.json'
        verdict = scorer.read(saved)
        verdict['task_id'] = R
        write_json(saved, verdict)
        with self.assertRaisesRegex(ValueError, 'Stale verdict'):
            self.score()


if __name__ == '__main__':
    unittest.main()
