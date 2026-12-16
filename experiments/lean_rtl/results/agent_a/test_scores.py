"""Offline regression tests using the existing tutorial records and synthetic repairs."""
from contextlib import redirect_stdout
import csv
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from results.agent_a import scores


def attempts(control):
    return [dict(row, suite=suite, task=task, prompt_tokens=1000)
            for (suite, task), trace in control.items() for row in trace]


class TestScores(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.control = scores.control('goedel')
        cls.rows = attempts(cls.control)

    def test_rounds_and_denominators(self):
        result = scores.analyze(reversed(self.rows), self.control)
        self.assertEqual(result['total']['tasks'], 297)
        self.assertEqual(result['total']['gained'], [])
        self.assertEqual(result['total']['lost'], [])
        self.assertEqual(result['total']['no_feedback'], result['total']['agent_a'])
        self.assertEqual(result['total']['agent_a'][-1]['functional_rate'], 79 / 297)
        self.assertEqual(result['total']['agent_a'][-1]['strict_rate'], 78 / 297)
        rounds = result['vev2']['agent_a']
        self.assertEqual([x['new_calls'] for x in rounds], [156, 52, 31, 22, 18])
        self.assertEqual([x['passed'] for x in rounds], [54, 60, 63, 63, 63])
        self.assertEqual([x['rtl'] for x in rounds], [104, 125, 134, 138, 139])
        self.assertEqual(rounds[-1]['output_tokens'], 176802)
        self.assertEqual(rounds[-1]['functional_rate'], 63 / 156)
        for i, total in enumerate(result['total']['agent_a']):
            for field in ('total_calls', 'new_calls', 'output_tokens', 'rtl', 'passed', 'strict_passed'):
                self.assertEqual(total[field], sum(result[s]['agent_a'][i][field] for s in scores.SIZES))

    def test_first_rtl_stops_even_on_mismatch(self):
        key = next(k for k, trace in self.control.items() if len(trace) == 2 and trace[1]['verdict'] == 'pass')
        last = next(r for r in self.rows if (r['suite'], r['task']) == key and r['round'] == 2)
        modified = [dict(r, verdict='mismatch', strict='mismatch') if r is last else r for r in self.rows]
        result = scores.analyze(modified, self.control)
        self.assertEqual(result['total']['lost'], ['/'.join(key)])
        self.assertEqual(result['total']['agent_a'][-1]['passed'], 78)
        with self.assertRaisesRegex(ValueError, 'after first RTL'):
            scores.analyze(modified + [dict(last, round=3)], self.control)

    def test_coverage_and_identity(self):
        initial = next(r for r in self.rows if r['round'] == 1 and r['verdict'] == 'pass')
        failed = next(r for r in self.rows if r['round'] == 1 and r['stage'] != 'rtl')
        other = next(r for r in self.rows if r['suite'] == 'chipbench' and r['strict'] == 'spec_violation')
        full = next(k for k, trace in self.control.items() if len(trace) == 5)
        final = next(r for r in self.rows if (r['suite'], r['task']) == full and r['round'] == 5)
        for row, changes in [
                (initial, dict(verdict='mismatch', strict='mismatch')),
                (initial, dict(tokens=initial['tokens'] + 1)),
                (initial, dict(strict='spec_violation')),
                (initial, dict(suite='extra')),
                (failed, dict(stage='invalid_stage')),
                (failed, dict(verdict='pass', strict='pass')),
                (failed, dict(prompt_tokens=24577)),
                (other, dict(strict='mismatch')),
                (final, dict(round=6)),
                (final, dict(stage='generation_limit', verdict='', strict='', tokens=4096)),
                (final, dict(tokens=8193))]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                scores.analyze([dict(row, **changes) if r is row else r for r in self.rows], self.control)
        for bad in (self.rows + [initial], [r for r in self.rows if r is not initial],
                    [r for r in self.rows if r is not final]):
            with self.assertRaises(ValueError):
                scores.analyze(bad, self.control)

    def test_offline_write_and_check(self):
        def run(option):
            with patch.object(sys, 'argv', ['scores.py', option]), redirect_stdout(io.StringIO()):
                scores.main()

        with tempfile.TemporaryDirectory() as tmp, patch.object(scores, 'HERE', Path(tmp)), \
                patch.object(scores, 'TOP', Path(tmp) / 'top.md'):
            files = {}
            for model in scores.MODELS:
                path = scores.HERE / f'{model}.csv'
                with path.open('w', encoding='utf-8', newline='') as stream:
                    writer = csv.DictWriter(stream, fieldnames=scores.FIELDS, lineterminator='\r\n')
                    writer.writeheader()
                    writer.writerows(attempts(scores.control(model)))
                files[model] = scores.digest(path)
            (scores.HERE / 'manifest.json').write_text(json.dumps(dict(csv_sha256=files)))
            readme = scores.HERE / 'README.md'
            readme.write_text(f'Before\n{scores.MARKER}\n{scores.MARKER}\nAfter\n')
            scores.TOP.write_text(readme.read_text())
            run('--write')
            run('--check')
            self.assertEqual(scores.TOP.read_text().count('%'), 4 * 5)
            self.assertIn('experiments/lean_rtl/results/agent_a/goedel.csv', scores.TOP.read_text())
            before, body, after = readme.read_text().split(scores.MARKER)
            self.assertEqual((before, after), ('Before\n', '\nAfter\n'))
            self.assertEqual(body.count('%'), 4 * 3 * 5)
            self.assertIn('[Goedel-Prover-V3 BF16](goedel.csv)', body)
            readme.write_text(readme.read_text().replace('34.62%', '0.00%'))
            with self.assertRaisesRegex(ValueError, 'table'):
                run('--check')
            run('--write')
            (scores.HERE / 'summary.json').write_text('{}')
            with self.assertRaisesRegex(ValueError, 'summary'):
                run('--check')
            readme.write_text(scores.MARKER)
            with self.assertRaisesRegex(ValueError, 'markers'):
                run('--write')
            with (scores.HERE / 'goedel.csv').open('a') as stream:
                stream.write('unexpected\n')
            with self.assertRaisesRegex(ValueError, 'hashes'):
                run('--write')


if __name__ == '__main__':
    unittest.main()
