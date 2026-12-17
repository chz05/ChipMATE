"""Public summary tests using synthetic CEGIS transitions."""
import csv
from io import StringIO
import unittest
from unittest.mock import patch

if __package__:
    from . import scores
else:
    import scores


def fixture():
    row = dict.fromkeys(scores.COUNTS,'0')
    row.update(task='toy/x',baseline='mismatch',final='pass',reason='accepted',
               attempts='1',specs='2',agreement_first='0.25',agreement_last='0.5',
               statuses='counterexample|counterexample;proved|proved',first_partner='spec',
               counterexamples='1',last_witness='none',all_prior_pass_cex='0',
               max_tokens='8192',longest_output='0')
    return row


class Summary(unittest.TestCase):
    def test_count_paired_transitions(self):
        gained = fixture()
        lost = dict(gained,baseline='pass',final='timeout')
        failed = dict(gained,reason='budget',final='mismatch',counterexamples='2',
                      statuses='counterexample|proved;unknown|counterexample',
                      all_prior_pass_cex='1',novel='1',last_witness='novel')
        for row in (gained,lost,failed):
            scores.validate(row)
        result = scores.aggregate([gained,lost,failed])
        self.assertEqual(result['gained'],1)
        self.assertEqual(result['lost'],1)
        self.assertEqual(result['all_prior_pass_cex'],1)
        self.assertEqual(result['failed_verdicts'],{'timeout':1,'mismatch':1})

    def test_accepted_edits_by_cutoff(self):
        rows = [dict(fixture(),attempts='3'), dict(fixture(),attempts='5'),
                dict(fixture(),baseline='pass',final='timeout',attempts='10'),
                dict(fixture(),attempts='10',final='mismatch',reason='budget')]
        result = scores.aggregate(rows,(3,5,10))['prefixes']
        self.assertEqual([r['final_rate'] for r in result.values()],[.5,.75,.5])
        self.assertEqual([r['gained'] for r in result.values()],[1,2,2])
        self.assertEqual([r['lost'] for r in result.values()],[0,0,1])
        self.assertEqual([r['attempts'] for r in result.values()],[12,18,28])

    def test_reject_false_acceptance(self):
        for field,value in [('agreement_last','0.1'),('statuses','counterexample|unknown;bounded|proved'),
                            ('all_prior_pass_cex','1'),('reason','regression'),('conflicts','2')]:
            with self.assertRaises(ValueError):
                scores.validate(dict(fixture(),**{field:value}))

    def test_zero_edits(self):
        row = dict(fixture(),reason='inconclusive',attempts='0',counterexamples='0',
                   final='mismatch',statuses='unsupported|bounded',first_partner='none',
                   all_prior_pass_cex='',agreement_first='',agreement_last='')
        scores.validate(row)
        self.assertEqual(scores.aggregate([row])['prior_replay_observed'],0)

    def test_digest_and_baseline(self):
        def encode(row):
            out = StringIO(newline='')
            writer = csv.DictWriter(out,fieldnames=scores.FIELDS)
            writer.writeheader()
            writer.writerow(row)
            return out.getvalue().encode()
        files = dict.fromkeys(['pilot.csv','full.csv'],encode(fixture()))
        manifest = {'sha256':{k:scores.digest(v) for k,v in files.items()}}
        manifest['inputs'] = {arm:dict(max_tokens=8192,max_edits=max(budgets))
                              for arm,budgets in scores.BUDGETS.items()}
        with patch.object(scores,'SIZES',{'toy':1}):
            self.assertEqual(scores.report(manifest,files)['pilot']['all']['gained'],1)
            files['full.csv'] = encode(dict(fixture(),baseline='pass'))
            with self.assertRaises(ValueError):
                scores.report(manifest,files)
            manifest['sha256']['full.csv'] = scores.digest(files['full.csv'])
            with self.assertRaises(ValueError):
                scores.report(manifest,files)


if __name__ == '__main__':
    unittest.main()
