"""Synthetic tests of the public aggregate, without reading an experiment archive."""
from contextlib import redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

if __package__:
    from . import scores
else:
    import scores


def encode(rows, fields=scores.FIELDS):
    buf = StringIO()
    out = csv.DictWriter(buf, fieldnames=fields)
    out.writeheader()
    out.writerows(rows)
    return buf.getvalue().encode()


class TestScores(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(task=f'Prob{i:03}_synthetic', arm=arm, verdict='mismatch',
                          proof='0', method='', changed='0', route='', typed='0', action='')
                     for i in range(1, 157) for arm in scores.ARMS]
        self.a, self.b = [{r['arm']: r for r in self.rows if r['task'] == name}
                          for name in ('Prob001_synthetic', 'Prob002_synthetic')]

    def test_disagreement_and_separate_branches(self):
        self.a['vp'].update(changed='1', verdict='pass')
        self.a['g_select'].update(changed='1')
        self.a['g_repair'].update(changed='1', verdict='pass', typed='1', proof='1',
                                  method='agent', route='livehd')
        self.a['g_import'].update(verdict='pass', typed='1', proof='1',
                                  method='agent', route='livehd')
        self.a['g_trace'].update(verdict='pass')
        for arm in ('i_select', 'i_repair', 'i_import', 'i_trace'):
            self.a[arm].update(verdict='pass')
        self.b['g_repair'].update(typed='1', proof='1', method='kernel', route='sparkle_step')
        self.b['i_import'].update(typed='1', proof='1', method='solver', route='livehd_step')
        report = scores.summarize(encode(reversed(self.rows)))
        groups = report['arms']
        self.assertEqual(groups['vp']['gained'], 1)
        self.assertEqual(groups['g_select']['lost'], 1)
        self.assertEqual(groups['i_select']['gained'], 0)
        self.assertEqual(groups['i_import']['by_method'], {'solver': 1})
        g = groups['g_repair']
        self.assertEqual([g[k] for k in ('tasks', 'passed', 'proved', 'both', 'proved_unpassed',
                                        'typed', 'changed', 'gained', 'lost')],
                         [156, 1, 2, 1, 1, 2, 1, 1, 0])
        self.assertEqual(g['by_route'], {'livehd': 1, 'sparkle_step': 1})
        self.assertEqual(g['by_method'], {'agent': 1, 'kernel': 1})
        table = scores.markdown(report)
        self.assertIn('| first | 0.00% | n/a | n/a |', table)
        self.assertIn('| vp | 0.64% | n/a | n/a |', table)
        self.assertIn('| g_repair | 0.64% | 1.28% | 0.64% |', table)

    def test_no_submission_remains_in_denominator(self):
        for row in self.rows:
            row.update(verdict='no_submission')
        self.a['i_import'].update(verdict='pass', changed='1')
        self.a['i_trace'].update(verdict='pass')
        report = scores.summarize(encode(self.rows))
        arm = report['arms']['i_import']
        self.assertEqual(arm['outcomes'], {'no_submission': 155, 'pass': 1})
        self.assertEqual((arm['tasks'], arm['gained']), (156, 1))
        self.b['i_import'].update(changed='1')
        with self.assertRaises(ValueError):
            scores.summarize(encode(self.rows))

    def test_inventory(self):
        for raw in (encode(self.rows[:-1]), encode(self.rows + self.rows[:1]),
                    encode(self.rows).replace(b'Prob002_', b'Prob001_also_'),
                    encode(self.rows).replace(b'Prob002_', b'Prob002_alt_', 1),
                    encode(self.rows, scores.FIELDS[::-1])):
            with self.assertRaises(ValueError):
                scores.summarize(raw)

    def test_invalid_record(self):
        for arm, fields in [('first', dict(changed='1')), ('vp', dict(typed='1')),
                            ('g_select', dict(verdict='pass')), ('i_select', dict(proof='1')),
                            ('g_repair', dict(route='livehd')), ('g_import', dict(method='solver')),
                            ('g_import', dict(changed='2')), ('i_repair', dict(verdict='error')),
                            ('i_import', dict(typed='1', proof='1', method='agent',
                                              route='sparkle', verdict='no_submission', changed='1'))]:
            row = self.a[arm]
            original = row.copy()
            row.update(fields)
            with self.subTest(arm=arm, fields=fields), self.assertRaises(ValueError):
                scores.summarize(encode(self.rows))
            row.update(original)

    def test_archive_check_catches_changes_even_with_equal_totals(self):
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(StringIO()):
            root = Path(directory)
            raw = encode(self.rows)
            (root / 'tasks.csv').write_bytes(raw)
            scores.main([], root)
            path = root / 'summary.json'
            self.assertFalse(path.exists())
            scores.main(['--write'], root)
            scores.main(['--check'], root)
            self.assertEqual(json.loads(path.read_bytes()), scores.summarize(raw))
            self.a['vp']['action'] = 'different, still opaque'
            (root / 'tasks.csv').write_bytes(encode(self.rows))
            with self.assertRaises(ValueError):
                scores.main(['--check'], root)


if __name__ == '__main__':
    unittest.main()
