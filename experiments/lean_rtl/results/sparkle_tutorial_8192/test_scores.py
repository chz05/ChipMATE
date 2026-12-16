"""Synthetic checks for the tutorial scorer. All writing happens under a temporary root."""
import csv
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from results.sparkle_tutorial_8192 import scores


class TutorialScores(unittest.TestCase):
    def setUp(self):
        meta = scores.baseline.load(scores.baseline.HERE / 'manifest.json')
        meta['params']['max_tokens'] = 8192
        meta['tutorial'] = True
        meta['tutorial_sha256'] = hashlib.sha256((scores.LEAN / 'sparkle_tutorial.py').read_bytes()).hexdigest()
        self.meta = meta
        self.rows = []
        for suite, tasks in meta['prompts'].items():
            for task, old in tasks.items():
                tasks[task] = hashlib.sha256(('test' + old).encode()).hexdigest()
                for i in reversed(range(5)):
                    status = ('pass' if suite == 'vev2' else 'invalid_dsl',
                              'timeout', 'timeout', 'generation_limit', 'pass')[i]
                    strict = 'spec_violation' if suite == 'chipbench' and i == 4 else status
                    self.rows.append(dict(suite=suite, task=task, sample=i,
                                          tokens=8192 if i == 3 else 40,
                                          finish='length' if i == 3 else 'stop', header_removed=0,
                                          emitted_rtl=int(status == 'pass' or i == 2),
                                          functional=status, strict=strict))

    def test_order_limits_and_coverage(self):
        def summarize(rows):
            return scores.summarize(rows, self.meta['prompts'])

        result = summarize(self.rows)
        self.assertEqual(result['total']['functional']['pass_at_1'], 156 / 297)
        self.assertEqual(result['total']['functional']['pass_at_5'], 1)
        self.assertEqual(result['chipbench']['strict']['pass_at_5'], 0)
        self.assertEqual(result['total']['rtl'], 156 + 297 * 2)
        for invalid in (self.rows[:-1], self.rows[:-1] + self.rows[:1],
                        [dict(self.rows[0], tokens=8193)] + self.rows[1:],
                        self.rows[:1] + [dict(self.rows[1], tokens=4096)] + self.rows[2:]):
            with self.assertRaises(ValueError):
                summarize(invalid)

    def test_prompt_identity(self):
        scores.validate_manifest(self.meta)
        original = scores.baseline.load(scores.baseline.HERE / 'manifest.json')
        for bad in (original, dict(self.meta, tutorial_sha256='0' * 64),
                    dict(self.meta, params=original['params']), dict(self.meta, prompts=original['prompts'])):
            with self.assertRaises(ValueError):
                scores.validate_manifest(bad)

    def test_write_and_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lean = root / 'experiments/lean_rtl'
            new = lean / 'results' / scores.HERE.name
            new.mkdir(parents=True)
            old = new.parent / 'sparkle'
            shutil.copytree(scores.baseline.HERE, old)
            for name in ('audit_results.py', 'sparkle_tutorial.py'):
                shutil.copy(scores.LEAN / name, lean)
            script = shutil.copy(scores.HERE / 'scores.py', new)
            (new / 'manifest.json').write_text(json.dumps(self.meta))
            for key in scores.MODELS:
                with (new / f'{key}.csv').open('w', newline='') as f:
                    writer = csv.DictWriter(f, fieldnames=scores.FIELDS)
                    writer.writeheader()
                    writer.writerows(self.rows)
            markers = f'{scores.MARKER}\n{scores.MARKER}\n'
            preserved = f'{scores.baseline.MARKER}\nOld table\n{scores.baseline.MARKER}\n'
            top = root / 'README.md'
            top.write_text(preserved + markers)
            (new / 'README.md').write_text(markers)

            def run(option, ok=True):
                proc = subprocess.run([sys.executable, '-BS', script, option], capture_output=True, text=True)
                self.assertEqual(proc.returncode == 0, ok, proc.stderr)

            run('--write')
            run('--check')
            self.assertTrue(top.read_text().startswith(preserved))
            self.assertIn('results/sparkle_tutorial_8192/goedel.csv', top.read_text())
            self.assertIn('52.53%', (new / 'README.md').read_text())
            top.write_text(top.read_text().replace('100.00%', '50.00%'))
            run('--check', ok=False)
            top.write_text(scores.baseline.MARKER + markers + scores.baseline.MARKER)
            run('--write', ok=False)
            top.write_text(preserved + markers)
            shutil.copy(old / 'goedel.csv', new)
            run('--write', ok=False)


if __name__ == '__main__':
    unittest.main()
