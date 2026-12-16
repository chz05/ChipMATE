"""Synthetic accounting checks, independent of any benchmark scores."""
import unittest
import proof_more_report as report


def data():
    rows=[]
    for suite,n in report.SIZES.items():
        for index in range(n):
            r = dict.fromkeys(['reset_override','fixed_trace','contract','proved','counterexample',
                               'unknown','unchecked','feedback_turns','witnesses','changed',
                               'accepted','witness_replay_errors','L','L_length','Q','Q_length'],0)
            r.update(task=f'{suite}/{index}',historical='pass',control='pass',proof='pass',
                     contract_calls=1,control_turns=1,proof_turns=1,mode='two_cycles',formalization='usable')
            rows.append(r)
    return rows


class TestMoreReport(unittest.TestCase):
    def test_same_rate_different_tasks(self):
        rows=data()
        rows[0].update(control='timeout',proof_turns=3,feedback_turns=1,changed=1)
        rows[1].update(proof='mismatch',accepted=1)
        s=report.summarize(rows)
        both=s['combined']
        self.assertEqual(both['tasks'],141)
        self.assertEqual(both['passed'],dict(historical=141,control=140,proof=140))
        self.assertEqual(both['gained'],[rows[0]['task']])
        self.assertEqual(both['lost'],[rows[1]['task']])
        self.assertEqual(both['accepted_but_failed'],[rows[1]['task']])
        self.assertEqual(both['logical_calls'],dict(control=141*6,proof=141*7+12))
        self.assertEqual(both['task_counts']['changed_and_feedback'],1)

    def test_missing_and_duplicate(self):
        rows=data()
        with self.assertRaises(ValueError):
            report.summarize(rows[:-1])
        rows[-1]=rows[-2]
        with self.assertRaises(ValueError):
            report.summarize(rows)


if __name__=='__main__':
    unittest.main()
