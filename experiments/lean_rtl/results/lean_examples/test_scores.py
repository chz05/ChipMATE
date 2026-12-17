"""Synthetic archive fixtures with no access to benchmark questions or scores."""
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


class Report(unittest.TestCase):
    def setUp(self):
        self.rows = []
        for suite, count in scores.SIZES.items():
            for j in range(count):
                row = dict.fromkeys(scores.FIELDS, '0')
                row.update(task=f'{suite}/synthetic_{j}', clocked=str(int(suite!='cvdp' or j<46)))
                self.rows.append(row)
        self.a, self.b, self.c = self.rows[:3]
        self.x, self.y = self.rows[-1], self.rows[-33]

    def test_deltas_and_denominators(self):
        self.a.update(B='1', C='1', changed_B='1', changed_C='1',
                      spec_B='1', proof_B='1', spec_C='1', bounded_C='1')
        self.b.update(baseline='1', A='1', changed_B='1', changed_C='1',
                      original='1', spec_A='1', agreement_A='1', proof_A='1')
        self.c.update(A_first='1', original_first='1', C_first='1')
        self.x.update(B='1', C='1', changed_B='1', changed_C='1',
                      spec_B='1', spec_C='1', agreement_B='1', agreement_C='1')
        self.y.update(C='1', changed_C='1', spec_C='1', proof_C='1')
        report = scores.summarize(iter(self.rows))
        s = report['combined']
        self.assertEqual(s['tasks'], 297)
        self.assertEqual(s['native'], dict(baseline=1, original=1, A=1, B=2, C=3))
        self.assertEqual(s['first'], dict(baseline=0, original=1, A=1, B=0, C=1))
        self.assertEqual(s['pairs']['B_vs_A'], dict(gained=2, lost=1))
        self.assertEqual(s['pairs']['C_vs_B'], dict(gained=1, lost=0))
        self.assertEqual(s['pairs']['C_vs_baseline'], dict(gained=3, lost=1))
        self.assertEqual(s['pairs_first']['B_vs_A'], dict(gained=0, lost=1))
        self.assertEqual(s['pairs_first']['C_vs_B'], dict(gained=1, lost=0))
        self.assertEqual(s['diagnostics']['C'],dict(spec=3, agreement=1, proof=1,
                         proof_and_pass=1, bounded=1, bounded_and_pass=1, changed=4))
        self.assertEqual(report['other141']['native']['C'],2)
        self.assertEqual(report['clocked109']['native']['C'],1)
        self.assertEqual(report['clocked109']['tasks'],109)
        self.assertEqual(report['cvdp']['clocked'],46)
        self.assertEqual(report['vev2']['diagnostics']['A']['bounded'],0)
        self.assertIn('1.01%',scores.markdown(report))

    def test_full_or_bounded_does_not_imply_pass(self):
        self.a.update(spec_A='1', proof_A='1', spec_C='1', bounded_C='1')
        d = scores.summarize(self.rows)['combined']['diagnostics']
        self.assertEqual(d['A']['proof'],1)
        self.assertEqual(d['A']['proof_and_pass'],0)
        self.assertEqual(d['C']['bounded_and_pass'],0)

    def test_unclocked_reuse(self):
        for delta in [dict(C='1',changed_C='1'),dict(C_first='1'),dict(spec_B='1'),
                      dict(spec_B='1',spec_C='1',proof_C='1'),dict(changed_B='1'),
                      dict(spec_B='1',spec_C='1',bounded_C='1')]:
            with self.subTest(delta=delta), self.assertRaises(ValueError):
                scores.validated(self.x|delta)

    def test_validation(self):
        for delta in [dict(proof_A='1'),dict(agreement_B='1'),dict(bounded_C='1'),
                      dict(spec_C='1',proof_C='1',bounded_C='1'),dict(changed_A='2'),
                      dict(A='1'),dict(B_first=0),dict(task='unknown/name'),
                      dict(extra='1'),dict(C=' 1')]:
            with self.subTest(delta=delta), self.assertRaises(ValueError):
                scores.validated(self.a|delta)

    def test_identity_and_counts(self):
        for rows in [self.rows[:-1],self.rows+[self.a],self.rows[:-1]+[self.rows[-2]],
                     self.rows[:-1]+[self.x|{'clocked':'1'}]]:
            with self.assertRaises(ValueError):
                scores.summarize(rows)

    def test_public_roundtrip(self):
        with TemporaryDirectory() as path, redirect_stdout(StringIO()):
            root=Path(path)
            data = root/'tasks.csv'
            with data.open('w',encoding='utf-8',newline='') as f:
                w=csv.DictWriter(f,fieldnames=scores.FIELDS)
                w.writeheader()
                w.writerows(self.rows)
            digest=sha256(data.read_bytes()).hexdigest()
            (root/'manifest.json').write_text(json.dumps(dict(csv_sha256=digest)))
            scores.main(['--write'],root)
            scores.main(['--check'],root)
            summary=root/'summary.json'
            self.assertEqual(json.loads(summary.read_text())['csv_sha256'],digest)
            summary.write_text('{}')
            with self.assertRaisesRegex(ValueError,'summary'):
                scores.main(['--check'],root)
            data.write_bytes(data.read_bytes()+b'\n')
            with self.assertRaisesRegex(ValueError,'digest'):
                scores.main(['--write'],root)


if __name__=='__main__':
    unittest.main()
