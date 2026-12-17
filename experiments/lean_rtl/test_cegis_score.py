"""Synthetic decisions only. No model, benchmark or simulator calls."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cegis_score as grader


class Scoring(unittest.TestCase):
    def test_cached_design_joint_identity_and_missing_submission(self):
        controls = {
            'vev2/A': dict(pool=['a','b'], native=0),
            'vev2/B': dict(pool=['c'], native=0),
            'vev2/C': dict(pool=[None], native=0),
        }
        cache = {('vev2/A','a'):'mismatch', ('vev2/A','b'):'pass',
                 ('vev2/B','c'):'pass', ('vev2/C',None):'no_submission'}
        selected = {'vev2/A':'b', 'vev2/B':'b', 'vev2/C':None}
        with patch.object(grader.archive,'outcome_table',return_value=(controls,cache)):
            rows,jobs = grader.plan({},controls,selected,{'vev2/A':b'a','vev2/B':b'b'})
        self.assertEqual(jobs, {'vev2/B':b'b'})
        self.assertEqual(rows['vev2/A']['final'], 'pass')
        self.assertEqual(rows['vev2/C']['final'], 'no_submission')

    def test_paired_rates(self):
        rows = {s+'/test':dict(baseline='mismatch', final='pass')
                for s in grader.score.study.SIZES}
        rows['vev2/test'].update(baseline='pass', final='timeout')
        rows['rtllm/test'].update(baseline='no_submission', final='no_submission')
        summary = grader.summarize(rows)
        self.assertEqual(summary['all'],dict(n=4,baseline=1,final=2,baseline_rate=.25,
                                            final_rate=.50,gained=2,lost=1))
        self.assertEqual(summary['rtllm']['final_rate'],0)

    def test_unchanged_selection_and_reject_tampering(self):
        doc = b'module demo; endmodule'
        h = grader.score.ve.digest(doc)
        k = 'vev2/unit'
        fake = {k:dict(pool=[h],native=0)}
        freeze = dict(manifest={},tasks={k:dict(original=h,selected=h,reason='budget')},
                      selected={k:h})
        with TemporaryDirectory() as tmp, patch.object(grader.pair,'public',return_value={k:{}}), \
                patch.object(grader.base,'verify',return_value=fake), \
                patch.object(grader.score.study,'SIZES',{'vev2':1}):
            root = Path(tmp)
            (root/'frozen.json').write_text(json.dumps(freeze))
            (root/'manifest.json').write_text('{}')
            file = root/'repairs'/k/'Selected.sv'
            file.parent.mkdir(parents=True)
            file.write_bytes(doc)
            self.assertEqual(grader.frozen(root)[-1],{})
            file.write_bytes(doc+b' ')
            with self.assertRaisesRegex(ValueError,'Changed submission'):
                grader.frozen(root)


if __name__ == '__main__':
    unittest.main()
