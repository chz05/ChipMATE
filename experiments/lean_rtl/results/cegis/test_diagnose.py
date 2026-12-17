"""Regression tests for separating the submitted design, alternate candidates and repairs."""
import unittest
from collections import Counter
from unittest.mock import patch

import diagnose as d


class DiagnosticTests(unittest.TestCase):
    def test_public_archive(self):
        rows, probes = d.join()
        d.crosscheck(rows, probes)
        source = d.DOC.read_text(encoding='utf-8')
        self.assertEqual(d.render(source), source)
        self.assertEqual(sum(int(r['final_proved']) for r in rows), 111)
        self.assertEqual(sum(int(r['final_proved']) for r in rows if r['final']=='pass'), 109)

    def test_candidate_identity(self):
        m = d.read('full.csv')
        p = d.read('../lean_upgrade/tasks.csv')
        k = 'vev2/Prob062_bugs_mux2'
        self.assertEqual(d.outcome(m[k], p[k]), 'B3')
        with self.assertRaises(ValueError):
            d.outcome(m[k], dict(p[k], witness='1'))

    def test_fallback_does_not_get_proof_credit(self):
        rows, _ = d.join()
        vetoed = [r for r in rows if r['stage'] == 'VETO']
        self.assertEqual(len(vetoed), 2)
        self.assertTrue(all(r['outcome']=='A4' and r['final_proved']=='0' for r in vetoed))

    def test_secondary_counts_deduplicated(self):
        r = dict(primary='F4.3', stage='F4.5', secondary='F4.1,F5.4', final='mismatch')
        table = d.frequencies([r], False)
        f4 = next(line for line in table.splitlines() if line.startswith('| F4 |'))
        self.assertEqual(f4.count('1（100.00%）'), 5)

    def test_wrong_artifact_rejected(self):
        orig = d.read
        for col, bad in [('edits', '1'), ('outcome', 'A1'), ('final_proved','0'),
                         ('primary', 'F0'), ('final','mismatch')]:
            def altered(path):
                data = orig(path)
                if path == 'diagnostics.csv':
                    data['vev2/Prob069_truthtable1'][col] = bad
                return data
            with self.subTest(column=col), patch.object(d, 'read', altered):
                with self.assertRaises(ValueError):
                    d.join()

    def test_stages_do_not_replace_design_causes(self):
        rows, _ = d.join()
        b2 = [r for r in rows if r['outcome'] == 'B2']
        self.assertEqual(Counter(r['stage'].split('.')[0] for r in b2),
                         {'F6':29, 'F3':5, 'F4':3, 'F7':1, 'U':1})
        self.assertFalse(any(r['primary'].startswith('F6.') for r in b2))


if __name__ == '__main__':
    unittest.main()
