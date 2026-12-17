"""Synthetic freeze tests. No dataset, simulator or model access."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import tri_score as tri

ONE = b"module TopModule(output y); assign y = 1'b1; endmodule\n"
ZERO = ONE.replace(b"1'b1", b"1'b0")


class TestBlindScores(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / 'blind'
        self.root = self.out / 'submissions'
        self.root.mkdir(parents=True)
        self.dataset = Path(tmp.name) / 'unused'
        self.manifest = self.out / 'manifest.json'
        self.manifest.write_bytes(b'{}')
        self.freeze = self.out / 'frozen.json'
        self.scores = self.out / 'evaluation' / 'scores.json'
        self.tasks = {f'Prob{i:03}_synthetic': dict.fromkeys(tri.ARMS)
                      for i in range(1, 157)}
        for task in self.tasks:
            (self.root / task).mkdir()
        self.a, self.b = list(self.tasks)[:2]
        for task, arm, code in [(self.a, 'first', ONE), (self.a, 'vp', ONE),
                                (self.a, 'g_select', ZERO), (self.b, 'vp', ONE)]:
            self.set_design(task, arm, code)
        self.save()
        self.protocol = self.enterContext(patch.object(
            tri.ve, 'protocol', return_value={'dataset_metadata_sha256': 'synthetic'}))
        self.sim = self.enterContext(patch.object(
            tri.ve, 'simulate', side_effect=lambda d, k, b:
            ('pass', False) if b == ONE else ('mismatch', True)))

    def set_design(self, task, arm, code):
        self.tasks[task][arm] = tri.ve.digest(code)
        (self.root / task / (arm+'.sv')).write_bytes(code)

    def save(self):
        self.freeze.write_text(json.dumps(dict(tasks=self.tasks,
            manifest_sha256=tri.ve.digest(self.manifest.read_bytes()))))

    def assert_rejected(self):
        with self.assertRaises(ValueError):
            tri.score(self.out, self.dataset)
        self.sim.assert_not_called()
        self.protocol.assert_not_called()
        self.assertFalse(self.scores.exists())

    def test_full_denominator_and_deduplication(self):
        report = tri.score(self.out, self.dataset)
        self.assertEqual(report, json.loads(self.scores.read_bytes()))
        self.assertEqual(self.sim.call_count, 3)
        self.assertEqual(report['simulations'], 3)
        self.assertEqual(report['waveform_compatibility'], [self.a])
        self.assertEqual(report['frozen_sha256'], tri.ve.digest(self.freeze.read_bytes()))
        self.assertEqual(report['tasks'][self.a]['g_select'], 'mismatch')
        self.assertEqual(report['tasks'][self.a]['i_repair'], 'no_submission')
        self.assertEqual(report['summary']['vp']['pass_rate'], 2/156)
        self.assertEqual(report['summary']['first']['outcomes'],
                         {'pass': 1, 'no_submission': 155})
        self.assertEqual(report['summary']['g_select']['passed'], 0)
        self.assertEqual({p.name for p in self.out.iterdir()},
                         {'frozen.json', 'manifest.json', 'submissions', 'evaluation'})
        self.assertEqual(tri.score(self.out, self.dataset), report)

    def test_freeze_shape(self):
        self.tasks[self.a].pop('i_repair')
        self.save()
        self.assert_rejected()
        self.tasks.pop(self.a)
        self.save()
        self.assert_rejected()
        self.tasks['Prob002_duplicate'] = dict.fromkeys(tri.ARMS)
        self.save()
        self.assert_rejected()
        self.freeze.write_text('{"tasks": {}, "tasks": {}}')
        self.assert_rejected()

    def test_unexpected_or_modified_file(self):
        extra = self.root / self.a / 'i_repair.sv'
        extra.write_bytes(ONE)
        self.assert_rejected()
        extra.unlink()
        existing = self.root / self.a / 'first.sv'
        existing.write_bytes(ZERO)
        self.assert_rejected()
        existing.unlink()
        existing.symlink_to(existing.with_name('vp.sv'))
        self.assert_rejected()

    def test_changed_manifest(self):
        self.manifest.write_bytes(b'{"x":1}')
        self.assert_rejected()

    def test_unsanitized_submission(self):
        self.set_design(self.a, 'first', b'module WrongName(); endmodule\n')
        self.save()
        self.assert_rejected()

    def test_error_and_unknown_status_abort(self):
        self.sim.side_effect = RuntimeError('synthetic runtime error')
        with self.assertRaisesRegex(RuntimeError, 'synthetic runtime error'):
            tri.score(self.out, self.dataset)
        self.sim.side_effect = None
        self.sim.return_value = ('unknown', False)
        with self.assertRaisesRegex(ValueError, 'Unknown simulator'):
            tri.score(self.out, self.dataset)
        self.assertFalse(self.scores.exists())

    def test_protocol_and_design_drift(self):
        self.protocol.side_effect = [{'source': 1}, {'source': 2}]
        with self.assertRaisesRegex(ValueError, 'changed during evaluation'):
            tri.score(self.out, self.dataset)
        self.assertFalse(self.scores.exists())
        self.protocol.side_effect = None
        self.protocol.return_value = {'source': 1}

        def change(dataset, task, code):
            self.manifest.write_bytes(b'{"changed":true}')
            return 'pass', False

        self.sim.side_effect = change
        with self.assertRaisesRegex(ValueError, 'changed manifest'):
            tri.score(self.out, self.dataset, workers=1)
        self.assertFalse(self.scores.exists())


if __name__ == '__main__':
    unittest.main()
