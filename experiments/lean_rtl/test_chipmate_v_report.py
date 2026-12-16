"""Exercise export with generated toy records and synthetic grades. No model or simulator."""
from contextlib import redirect_stdout
import csv
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import chipmate_v_lean as run
import chipmate_v_report as report
from chipmate_v_lean import pair
import study_score
from test_chipmate_v_lean import RecordedStub
from test_legacy_inputs import Inline, HEADER, RTL, REF


V, R, B, C = 'vev2/example', 'rtllm/example', 'chipbench/example', 'cvdp/example'
BASELINE = {V: 'mismatch', R: 'pass', B: 'pass', C: 'timeout'}
LEAN = {V: 'pass', R: 'mismatch', B: 'no_submission', C: 'timeout'}
FIRST = {V: 'mismatch', R: 'pass', B: 'no_submission', C: 'timeout'}


def vectors(code, signal):
    return [dict(y=r['a'] ^ int('~a' in code or 'invert' in code)) for r in signal.rows], None


class TestReport(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(StringIO()))
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.out, self.dest = root/'private', root/'results'
        base = root/'prior.csv'
        base.write_text('task,lean\n'+''.join(f'{k},{v}\n' for k, v in BASELINE.items()))
        self.enterContext(patch.object(report, 'BASE', base))
        self.enterContext(patch.object(report, 'BASE_SHA', pair.sha(base)))
        self.enterContext(patch.dict(os.environ, LEAN_BIN=sys.executable))
        for mod in (report, run):
            self.enterContext(patch.object(mod, 'SIZES', dict.fromkeys(report.SIZES, 1)))
        data = {k: dict(question='PRIVATE CONTENT', header=HEADER) for k in BASELINE}
        self.enterContext(patch.object(pair, 'public', return_value=data))
        self.enterContext(patch.object(pair.sim, 'verilog', vectors))
        self.enterContext(patch.object(pair, 'reference', lambda lang, text, sig: vectors(text, sig)))
        self.enterContext(patch.object(study_score, 'protocol',
            lambda frozen, single, dataset: dict(frozen_sha256=frozen, single=single,
                                                 upstream_revision=None, upstream_sha256=dataset)))
        cfg = run.config(data)
        records = {}
        for k, item in data.items():
            def submit(path, prompt, seed):
                invert = (path.stem == 'v0') == (k == V)
                code = RTL.replace('= a', '= ~a') if invert else RTL
                answer = '' if k == B else '```verilog\n'+code+'\n```'
                return RecordedStub('V', answer).submit(path, prompt, seed)
            ref = REF+(' -- invert' if k == R else '') if k in (V, R) else ''
            backend = RecordedStub('V', '')
            backend.submit = submit
            agents = {'verilog': backend, 'lean': RecordedStub('L', ref)}
            records[k] = run.trajectory(self.out, k, item, agents, Inline(), Inline())
        for arm in run.ARMS:
            folder = self.out/arm
            pair.seal(folder/'manifest.json', dict(cfg, arm=arm))
            pair.seal(folder/'frozen.json', dict(manifest_sha256=pair.sha(folder/'manifest.json'),
                                                tasks={k: r[arm] for k, r in records.items()}))
        run.verify(self.out, data, cfg)
        for arm, results in [('first', FIRST), ('lean', LEAN)]:
            folder = self.out/arm
            frozen = pair.sha(folder/'frozen.json')
            pair.seal(folder/'scoring.json', study_score.protocol(frozen, True, None))
            scoring = pair.sha(folder/'scoring.json')
            rows = {}
            for key, grade in results.items():
                design = records[key][arm]['design']
                rows[key] = dict(selected_round=None, design_sha256=design, chipmate=grade,
                                 verilogeval=None)
                if design:
                    path = folder/'evaluation'/key/'verdict.json'
                    path.parent.mkdir(parents=True)
                    pair.seal(path, dict(task_id=key.split('/')[1], outcome=grade,
                                         design_sha256=design, scoring_sha256=scoring))
            study_score.report(folder, rows, True, None, frozen, scoring)

    def test_export_and_check(self):
        stats = report.report(self.out, self.dest, write=True)
        self.assertEqual(stats, report.report(self.out, self.dest))
        with patch.object(pair, 'public', side_effect=AssertionError('private read')):
            self.assertEqual(stats, report.report(self.out, self.dest, public=True))
        group = stats['combined']
        self.assertEqual(group['tasks'], 4)
        self.assertEqual(group['pass_rate'], dict(qwen_lean=.5, chipmate_v_lean=.25, chipmate_v_first=.25))
        self.assertEqual(group['gained'], [V])
        self.assertEqual(group['lost'], [B, R])
        self.assertEqual(group['gained_vs_first'], [V])
        self.assertEqual(group['lost_vs_first'], [R])
        self.assertEqual(group['attempts'], 24)
        self.assertEqual(group['exact_agreement'], 2)
        self.assertEqual(group['passed_with_exact_agreement'], 1)
        self.assertEqual(stats['cvdp']['outcomes']['chipmate_v_lean'], {'timeout': 1})
        tasks = list(csv.DictReader(StringIO((self.dest/'tasks.csv').read_text())))
        self.assertEqual(tuple(tasks[0]), report.FIELDS)
        for file in self.dest.iterdir():
            for text in ('PRIVATE CONTENT', str(self.out), REF, RTL, pair.sha(self.out/'audit.json')):
                self.assertNotIn(text, file.read_text())

    def test_changed_public_fields(self):
        report.report(self.out, self.dest, write=True)
        path = self.dest/'tasks.csv'
        old = path.read_text()
        for new in (old.replace('timeout', 'PRIVATE CONTENT'), old.replace(',3,9,', ',3,8,'),
                    old.replace(',1,3,1', ',1,3,0'), old.replace(B, R)):
            path.write_text(new)
            with self.assertRaises(ValueError):
                report.report(self.out, self.dest, public=True)
        path.write_text(old)
        (self.dest/'summary.json').write_text('{}')
        for public in (True, False):
            with self.assertRaisesRegex(ValueError, 'Archive differs'):
                report.report(self.out, self.dest, public=public)

    def test_tampering(self):
        def changed(name, field, value):
            path = self.out/name
            before = path.read_bytes()
            obj = json.loads(before)
            obj[field] = value
            path.write_text(json.dumps(obj))
            with self.subTest(name=name), self.assertRaises(ValueError):
                report.report(self.out, self.dest, write=True)
            path.write_bytes(before)
        changed('audit.json', 'tasks', 5)
        changed('first/manifest.json', 'roles', {})
        changed('lean/frozen.json', 'tasks', {})
        changed('lean/scoring.json', 'single', False)
        changed('first/scores.json', 'summary', {})
        changed('lean/scores.json', 'csv_sha256', '0'*64)
        changed(f'first/evaluation/{V}/verdict.json', 'outcome', 'pass')
        changed(f'lean/evaluation/{V}/verdict.json', 'design_sha256', '0'*64)
        self.assertFalse(self.dest.exists())

    def test_changed_baseline_and_changed_submission(self):
        path = self.out/'lean'/V/'Design.sv'
        path.write_text('different')
        with self.assertRaisesRegex(ValueError, 'submitted bytes'):
            report.report(self.out, self.dest, write=True)
        report.BASE.write_text('changed')
        with self.assertRaisesRegex(ValueError, 'Changed file'):
            report.baseline()


if __name__ == '__main__':
    unittest.main()
