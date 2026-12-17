"""Synthetic task records only. These tests never read a benchmark archive."""
from contextlib import redirect_stdout
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

if __package__:
    from . import scores
else:
    import scores


class SelectionReport(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(task=f'{s}/Prob{i:03}_synthetic', vp='0', lean='0',
                          native='0', native_lean='0', outcomes='mismatch|mismatch|mismatch',
                          kind='agreement', full='no_spec|no_spec|no_spec',
                          abi='unknown|unknown|unknown', reset='unknown|unknown|unknown',
                          reason='unchanged', reason_native='unchanged')
                     for s, n in scores.SIZES.items() for i in range(1, n+1)]
        self.a, self.b, self.c = self.rows[:3]
        self.x = self.rows[-1]

    def test_indeterminate_ceiling_is_explicit(self):
        self.x.update(outcomes='mismatch|compiler_crash|compile_fail')
        summary=scores.summarize(self.rows)['primary']['cvdp']
        self.assertEqual(summary['oracle_ungraded'],1)
        self.assertEqual(summary['missing_correct'],77)
        self.x.update(vp='1',lean='1')
        with self.assertRaises(ValueError):
            scores.summarize(self.rows)

    def test_switches_and_oracle(self):
        self.a.update(lean='1', reason='full', outcomes='mismatch|pass|pass',
                      full='counterexample|proved|untranslated', abi='proved|proved|unknown')
        self.b.update(lean='2', reason='abi', outcomes='pass|pass|mismatch',
                      abi='refuted|unknown|proved')
        self.c.update(outcomes='mismatch|pass|mismatch', full='proved|unknown|proved')
        self.x.update(native='4', native_lean='5', reason_native='reset',
                      outcomes='timeout|mismatch|compile_fail|mismatch|timeout|pass',
                      abi='|'.join(['proved']*6), reset='unknown|unknown|unknown|unknown|refuted|proved',
                      full='unknown|unsupported|no_spec|unknown|untranslated|proved')
        report = scores.summarize(self.rows)
        primary = report['primary']['combined']
        self.assertEqual(primary['tasks'], 297)
        self.assertEqual(primary['baseline'], 1)
        self.assertEqual(primary['overlay'], 1)
        self.assertEqual(primary['oracle'], 3)
        self.assertEqual(primary['gained'], 1)
        self.assertEqual(primary['lost'], 1)
        self.assertEqual(primary['changed'], 2)
        self.assertEqual(primary['missing_correct'], 294)
        self.assertEqual(primary['selection_misses'], 2)
        self.assertEqual(primary['overlay_misses'], 2)
        self.assertEqual(primary['changes_by_reason'], dict(abi=1, full=1, reset=0))
        self.assertEqual(primary['miss_full_status']['proved'], 1)
        self.assertEqual(primary['miss_full_status']['counterexample'], 1)
        self.assertEqual(primary['misses_with_proved_alternative'], 2)
        self.assertEqual(primary['misses_with_proved_passing_alternative'], 1)
        self.assertEqual(primary['full_coverage']['baseline'], dict(tasks=297, proved=1, official_pass=0))
        self.assertEqual(primary['full_coverage']['overlay'], dict(tasks=297, proved=2, official_pass=1))
        self.assertEqual(primary['full_coverage']['any'], dict(tasks=297, proved=2, official_pass=1))
        self.assertEqual(report['native']['combined']['oracle'], 4)
        other = report['native']['other141']
        self.assertEqual(other['tasks'], 141)
        self.assertEqual(other['changes_by_reason']['reset'], 1)
        self.assertEqual(other['gained'], 1)
        self.assertEqual(other['miss_full_status']['untranslated'], 1)
        self.assertEqual(report['primary']['other141']['misses_with_proved_alternative'], 0)
        self.assertIn('| First three | All suites | 0.34% | 0.34% | 1.01% | 0.67% | 0.34% |',
                      scores.markdown(report))

    def test_nine_candidates_and_no_submission(self):
        self.a.update(native='8', native_lean='8', kind='new_rule')
        for k in ('abi','reset','outcomes','full'):
            self.a[k] = '|'.join([self.a[k]]*3)
        self.a['outcomes'] = '|'.join(['no_submission']*8+['pass'])
        report = scores.summarize(self.rows)
        self.assertEqual(report['native']['combined']['overlay'], 1)
        self.assertEqual(report['primary']['combined']['oracle'], 0)
        self.assertEqual(report['primary']['combined']['missing_correct'], 297)

    def test_strict_task_set(self):
        for invalid in (self.rows[:-1], self.rows + [self.a], [self.b] + self.rows[1:]):
            with self.assertRaises(ValueError):
                scores.summarize(invalid)
        self.a.update(task='vev2/Prob002_other')
        with self.assertRaises(ValueError):
            scores.summarize(self.rows)

    def test_invalid_row_or_switch(self):
        cases = [
            dict(lean='1'), dict(reason='abi'), dict(vp='3'), dict(native_lean='-1'),
            dict(native='true'), dict(lean=0), dict(kind='unsafe string'),
            dict(outcomes='pass|timeout|pass'), dict(full='unknown|proved'),
            dict(reset='unknown|no_spec|refuted'), dict(abi='unknown|verified|unknown'),
            dict(lean='1',reason='full',full='unknown|proved|no_spec'),
            dict(lean='2',reason='abi',abi='refuted|proved|unknown'),
            dict(lean='2',reason='reset',reset='unknown|unknown|proved'),
            dict(lean='1',reason='full',full='counterexample|proved|unknown',kind='single',
                 abi='proved|proved|unknown'),
            dict(lean='2',reason='abi',abi='refuted|proved|proved',reset='unknown|unknown|refuted'),
            dict(lean='2',reason='reset',reset='refuted|unknown|proved'),
            dict(outcomes='no_submission|pass|pass',full='proved|unknown|unknown'),
            dict(native_lean='1',reason_native='not_known'),
        ]
        for fields in cases:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                scores.summarize([dict(self.a, **fields)] + self.rows[1:])

    def test_csv_digest_and_check(self):
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            root = Path(tmp)
            path = root/'tasks.csv'
            with path.open('w', newline='') as dst:
                writer = csv.DictWriter(dst, fieldnames=scores.FIELDS)
                writer.writeheader()
                writer.writerows(self.rows)
            digest = sha256(path.read_bytes()).hexdigest()
            (root/'manifest.json').write_text(json.dumps(dict(csv_sha256=digest)))
            scores.main(['--write'], root)
            scores.main(['--check'], root)
            self.assertEqual(json.loads((root/'summary.json').read_text())['csv_sha256'], digest)
            (root/'summary.json').write_text('{}')
            with self.assertRaisesRegex(ValueError, 'summary'):
                scores.main(['--check'], root)
            path.write_bytes(path.read_bytes()+b'\n')
            with self.assertRaisesRegex(ValueError, 'digest'):
                scores.main(['--write'], root)


if __name__ == '__main__':
    unittest.main()
