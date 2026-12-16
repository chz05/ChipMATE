"""Synthetic pilot freezes and simulator fixtures, with no model or real score access."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from batch import write_json
from bench_vev2 import synth_tb
import proof_score as pilot


REF = 'module RefModule(input x, output y); assign y=x; endmodule'
RIGHT = REF.replace('RefModule', 'TopModule').encode()
WRONG = RIGHT.replace(b'=x', b'=~x')
BROKEN = RIGHT.replace(b'=x', b'=')
TB = b'''module tb;
  reg x; wire y, expected;
  RefModule ref1(x, expected);
  TopModule dut(x, y);
  initial begin
    x = 1; #1;
    $display("Mismatches: %0d in 1 samples", expected !== y);
    $finish;
  end
endmodule'''


class TestProofScore(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        archive = self.out/'fake_corpus'
        archive.mkdir()
        self.old = self.out/'fake_previous'
        self.old.mkdir()
        self.enterContext(patch.object(pilot, 'ARCHIVE', archive))
        self.enterContext(patch.object(pilot.study_score, 'ARCHIVE', archive))
        self.enterContext(patch.object(pilot, 'HISTORY', self.old))
        names = {s: {f'Prob{i:03}_fixture': None for i in range(1, count+1)}
                 for s, count in pilot.study_score.SIZES.items()}
        write_json(archive/'manifest.json', dict(prompts=names))
        self.keys = ['vev2/'+k for k in names['vev2']][:pilot.SIZE]
        self.manifest = self.out/'manifest.json'
        write_json(self.manifest, dict(ids=self.keys))
        self.frozen = self.out/'frozen.json'
        tasks = {k: dict(control=None, proof=None) for k in self.keys}
        for key, pair in zip(self.keys, [(WRONG, RIGHT), (RIGHT, RIGHT), (RIGHT, BROKEN)]):
            root = self.out/key
            root.mkdir(parents=True)
            for arm, data in zip(('control','proof'), pair):
                (root/(arm+'.sv')).write_bytes(data)
                tasks[key][arm] = pilot.digest(data)
        write_json(self.frozen, dict(manifest_sha256=pilot.sha(self.manifest), tasks=tasks))
        fixture = (REF, synth_tb(REF), REF.encode(), TB)
        self.loader = self.enterContext(patch.object(
            pilot.ve, 'inputs', return_value=dict.fromkeys(names['vev2'], fixture)))
        with redirect_stdout(io.StringIO()):
            self.history(names)

    def history(self, names):
        """A 297-task historical archive with a single synthetic RTL submission."""
        path = self.old/self.keys[0]
        path.mkdir(parents=True)
        (path/'Design.sv').write_bytes(RIGHT)
        write_json(self.old/'manifest.json', dict(arm='lean'))
        tasks = {s+'/'+k: dict(design=None) for s in names for k in names[s]}
        tasks[self.keys[0]]['design'] = pilot.digest(RIGHT)
        write_json(self.old/'frozen.json', dict(manifest_sha256=pilot.sha(self.old/'manifest.json'),
                                                tasks=tasks))
        sha = pilot.sha(self.old/'frozen.json')
        write_json(self.old/'scoring.json', dict(frozen_sha256=sha, upstream_revision=pilot.ve.REVISION,
                                                 upstream_sha256=pilot.ve.DATA_SHA))
        rows = {}
        for key, choice in tasks.items():
            grade = 'pass' if choice['design'] else 'no_submission'
            rows[key] = dict(selected_round=None, design_sha256=choice['design'], chipmate=grade,
                             verilogeval=grade if key.startswith('vev2/') else None)
        pilot.study_score.report(self.old, rows, True, self.out, sha, pilot.sha(self.old/'scoring.json'))

    def score(self):
        return pilot.score(self.out, self.out, 3)

    def test_local_simulation_grades_and_reproduction(self):
        with patch.object(pilot.ve, 'chipmate_sim', wraps=pilot.ve.chipmate_sim) as simulator:
            report = self.score()
            self.assertEqual(simulator.call_count, 7)
        self.assertEqual(report['frozen_sha256'], pilot.sha(self.frozen))
        self.assertEqual(self.score(), report)
        self.assertEqual(report, pilot.read(self.out/'scores.json'))
        for bench in ('chipmate','verilogeval'):
            rows = report['tasks']
            self.assertEqual(rows[self.keys[0]]['historical'][bench], 'pass')
            self.assertEqual(rows[self.keys[0]]['control'][bench], 'mismatch')
            self.assertEqual(rows[self.keys[0]]['proof'][bench], 'pass')
            self.assertEqual(rows[self.keys[2]]['proof'][bench], 'compile_fail')
            self.assertEqual(rows[self.keys[3]]['proof'][bench], 'no_submission')
            self.assertEqual(report['summary'][bench]['proof']['outcomes']['no_submission'],
                             pilot.SIZE-3)
            self.assertEqual(report['summary'][bench]['proof']['pass_rate'], 2/pilot.SIZE)

    def test_missing_before_history(self):
        (self.out/self.keys[0]/'control.sv').unlink()
        with patch.object(pilot, 'historical') as history, self.assertRaises(ValueError):
            self.score()
        self.loader.assert_not_called()
        history.assert_not_called()

    def test_stale_and_extra_rtl(self):
        p = self.out/self.keys[4]/'proof.sv'
        p.parent.mkdir(parents=True)
        p.write_bytes(RIGHT)
        with self.assertRaisesRegex(ValueError, 'unselected'):
            self.score()
        p.unlink()
        (self.out/self.keys[0]/'proof.sv').write_bytes(WRONG)
        with self.assertRaisesRegex(ValueError, 'changed design'):
            self.score()
        self.loader.assert_not_called()

    def test_changed_manifest_duplicate_and_missing_id(self):
        freeze = pilot.read(self.frozen)
        write_json(self.manifest, dict(ids=list(reversed(self.keys))))
        with self.assertRaises(ValueError):
            self.score()
        for bad in (self.keys[:-1], self.keys[:-1]+self.keys[:1]):
            write_json(self.manifest, dict(ids=bad))
            freeze['manifest_sha256'] = pilot.sha(self.manifest)
            write_json(self.frozen, freeze)
            with self.assertRaises(ValueError):
                self.score()
        self.loader.assert_not_called()

    def test_duplicate_freeze_field(self):
        self.frozen.write_text('{"tasks":{},' + self.frozen.read_text()[1:])
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            self.score()
        self.loader.assert_not_called()

    def test_history_changed(self):
        (self.old/self.keys[0]/'Design.sv').write_bytes(WRONG)
        with self.assertRaisesRegex(ValueError, 'changed design'):
            self.score()
        self.loader.assert_not_called()

    def test_history_grades_disagree(self):
        with patch.object(pilot.ve, 'chipmate_sim', return_value=('mismatch','')):
            with self.assertRaisesRegex(ValueError, 'Historical replay differs'):
                self.score()
        self.assertFalse((self.out/'scores.json').exists())

    def test_inconsistent_repeat(self):
        # In a serial run the first RIGHT is historical and the next one is
        # the proof candidate on that same task. Reject a flaky verdict.
        seen = 0

        def flaky(code, ref, tb):
            nonlocal seen
            if code == RIGHT:
                seen += 1
            return ('mismatch' if seen == 2 else 'pass'), ''

        with patch.object(pilot.ve, 'upstream_sim', side_effect=flaky):
            with self.assertRaisesRegex(ValueError, 'Identical submissions'):
                pilot.score(self.out, self.out, 1)
        self.assertFalse((self.out/'scores.json').exists())

    def test_missing_arm(self):
        freeze = pilot.read(self.frozen)
        del freeze['tasks'][self.keys[-1]]['proof']
        write_json(self.frozen, freeze)
        with self.assertRaisesRegex(ValueError, 'Invalid arm list'):
            self.score()
        self.loader.assert_not_called()

    def test_infrastructure_diagnostics(self):
        with patch.object(pilot.ve, 'upstream_sim', return_value=('compile_fail','cannot execute')):
            with self.assertRaisesRegex(RuntimeError, 'simulation'):
                self.score()
        self.assertFalse((self.out/'scores.json').exists())

    def test_stale_result(self):
        write_json(self.out/'scores.json', dict(tasks={}))
        with self.assertRaisesRegex(ValueError, 'Different existing'):
            self.score()


if __name__ == '__main__':
    unittest.main()
