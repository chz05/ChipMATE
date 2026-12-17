"""Synthetic task and receipt tests. No model, benchmark or real run access."""
from contextlib import redirect_stdout
from io import StringIO
import json
import sys
from types import SimpleNamespace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import arbitration_score as score
from results.arbitration import export, scores


class Offline(unittest.TestCase):
    def setUp(self):
        self.old, self.slots, self.rows = {}, {}, []
        for suite, size in scores.SIZES.items():
            for i in range(size):
                k = f'{suite}/case{i}'
                self.old[k] = dict(baseline='mismatch', final='mismatch', replaced='0', gate='missing')
                self.slots[k] = dict(native='0', outcomes='mismatch|pass|mismatch')
                values = dict(task=k, native='0', pool_index='0', strict_index='0', slots='3',
                              unique='3', checked='0', proved='0', override='0',
                              initial='missing', gate='missing', law='absent', law_kind='none',
                              reason='spec_gate', spec_calls='2', property_calls='0')
                values.update({arm: 'mismatch' for arm in scores.ARMS})
                self.rows.append({key: values[key] for key in scores.HEAD})
        fixture = patch.object(scores, 'controls', return_value=(self.old, self.slots))
        fixture.start()
        self.addCleanup(fixture.stop)

    def test_arms_and_denominators(self):
        gain, loss, retained = self.rows[0], self.rows[1], self.rows[-1]
        gain.update(pool='pass', combined='pass', pool_index='1', override='1',
                    checked='3', proved='1', gate='proved', law='proved')
        self.slots[loss['task']]['outcomes'] = 'pass|mismatch|mismatch'
        self.old[loss['task']].update(baseline='pass', final='pass')
        loss.update(baseline='pass', previous='pass', pool_index='2', strict_index='2',
                    checked='3', proved='1', gate='proved')
        self.old[retained['task']].update(final='pass', replaced='1')
        retained.update(previous='pass', combined='pass')
        stats = scores.analyze(self.rows)
        all_tasks = stats['all']
        self.assertEqual(all_tasks['n'], 297)
        self.assertEqual(all_tasks['pool']['gained'], [gain['task']])
        self.assertEqual(all_tasks['pool']['lost'], [loss['task']])
        self.assertEqual(all_tasks['pool']['vs_previous']['lost'], [loss['task'], retained['task']])
        self.assertEqual(all_tasks['combined']['vs_previous']['lost'], [loss['task']])
        self.assertEqual(all_tasks['combined']['passed'], 2)
        self.assertEqual(len(all_tasks['combined']['missed_pool']), 295)
        self.assertEqual(all_tasks['pool']['replaced'], 2)
        self.assertEqual(all_tasks['override'], 1)
        self.assertEqual(all_tasks['recovered_pairs'], 2)
        self.assertEqual(all_tasks['combined']['replaced'], 3)
        self.assertEqual(stats['vev2']['pool']['rate'], 1/156)
        self.assertIn('0.67%', scores.table(stats))

    def test_reject_invalid_archives(self):
        for changes in (dict(pool='pass'), dict(strict_index='3'), dict(override='1'),
                        dict(combined='pass'), dict(checked='1'), dict(slots='9'),
                        dict(law_kind='private/path'), dict(spec_calls='-1'), dict(initial='proved'),
                        dict(reason='private text'), dict(task=self.rows[1]['task']),
                        dict(strict_index='2', pool_index='2'), dict(previous='pass')):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                scores.analyze([self.rows[0] | changes, *self.rows[1:]])
        with self.assertRaises(ValueError):
            scores.analyze(self.rows[:-1])

    def test_task_digest_join_and_minimal_export(self):
        ctrl = dict(native=2, pool=['a', 'b', 'a'])
        prior = dict(original='a', selected='c')
        decision = dict(baseline='a', previous='c', strict='a', pool='b', combined='c',
                        gate='proved', initial='missing', law='proved', law_kind='table',
                        reason='allowed', slots=3, unique=2, checked=2, proved=1, spec_calls=2,
                        property_calls=0, override=True, private_text='must never be exported')
        cache = {('t', 'a'): 'mismatch', ('t', 'b'): 'pass', ('other', 'b'): 'mismatch'}
        args = ctrl, prior, dict(baseline='mismatch', final='mismatch'), cache
        row = score.project('t', decision, *args)
        self.assertEqual(tuple(row), scores.HEAD)
        self.assertEqual(row['pool'], 'pass')
        self.assertEqual(row['combined'], 'mismatch')
        self.assertEqual(row['strict_index'], '2')
        self.assertNotIn('must never', str(row))
        for changes in (dict(combined='b'), dict(pool='c'), dict(previous='a'),
                        dict(override=False), dict(unique=3)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                score.project('t', decision | changes, *args)
        with self.assertRaises(KeyError):
            score.project('other', decision, *args)

    def test_no_grades_before_validation(self):
        with patch.object(score, 'previous', side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, 'replay'):
                score.compute(None, lambda: scores.require(False, 'replay'))

    def test_export_round_trip(self):
        controls = {k: dict(native=0, pool=['a', 'b', 'c']) for k in self.old}
        tasks = {k: dict(baseline='a', strict='a', pool='a', previous='a', combined='a',
                         slots=3, unique=3, checked=0, proved=0, gate='missing', initial='missing',
                         law='absent', law_kind='none', reason='fallback', spec_calls=2,
                         property_calls=0, override=False) for k in self.old}
        history = {k: dict(original='a', selected='a') for k in tasks}
        cache = {(k, h): 'pass' if h == 'b' else 'mismatch' for k in tasks for h in 'abc'}
        exported = SimpleNamespace(OLD_CSV=scores.POOL_SHA, PREVIOUS='pool-frozen',
                                   base=SimpleNamespace(versions=lambda files: {}),
                                   outcome_table=lambda data: (controls, cache),
                                   pair=SimpleNamespace(seal=lambda path, obj:
                                                        path.write_text(json.dumps(obj))))
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            root = Path(tmp)
            out = root/'private'
            out.mkdir()
            (out/'audited.json').write_text('{}')
            (out/'frozen.json').write_text('{}')
            validated = (score.sha(out/'frozen.json'), tasks, controls, tasks)
            runner = SimpleNamespace(OUT=out, validated=lambda: validated)
            with patch.dict(sys.modules, {'arbitration_run': runner, 'examples_export': exported}), \
                    patch.object(score, 'previous', return_value=(history, self.old)), \
                    patch.object(scores, 'ROOT', root):
                score.grade()
                export.export()
                export.export()
                manifest = json.loads((root/'manifest.json').read_text())
                rows = scores.load_csv(root/'tasks.csv', manifest['csv'])
                self.assertEqual(scores.analyze(rows), json.loads((root/'summary.json').read_text()))
                (out/'evaluation'/'scores.json').write_text('{}')
                with self.assertRaises(ValueError):
                    export.export()

    def test_receipt_binding(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root/'evaluation'/'s'/'name'/'abc.json'
            path.parent.mkdir(parents=True)
            frozen = dict(selected={'s/name': 'abc'},
                          tasks={'s/name': dict(original='before', selected='abc')})
            grades = dict(frozen='f', protocol='p', tasks={'s/name': dict(final='pass')})
            manifest = dict(csv=scores.PREVIOUS_SHA, frozen='f', scores='s', protocol='p')
            receipt = dict(task='s/name', design_sha256='abc', outcome='pass', scoring_sha256='p')
            for change in ({}, dict(task='s/other'), dict(outcome='mismatch'),
                           dict(design_sha256='zzz'), dict(scoring_sha256='wrong')):
                path.write_text(json.dumps(receipt | change))
                with patch.object(score, 'pinned', side_effect=[manifest, frozen, grades]):
                    if change:
                        with self.assertRaises(ValueError):
                            score.previous(root)
                    else:
                        self.assertEqual(score.previous(root), (frozen['tasks'], grades['tasks']))


if __name__ == '__main__':
    unittest.main()
