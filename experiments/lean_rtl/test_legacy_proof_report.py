"""Synthetic checks, no model or benchmark access."""
import unittest
from unittest.mock import patch

import legacy_proof_report as report


def record():
    return dict(action='repaired',blind='confirmed',witness={'rtl':[{'q':1}]},contract='hash',
                decision=dict(status='counterexample',domain='full',size=16),
                evidence='witness',attempts=[dict(status='accepted',rtl='a',source=['new',0])],
                designs=dict(proof='a',baseline='b'))


class ReportTest(unittest.TestCase):
    def test_evidence(self):
        row = report.evidence(record(),True)
        self.assertEqual(row['rtl_disagreement'],1)
        self.assertEqual(row['decision'],'counterexample')
        self.assertNotIn('witness',row)
        self.assertEqual(row['undefined_output'],0)
        missing = record() | dict(witness=dict(rtl=[{'q':None}]))
        self.assertEqual(report.evidence(missing,True)['undefined_output'],1)
        for changes in (dict(blind='disagrees'),dict(witness=None),dict(attempts=[]),
                        dict(designs=dict(proof='c')),dict(action='archived')):
            with self.assertRaises(ValueError):
                report.evidence(record()|changes,True)
        with self.assertRaises(ValueError):
            report.evidence(record(),False)

    def test_no_reference(self):
        row = report.evidence(dict(action='no_reference',blind=None,witness=None,
                              contract=None,decision=None,evidence=None,attempts=[]),False)
        self.assertEqual(row['decision'],'not_checked')
        self.assertEqual(row['domain_size'],0)

    @patch.object(report,'SIZES',dict(a=2,b=1))
    def test_paired_rates(self):
        base = dict(task='a/1',baseline='mismatch',historical='mismatch',proof='pass',mode='two_cycles',
                    original_pairs=3,formalization='usable',L=2,Q=4,L_length=0,Q_length=0,repair_calls=3,
                    **report.evidence(record(),True))
        lost = base|dict(task='a/2',baseline='pass',proof='timeout')
        blank = base|dict(task='b/1',baseline='no_submission',proof='no_submission',changed=0)
        rows = [base,lost,blank]
        summary = report.summarize(rows)
        self.assertEqual(summary['combined']['pass_rate'],dict(proof=1/3,baseline=1/3))
        self.assertEqual(summary['a']['gained'],['a/1'])
        self.assertEqual(summary['a']['lost'],['a/2'])
        self.assertEqual(summary['combined']['baseline_calls'],18)
        for malformed in (rows[:-1],rows+[base],[base,lost,blank|dict(proof='pass')]):
            with self.assertRaises(ValueError):
                report.summarize(malformed)


if __name__=='__main__':
    unittest.main()
