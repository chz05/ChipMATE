"""Archive invariants on synthetic inputs only. No calls to agents or scorers."""
import unittest
from unittest.mock import patch

from results.specfirst import scores


class PublicArchive(unittest.TestCase):
    def setUp(self):
        self.rows = []
        self.old = {}
        for suite, size in scores.SIZES.items():
            for i in range(size):
                task = f'{suite}/case{i}'
                self.old[task] = dict(baseline='mismatch', witness='mismatch')
                self.rows.append(dict(task=task, baseline='mismatch', previous='mismatch',
                                      final='mismatch', initial='missing', gate='missing',
                                      spec_calls='0', attempts='0', replaced='0',
                                      proofs='', reason='spec_gate'))
        fixture = patch.object(scores, 'previous', return_value=self.old)
        fixture.start()
        self.addCleanup(fixture.stop)

    def test_resolved_and_fallback(self):
        row = self.rows[0]
        row.update(initial='conflict', gate='proved', reason='accepted', replaced='1',
                   spec_calls='2', attempts='1', proofs='induction', final='pass')
        retained = self.rows[-1]
        self.old[retained['task']]['witness'] = retained['previous'] = 'pass'
        stats = scores.analyze(self.rows)
        all_rows = stats['all']
        self.assertEqual(all_rows['conflicts_resolved'], [row['task']])
        self.assertEqual(all_rows['final']['gained'], [row['task']])
        self.assertEqual(all_rows['vs_previous']['lost'], [retained['task']])
        self.assertEqual(all_rows['final']['rate'], 1/297)
        self.assertEqual(all_rows['replaced'], 1)
        self.assertEqual(stats['vev2']['attempts'], 1)
        self.assertIn('0.34%', scores.table(stats))

    def test_reject_malformed(self):
        for changes in (dict(gate='unknown', attempts='1'), dict(final='pass'),
                        dict(reason='private text'), dict(task=self.rows[1]['task']),
                        dict(proofs='direct'), dict(gate='proved', reason='accepted', replaced='1'),
                        dict(previous='timeout'), dict(spec_calls='123s')):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                scores.analyze([self.rows[0] | changes, *self.rows[1:]])


if __name__ == '__main__':
    unittest.main()
