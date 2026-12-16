"""Synthetic 141-task paired freezes, with synthetic history and stub simulators."""
from collections import Counter
from contextlib import redirect_stdout
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import proof_more_score as scorer
import study_score

HEADER = 'module TopModule(input x, output y);'
RIGHT = (HEADER+' assign y=x; endmodule').encode()
WRONG = RIGHT.replace(b'y=x', b'y=~x')
SLOW = RIGHT.replace(b'y=x', b'y=0')
C = 'cvdp/toy1'
R = 'rtllm/toy1'
B = 'chipbench/toy1'
T = 'cvdp/toy2'


class TestProofMoreScore(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.out = tmp/'experiment'
        self.old = tmp/'history'
        self.out.mkdir()
        self.old.mkdir()
        fake = tmp/'archive'
        fake.mkdir()
        self.pub = tmp/'published.csv'
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(scorer, 'ARCHIVE', fake))
        self.enterContext(patch.object(study_score, 'ARCHIVE', fake))
        self.enterContext(patch.object(scorer, 'HISTORY', self.old))
        self.enterContext(patch.object(scorer, 'PUBLISHED', self.pub))
        self.enterContext(patch.object(study_score.legacy, 'environment',
                                       side_effect=lambda: dict(scripts={}, tools={})))
        names = {s: {f'toy{j}': None for j in range(n)} for s, n in study_score.SIZES.items()}
        scorer.write_json(fake/'manifest.json', dict(prompts=names))
        self.keys = [s+'/'+k for s in scorer.SIZES for k in names[s]]
        self.data = {k: dict(header=HEADER, question=k) for k in self.keys}
        self.calls = []
        self.loader = self.enterContext(patch.object(study_score, 'inputs', side_effect=self.inputs))
        self.history([s+'/'+k for s in names for k in names[s]])
        self.manifest = self.out/'manifest.json'
        self.frozen = self.out/'frozen.json'
        public = scorer.digest(json.dumps(self.data, sort_keys=True).encode())
        scorer.write_json(self.manifest, dict(ids=self.keys, public_sha256=public))
        tasks = {k: dict(control=None, proof=None) for k in self.keys}
        for key, pair in ((C, (RIGHT, WRONG)), (R, (RIGHT, RIGHT)),
                          (B, (WRONG, None)), (T, (SLOW, SLOW))):
            (self.out/key).mkdir(parents=True)
            for arm, data in zip(('control', 'proof'), pair):
                if data:
                    (self.out/key/(arm+'.sv')).write_bytes(data)
                    tasks[key][arm] = scorer.digest(data)
        scorer.write_json(self.frozen, dict(manifest_sha256=scorer.sha(self.manifest), tasks=tasks))

    def history(self, keys):
        manifest = self.old/'manifest.json'
        scorer.write_json(manifest, dict(arm='lean', roles=dict(verilog='Q', python='Q', lean='L'),
                                         checkpoints={k: scorer.study_summary.CHECKPOINTS[k] for k in 'QL'}))
        (self.old/C).mkdir(parents=True)
        (self.old/C/'Design.sv').write_bytes(RIGHT)
        tasks = {k: dict(design=scorer.digest(RIGHT) if k == C else None) for k in keys}
        scorer.write_json(self.old/'frozen.json', dict(manifest_sha256=scorer.sha(manifest), tasks=tasks))
        frozen = scorer.sha(self.old/'frozen.json')
        scorer.write_json(self.old/'scoring.json', study_score.protocol(frozen, True, True))
        rows = {}
        with self.pub.open('w', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(['task', 'lean', 'lean_nvlabs'])
            for key, row in tasks.items():
                main = 'pass' if row['design'] else 'no_submission'
                nv = 'no_submission' if key.startswith('vev2/') else None
                writer.writerow([key, main, nv])
                rows[key] = dict(selected_round=None, design_sha256=row['design'],
                                 chipmate=main, verilogeval=nv)
        study_score.report(self.old, rows, True, True, frozen, scorer.sha(self.old/'scoring.json'))

    def inputs(self, single, ids, dataset):
        self.assertEqual((single, ids, dataset), (False, set(self.keys), None))
        return {k: (dict(self.data[k], id=k.split('/')[1]), self.sim) for k in ids}, {}

    def sim(self, task, code, dest):
        key = task['question']
        self.calls.append((key, code.encode()))
        if getattr(self, 'interrupt', None) == key:
            raise RuntimeError('temporary error')
        return {RIGHT:'pass', WRONG:'mismatch', SLOW:'timeout'}[code.encode()]

    def run_scores(self):
        return scorer.score(self.out, 1)

    def test_dedup_order_verdicts_and_resume(self):
        result = self.run_scores()
        self.assertEqual(self.calls, [(C, WRONG), (T, SLOW), (B, WRONG), (R, RIGHT)])
        self.assertEqual(result, scorer.read(self.out/'scores.json'))
        self.assertEqual(result, self.run_scores())
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(result['tasks'][C]['proof']['chipmate'], 'mismatch')
        self.assertEqual(result['tasks'][T]['proof']['chipmate'], 'timeout')
        self.assertEqual(result['tasks'][B]['proof']['chipmate'], 'no_submission')
        self.assertEqual(result['tasks'][C]['control'], result['tasks'][C]['historical'])
        self.assertTrue(scorer.read(self.out/'scoring.json')['history']['reuse_verdicts'])
        for key, code in self.calls:
            digest = scorer.digest(code)
            verdict = scorer.read(self.out/'evaluation'/key/digest/'verdict.json')
            self.assertEqual(verdict['scoring_sha256'], result['scoring_sha256'])
            self.assertEqual(verdict['task_id'], key)
            self.assertEqual(verdict['design_sha256'], digest)
        summary = result['summary']['chipmate']
        self.assertEqual(summary['combined']['control']['pass_rate'], 2/141)
        self.assertEqual(summary['cvdp']['historical']['passed'], 1)
        for s, count in scorer.SIZES.items():
            self.assertTrue(all(summary[s][a]['tasks'] == count for a in scorer.ARMS))

    def test_partial_resume(self):
        self.interrupt = T
        with self.assertRaisesRegex(RuntimeError, 'temporary error'):
            self.run_scores()
        self.assertFalse((self.out/'scores.json').exists())
        self.interrupt = None
        self.run_scores()
        self.assertEqual(Counter(self.calls), Counter([(C, WRONG), (T, SLOW), (T, SLOW),
                                                       (B, WRONG), (R, RIGHT)]))

    def test_incompatible_history_resimulates(self):
        with patch.object(study_score.legacy, 'environment',
                          side_effect=lambda: dict(scripts={}, tools={'vvp':'new'})):
            result = self.run_scores()
        self.assertIn((C, RIGHT), self.calls)
        self.assertEqual(len(self.calls), 5)
        hist = scorer.read(self.out/'scoring.json')['history']
        self.assertFalse(hist['reuse_verdicts'])
        self.assertEqual(hist['protocol_changes'], ['tools'])
        self.assertEqual(result['tasks'][C]['historical'], result['tasks'][C]['control'])

    def test_bad_freeze_stops_before_scorers(self):
        raw = self.frozen.read_text()
        data = scorer.read(self.frozen)
        del data['tasks'][C]
        with patch.object(scorer, 'historical') as history:
            for value in (json.dumps(data), '{"tasks":{},' + raw[1:]):
                self.frozen.write_text(value)
                with self.assertRaises(ValueError):
                    self.run_scores()
            self.frozen.write_text(raw)
            (self.out/R/'control.sv').write_bytes(WRONG)
            with self.assertRaisesRegex(ValueError, 'changed design'):
                self.run_scores()
            history.assert_not_called()
            self.loader.assert_not_called()

    def test_duplicate_ids(self):
        manifest = scorer.read(self.manifest)
        manifest['ids'][-1] = manifest['ids'][0]
        scorer.write_json(self.manifest, manifest)
        data = scorer.read(self.frozen)
        data['manifest_sha256'] = scorer.sha(self.manifest)
        scorer.write_json(self.frozen, data)
        with self.assertRaises(ValueError):
            self.run_scores()
        self.loader.assert_not_called()

    def test_reject_unselected_and_indirect_file(self):
        path = self.out/B/'proof.sv'
        path.write_bytes(RIGHT)
        with self.assertRaisesRegex(ValueError, 'unselected'):
            self.run_scores()
        path.unlink()
        dest = self.out/R/'proof.sv'
        dest.unlink()
        dest.symlink_to(self.out/R/'control.sv')
        with self.assertRaisesRegex(ValueError, 'indirect'):
            self.run_scores()
        self.loader.assert_not_called()

    def test_public_history_changed(self):
        self.pub.write_text(self.pub.read_text().replace(',pass,', ',mismatch,'))
        with self.assertRaisesRegex(ValueError, 'archived'):
            self.run_scores()
        self.loader.assert_not_called()

    def test_history_rtl_changed(self):
        (self.old/C/'Design.sv').write_bytes(WRONG)
        with self.assertRaisesRegex(ValueError, 'changed design'):
            self.run_scores()
        self.loader.assert_not_called()

    def test_public_spec_changed(self):
        self.data[C]['question'] = 'different'
        with self.assertRaisesRegex(ValueError, 'generation'):
            self.run_scores()
        self.assertFalse(self.calls)

    def test_reject_stale_verdict(self):
        self.run_scores()
        cached = next((self.out/'evaluation').glob('**/verdict.json'))
        scorer.write_json(cached, dict(scorer.read(cached), task_id='other'))
        with self.assertRaisesRegex(ValueError, 'Stale verdict'):
            self.run_scores()

    def test_reject_unfiltered_rtl(self):
        data = scorer.read(self.frozen)
        raw = b'module TopModule; initial $finish; endmodule'
        (self.out/C/'proof.sv').write_bytes(raw)
        data['tasks'][C]['proof'] = scorer.digest(raw)
        scorer.write_json(self.frozen, data)
        with self.assertRaisesRegex(ValueError, 'unfiltered'):
            self.run_scores()
        self.assertFalse((self.out/'scores.json').exists())

    def test_non_verdict_cannot_become_failure(self):
        with patch.object(self, 'sim', return_value='evaluation_error'):
            with self.assertRaisesRegex(RuntimeError, 'evaluation_error'):
                self.run_scores()
        self.assertFalse((self.out/'scores.json').exists())
        self.assertFalse(any((self.out/'evaluation').rglob('verdict.json')))

    def test_reject_changed_settings(self):
        self.run_scores()
        with patch.object(study_score.legacy, 'environment',
                          side_effect=lambda: dict(scripts={}, tools={'vvp':'new'})):
            with self.assertRaisesRegex(ValueError, 'scoring.json'):
                self.run_scores()


if __name__ == '__main__':
    unittest.main()
