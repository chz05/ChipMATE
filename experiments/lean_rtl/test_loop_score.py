"""Synthetic four-suite fixtures with stubbed public inputs and simulators."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import loop_score as loop

ONE = b"module TopModule(output y); assign y = 1'b1; endmodule\n"
ZERO = ONE.replace(b"1'b1", b"1'b0")


class LoopScores(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(TemporaryDirectory()))
        self.dataset = self.out / 'unused'
        self.baseline = self.out / 'previous.json'
        self.manifest = self.out / 'manifest.json'
        self.manifest.write_text('{}')
        self.root = self.out / 'submissions'
        self.dest = self.out / 'evaluation'
        self.tasks, self.public = {}, {}
        for suite,n in loop.study.SIZES.items():
            for i in range(n):
                key = f'{suite}/Prob{i+1:03}_synthetic'
                self.tasks[key] = dict(pool=[None]*3, vp=0, lean=1, native=0, native_lean=0)
                self.public[key] = dict(header='module TopModule(output y);')
                (self.root/key).mkdir(parents=True)
        self.a = 'vev2/Prob001_synthetic'
        self.b = 'cvdp/Prob001_synthetic'
        self.c = 'rtllm/Prob001_synthetic'
        self.tasks[self.a].update(pool=[None]*6, native=1, native_lean=4)
        self.tasks[self.b].update(pool=[None]*9, native=0, native_lean=8)
        self.design(self.a, 0, ONE)
        self.design(self.a, 1, ZERO)
        self.design(self.a, 4, ONE)
        self.design(self.b, 0, ZERO)
        self.design(self.b, 7, ONE)  # unselected candidate determines the full ceiling
        self.design(self.b, 8, ZERO)
        self.public[self.c]['header'] = 'module Sample(output y);'
        self.design(self.c, 0, ONE.replace(b'TopModule', b'Sample'))
        self.save()
        old = {k.split('/')[1]: {'vp': v['pool'][0]} for k,v in self.tasks.items()
               if k.startswith('vev2/')}
        self.baseline.write_text(json.dumps({'tasks': old}))
        self.enterContext(patch.object(loop, 'BASELINE', self.baseline))
        self.enterContext(patch.object(loop, 'BASELINE_SHA256',
                                       loop.ve.digest(self.baseline.read_bytes())))
        self.enterContext(patch.object(loop.pair, 'public', return_value=self.public))
        self.legacy_proto = self.enterContext(patch.object(loop.study, 'protocol', return_value={}))
        self.ve_proto = self.enterContext(patch.object(loop.ve, 'protocol', return_value={}))
        self.inputs = self.enterContext(patch.object(loop.study, 'inputs', side_effect=lambda s,ks,d:
                                         ({k:(k, None) for k in ks}, {})))
        self.log = []
        self.sim = self.enterContext(patch.object(loop.ve, 'simulate', side_effect=self.ve))
        self.other = self.enterContext(patch.object(loop.legacy, 'evaluate', side_effect=self.legacy))

    def legacy(self, dest, task, fn, design, scoring):
        self.log.append(task)
        self.assertIsNone(fn)
        self.assertEqual(len(scoring), 64)
        (dest/'synthetic.log').write_text('temporary')
        return 'pass' if "1'b1" in design else 'timeout'

    def ve(self, dataset, task, data):
        self.log.append(task)
        self.assertEqual(dataset, self.dataset.resolve())
        self.assertEqual(task, self.a.split('/')[1])
        return ('pass', False) if data == ONE else ('mismatch', True)

    def design(self, key, i, code):
        self.tasks[key]['pool'][i] = loop.ve.digest(code)
        (self.root/key/f'{i}.sv').write_bytes(code)

    def save(self):
        record = dict(tasks=self.tasks, manifest_sha256=loop.ve.digest(self.manifest.read_bytes()))
        (self.out/'frozen.json').write_text(json.dumps(record))

    def rejected(self, reason):
        with self.assertRaisesRegex(ValueError, reason):
            loop.score(self.out, self.dataset)
        for f in (self.sim,self.other,self.inputs,self.ve_proto,self.legacy_proto):
            f.assert_not_called()
        self.assertFalse(self.dest.exists())

    def test_counts_deduplication_order_and_resume(self):
        report = loop.score(self.out, self.dataset, workers=1)
        self.assertEqual(report, json.loads((self.dest/'scores.json').read_text()))
        self.assertEqual(self.log[:2], [self.b, self.b])
        self.assertEqual(report['simulations'], 5)
        self.assertEqual(report['waveform_compatibility'], [self.a])
        self.assertEqual(report['tasks'][self.a],
                         ['pass','mismatch','no_submission','no_submission','pass','no_submission'])
        self.assertEqual(report['tasks'][self.b], ['timeout']+['no_submission']*6+['pass','timeout'])
        self.assertEqual(report['summary']['vp']['combined']['pass_rate'], 2/297)
        self.assertEqual(report['summary']['lean']['vev2']['passed'], 0)
        self.assertEqual(report['summary']['native_lean']['cvdp']['passed'], 0)
        self.assertEqual(report['summary']['primary_oracle']['combined']['passed'], 2)
        self.assertEqual(report['summary']['oracle']['combined']['passed'], 3)
        self.assertEqual(report['summary']['oracle']['chipbench']['tasks'], 30)
        self.assertEqual(report['scoring_sha256'], loop.ve.digest((self.dest/'scoring.json').read_bytes()))
        self.assertEqual(report, loop.score(self.out, self.dataset))
        self.assertEqual(self.sim.call_count, 2)
        self.assertEqual(self.other.call_count, 3)
        self.assertEqual(self.inputs.call_args.args,
                         (False, {k for k in self.tasks if not k.startswith('vev2/')}, None))
        self.assertFalse(list(self.dest.rglob('*.log')))

    def test_reject_substituted_vp_even_with_new_digest(self):
        self.design(self.a, 0, ZERO)
        self.save()
        self.rejected('V[+]P submission changed')

    def test_reject_replaced_original(self):
        self.baseline.write_text('{}')
        self.rejected('Original V[+]P freeze changed')

    def test_reject_invalid_selection_and_pool(self):
        row = self.tasks[self.a]
        for arm,value in [('vp', 4), ('lean', 3), ('native', -1), ('native_lean', 6),
                          ('vp', False), ('native', 0.0)]:
            with self.subTest(arm=arm, value=value), patch.dict(row, {arm:value}):
                self.save()
                self.rejected('Invalid .* selection')
        row['pool'].append(None)
        self.save()
        self.rejected('Invalid pool')

    def test_reject_incomplete_inputs(self):
        self.tasks.pop(self.c)
        self.save()
        self.rejected('297')

    def test_reject_extra_and_modified_unselected_files(self):
        path = self.root/self.b/'1.sv'
        path.write_bytes(ONE)
        self.rejected('inventory')
        path.unlink()
        (path.parent/'7.sv').write_bytes(ZERO)
        self.rejected('Invalid or empty')

    def test_reject_unsafe_or_misnamed_top(self):
        for design in (ONE, ONE.replace(b'TopModule', b'Sample').replace(b'assign', b'initial $finish; assign')):
            self.design(self.c, 0, design)
            self.save()
            self.rejected('sanitized Sample')

    def test_abort_and_resume_after_interruption(self):
        self.sim.side_effect = RuntimeError('synthetic interruption')
        with self.assertRaisesRegex(RuntimeError, 'vev2/Prob001'):
            loop.score(self.out, self.dataset, workers=1)
        self.assertFalse((self.dest/'scores.json').exists())
        self.assertEqual(self.log.count(self.b), 2)
        self.sim.side_effect = self.ve
        loop.score(self.out, self.dataset, workers=1)
        self.assertEqual(self.log.count(self.b), 2)

    def test_errors_do_not_become_verdicts(self):
        self.other.side_effect = None
        self.other.return_value = 'evaluation_error'
        with self.assertRaisesRegex(RuntimeError, 'cvdp/Prob001'):
            loop.score(self.out, self.dataset, workers=1)
        self.assertFalse((self.dest/'scores.json').exists())

    def test_recheck_control_before_sealing(self):
        def drift(*args):
            self.baseline.write_text('{}')
            return 'pass', False

        self.sim.side_effect = drift
        with self.assertRaisesRegex(ValueError, 'Original V[+]P freeze changed'):
            loop.score(self.out, self.dataset, workers=1)
        self.assertFalse((self.dest/'scores.json').exists())


if __name__ == '__main__':
    unittest.main()
