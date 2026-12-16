"""Exercise the public report with archived inputs and synthetic new verdicts only."""
from hashlib import sha256
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest

import study_summary as study


def save(path, data):
    raw = data.encode() if isinstance(data, str) else json.dumps(data).encode()
    path.write_bytes(raw)
    return sha256(raw).hexdigest()


class StudySummaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.tmp)
        self.out = self.root/'report'
        (self.root/'results').symlink_to(study.ROOT/'results')
        self.runs = self.root/'runs'
        self.runs.mkdir()
        prompts = json.loads((self.root/'results/sparkle_tutorial_8192/manifest.json').read_bytes())['prompts']
        self.all = [s+'/'+name for s in study.SUITES for name in prompts[s]]
        self.ve = [k for k in self.all if k.startswith('vev2/')]
        self.extra = [k for k in self.all if k not in self.ve]
        self.write('plan_review_ve/goedel', self.ve, 82, pilot=True)
        self.write('plan_review_more/goedel', self.extra, 0, nv=False)

    def write(self, path, tasks, passed, nv=True, pilot=False, base=False, **settings):
        folder = self.runs/path
        folder.mkdir(parents=True, exist_ok=True)
        freeze = {}
        if folder.parent.name == 'paired_agents':
            roles = dict(verilog='Q' if base else 'V', python='Q' if base else 'P', lean='L')
            manifest = dict(roles=roles, arm=folder.name, seed=42, private_path='/local/not-public',
                            checkpoints={k: study.CHECKPOINTS[k] for k in roles.values()})
            manifest.update(settings)
            freeze['manifest_sha256'] = save(folder/'manifest.json', manifest)
        frozen = save(folder/'frozen.json', freeze)
        cfg = {'frozen_sha256': frozen}
        cfg['verilogeval_revision' if pilot else 'upstream_revision'] = study.NV_REV if nv else None
        cfg['dataset_sha256' if pilot else 'upstream_sha256'] = study.NV_SHA if nv else None
        scoring = save(folder/'scoring.json', cfg)
        rows = {}
        for i, task in enumerate(tasks):
            verdict = 'pass' if i < passed else 'no_submission'
            upstream = verdict if nv and task.startswith('vev2/') else None
            digest = 'a'*64 if i < passed else None
            if pilot:
                rows[task.split('/')[1]] = dict(chipmate_first='pass', chipmate_selected=verdict,
                    selected_sha256=digest, verilogeval_selected='mismatch' if i == 0 else upstream)
            else:
                rows[task] = dict(chipmate=verdict, verilogeval=upstream, design_sha256=digest)
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=['task', *next(iter(rows.values()))])
        writer.writeheader()
        for key, row in rows.items():
            writer.writerow(dict(task=key, **row))
        digest = save(folder/'scores.csv', buf.getvalue())
        save(folder/'scores.json', dict(tasks=rows, frozen_sha256=frozen, scoring_sha256=scoring,
                                        csv_sha256=digest, private_note='DO NOT COPY'))

    def test_aggregate_selected_only_and_archive(self):
        text = study.export(self.root, self.out, False)
        self.assertIn('50.00% | 24.24% | 16.67% | 19.23% | 35.69%', text)
        self.assertIn('52.56% | 0.00% | 0.00% | 0.00% | 27.61%', text)
        self.assertIn('plan and review | 51.92%', text)
        data = (self.out/'tasks.csv').read_text()
        self.assertEqual(len(list(csv.DictReader(io.StringIO(data)))), 297)
        self.assertNotIn('DO NOT COPY', data+text)
        self.assertNotIn('sha256', data)
        self.assertNotIn('first', data.splitlines()[0].split(','))

    def test_paired_and_optional_baseline(self):
        study.export(self.root, self.out, False)
        self.write('paired_agents/python', self.all, 50)
        self.write('paired_agents/lean', self.all, 56)
        text = study.export(self.root, self.out, True)
        self.assertIn('gained 6 tasks and lost 0', text)
        self.assertIn('+2.02 percentage points', text)
        self.assertIn('p = 0.03125', text)
        self.assertIn('ChipMATE-V-9B + ChipMATE-P-9B (Python)', text)
        self.assertIn('ChipMATE-V-9B + Goedel-Prover-V3 (Lean)', text)
        self.assertNotIn('were unavailable', text)
        self.assertNotIn('first candidate', text)
        self.write('paired_agents/first', self.all, 45, nv=False)
        text = study.export(self.root, self.out, True)
        self.assertEqual(text.count('first candidate'), 1)
        with self.assertRaisesRegex(ValueError, 'paired'):
            study.export(self.root, self.out, False)

    def test_base_checkpoints_and_scope(self):
        for name in ('first', 'python', 'lean'):
            self.write('paired_agents/'+name, self.all, 50, base=True)
        text = study.export(self.root, self.out, True)
        self.assertEqual(text.count('Qwen3.5-9B · first candidate'), 2)
        self.assertEqual(text.count('Qwen3.5-9B + Qwen3.5-9B (Python)'), 2)
        self.assertEqual(text.count('Qwen3.5-9B + Goedel-Prover-V3 (Lean)'), 2)
        self.assertIn('With Qwen3.5-9B generating Verilog', text)
        self.assertIn('fine-tuned ChipMATE weights were unavailable', text)
        self.assertNotIn('ChipMATE-V', text)
        self.assertNotIn('ChipMATE-P', text)
        self.assertNotIn('/local/', text + (self.out/'tasks.csv').read_text())

    def test_require_identical_frozen_generation_settings(self):
        for name in ('first', 'python', 'lean'):
            self.write('paired_agents/'+name, self.all, 50)
        path = self.runs/'paired_agents/first/manifest.json'
        path.write_bytes(path.read_bytes()+b' ')
        with self.assertRaisesRegex(ValueError, 'Changed file manifest'):
            study.export(self.root, self.out, True)
        for settings in ({'arm': 'lean'}, {'seed': 0}, {'base': True}):
            self.write('paired_agents/first', self.all, 50, **settings)
            with self.assertRaisesRegex(ValueError, 'arm|settings'):
                study.export(self.root, self.out, True)
        self.assertFalse(self.out.exists())

    def test_refuse_unknown_or_mislabeled_models(self):
        for settings in ({'roles': dict(verilog='Q', python='P', lean='L')},
                         {'checkpoints': {**study.CHECKPOINTS, 'V': ['/local/private', 'a'*40]}}):
            for name in ('python', 'lean'):
                self.write('paired_agents/'+name, self.all, 50, **settings)
            with self.assertRaisesRegex(ValueError, 'roles|checkpoint'):
                study.export(self.root, self.out, True)
        self.assertFalse(self.out.exists())

    def test_discordant_pairs(self):
        a = dict(x='pass', y='pass', z='timeout')
        self.assertEqual(study.paired_test(a, a), (0, 0, 1.0))
        b = dict(x='timeout', y='pass', z='pass')
        self.assertEqual(study.paired_test(a, b), (1, 1, 1.0))
        with self.assertRaises(ValueError):
            study.paired_test(a, dict(z='pass'))

    def test_refuse_unknown_task_or_missing_rows(self):
        for ids in (self.extra[:-1], self.extra[:-1]+['cvdp/unrecognized']):
            self.write('plan_review_more/goedel', ids, 5, nv=False)
            with self.assertRaises(ValueError):
                study.export(self.root, self.out, False)
        self.assertFalse(self.out.exists())

    def test_require_identical_upstream_data(self):
        self.write('paired_agents/python', self.all, 55)
        self.write('paired_agents/lean', self.all, 53, nv=False)
        with self.assertRaisesRegex(ValueError, 'dataset'):
            study.export(self.root, self.out, True)

    def test_require_common_scorer(self):
        for name in ('python', 'lean'):
            self.write('paired_agents/'+name, self.all, 50)
        folder = self.runs/'paired_agents/lean'
        cfg = json.loads((folder/'scoring.json').read_bytes())
        doc = json.loads((folder/'scores.json').read_bytes())
        doc['scoring_sha256'] = save(folder/'scoring.json', dict(cfg, tool='different'))
        save(folder/'scores.json', doc)
        with self.assertRaisesRegex(ValueError, 'scoring settings'):
            study.export(self.root, self.out, True)

    def test_reject_changed_scores_or_unexpected_outcomes(self):
        folder = self.runs/'plan_review_more/goedel'
        path = folder/'scores.json'
        doc = json.loads(path.read_bytes())
        doc['tasks'][self.extra[0]]['chipmate'] = 'pass'
        save(path, doc)
        with self.assertRaisesRegex(ValueError, 'disagree'):
            study.export(self.root, self.out, False)
        (folder/'scores.csv').write_text('stale')
        with self.assertRaisesRegex(ValueError, 'Changed'):
            study.export(self.root, self.out, False)
        for submitted, value in [(False, 'pass'), (True, 'no_submission'), (True, 'input text')]:
            with self.assertRaises(ValueError):
                study.verdict('k', value, submitted, study.FUNCTIONAL)


if __name__ == '__main__':
    unittest.main()
