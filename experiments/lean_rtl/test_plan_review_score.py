"""Exercise the offline scorer with a synthetic interface and local Icarus."""
from contextlib import redirect_stdout
import csv
import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from bench_vev2 import synth_tb
import plan_review_score as scorer


REF = 'module RefModule(input x, output y); assign y=x; endmodule'
RIGHT = REF.replace('RefModule', 'TopModule').encode()
WRONG = RIGHT.replace(b'=x', b'=~x')
TEST = b'''module tb;
  reg x; wire y, expected;
  RefModule ref1(x, expected);
  TopModule dut(x, y);
  initial begin
    x = 1; #1;
    $display("Mismatches: %0d in 1 samples", expected !== y);
    $finish;
  end
endmodule'''


class TestOfflineScorer(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        archive = self.out / 'archive'
        archive.mkdir()
        self.enterContext(patch.object(scorer, 'ARCHIVE', archive))
        names = [f'Prob{i:03}_fixture' for i in range(1, 157)]
        scorer.write_json(archive/'manifest.json', dict(prompts=dict(vev2=dict.fromkeys(names))))
        scorer.write_json(self.out/'manifest.json', {'run': 'fixture'})
        self.rows = {name: dict(first=None, selected=None, calls=[dict(round=1, stage='fail')])
                     for name in names}
        for name, designs in zip(names, [(WRONG, RIGHT), (RIGHT, RIGHT), (RIGHT, WRONG)]):
            calls = self.rows[name]['calls']
            for i, code in enumerate(designs, 2):
                folder = self.out/name/f'round_{i}'
                folder.mkdir(parents=True)
                (folder/'Design.sv').write_bytes(code)
                calls.append(dict(round=i, stage='rtl', design=scorer.digest(code)))
            self.rows[name].update(first=2, selected=3)
        self.freeze()
        tb = synth_tb(REF)
        setup = (REF, tb, REF.encode(), TEST)
        self.inputs = self.enterContext(patch.object(scorer, 'inputs', return_value=dict.fromkeys(names, setup)))
        self.enterContext(redirect_stdout(io.StringIO()))

    def freeze(self):
        scorer.write_json(self.out/'frozen.json', dict(
            manifest_sha256=scorer.sha(self.out/'manifest.json'), tasks=self.rows))

    def run_score(self):
        return scorer.score(self.out, self.out, 3)

    def test_paired_results_resume_and_stale_verdict(self):
        report = self.run_score()
        self.assertEqual(report['csv_sha256'], scorer.sha(self.out/'scores.csv'))
        with (self.out/'scores.csv').open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 156)
        for bench in scorer.STATUSES:
            self.assertEqual([x[bench+'_first'] for x in rows[:4]],
                             ['mismatch', 'pass', 'pass', 'no_submission'])
            self.assertEqual([x[bench+'_selected'] for x in rows[:4]],
                             ['pass', 'pass', 'mismatch', 'no_submission'])
            self.assertEqual(report['summary'][bench+'_selected']['pass_rate'], 2/156)
        # Three tasks, two distinct designs except one unchanged repair, two scorers.
        cached = list((self.out/'evaluation').glob('*/*/*.json'))
        self.assertEqual(len(cached), 10)
        missing = next(p for p in cached if p.name == 'verilogeval.json')
        missing.unlink()
        with patch.object(scorer, 'upstream_sim', wraps=scorer.upstream_sim) as sim, \
                patch.object(scorer, 'chipmate_sim', side_effect=AssertionError):
            self.assertEqual(self.run_score(), report)
            sim.assert_called_once()
        scorer.write_json(missing, dict(scorer.read(missing), design_sha256='stale'))
        with self.assertRaisesRegex(ValueError, 'Stale verdict'):
            self.run_score()

    def test_changed_or_partial_freeze_fails_before_loading_tests(self):
        a = self.rows['Prob001_fixture']
        a['selected'] = 1
        self.freeze()
        with self.assertRaisesRegex(ValueError, 'Invalid selected'):
            self.run_score()
        a['selected'] = 3
        self.freeze()
        (self.out/'Prob001_fixture/round_2/Design.sv').write_bytes(RIGHT)
        with self.assertRaisesRegex(ValueError, 'Changed RTL'):
            self.run_score()
        del self.rows['Prob156_fixture']
        self.freeze()
        with self.assertRaisesRegex(ValueError, 'Incomplete freeze'):
            self.run_score()
        self.inputs.assert_not_called()

    def test_infrastructure_failure_and_timeout(self):
        error = subprocess.CompletedProcess([], 1, b'', b'Error opening temporary file')
        with patch.object(subprocess, 'run', return_value=error), self.assertRaises(RuntimeError):
            scorer.upstream_sim(RIGHT, REF.encode(), TEST)
        with patch.object(subprocess, 'run', side_effect=subprocess.TimeoutExpired([], 30)):
            self.assertEqual(scorer.upstream_sim(RIGHT, REF.encode(), TEST)[0], 'compile_timeout')


if __name__ == '__main__':
    unittest.main()
