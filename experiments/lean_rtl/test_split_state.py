"""Tests on fictional circuits only. No model or scoring endpoint is needed."""
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from dual_checks import Interface
import split_state as split


ITEM = dict(header='module Orchard(input clk, input clear, input [1:0] fruit, output ripe);',
            question='A three-bit tally clears to 3. Accumulate fruit modulo 8, showing six.')
LAYOUT = 'RESET clear 1\nFIELD tally 3'
NEXT = 'let batch := BitVec.zeroExtend 3 p_fruit\nif p_clear = 1#1 then 3#3 else p_state + batch'
OUTPUT = 'if p_after = 6#3 then 1#1 else 0#1'


def lean(expr):
    return '```lean\n' + expr + '\n```'


class SplitState(unittest.TestCase):
    def test_lessons_exhaustively(self):
        for lesson in (*split.state.bank.HIDDEN[:-1], split.state.PRISM):
            with self.subTest(name=lesson.label):
                size = lesson.size - lesson.state
                sig = Interface(list(lesson.ports[:-1]) + [('previous', size)], [('view', size)], 'clk')
                meta, update, decoder = split._lesson_parts(lesson)
                layout = split.parse_layout(sig, meta)
                self.assertEqual(layout['bits'], lesson.state)
                self.assertEqual(layout['reset'], [lesson.ports[0][0], int(lesson.label != 'prism')])
                next_part = split.parse_part(sig, layout, 1, lean(update))
                output_part = split.parse_part(sig, layout, 2, lean(decoder))
                machine = split.assemble(sig, layout, next_part, output_part)
                inputs = list(lesson.ports)
                values = list(product(*(range(1 << w) for _, w in inputs)))
                rows = [dict(zip((n for n, _ in inputs), v, strict=True)) for v in values]
                actual, error = split.kernel.evaluate(inputs, [('packed_result', lesson.size)],
                                                     machine['body'], rows)
                self.assertIsNone(error)
                self.assertEqual([r['packed_result'] for r in actual], [lesson.expected(*v) for v in values])

    def test_layout_checks(self):
        sig = Interface([('rst_n', 1), ('load', 1), ('previous', 3)], [('a', 1), ('b', 2)], 'clk')
        got = split.parse_layout(sig, 'RESET rst_n 0\nFIELD a 1\nFIELD b 2\nFIELD hidden 4')
        self.assertEqual(got['bits'], 7)
        self.assertEqual(got['reset'], ['rst_n', 0])
        self.assertIn('a: width 1, LSB index 6', split._description(got))
        for wrong in ('RESET NONE', 'RESET load 1\nFIELD a 1', 'RESET invented 0\nFIELD x 2',
                      'RESET NONE\nFIELD a 2', 'RESET NONE\nFIELD b 2\nFIELD a 1',
                      'RESET NONE\nFIELD a 1\nFIELD a 1', 'RESET NONE\nFIELD x 0',
                      'RESET NONE\nFIELD x 1024\nFIELD y 2', 'RESET NONE\nFIELD X 3\n#eval true',
                      'RESET NONE\nFIELD x 2\nFIELD b 2'):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                split.parse_layout(sig, wrong)
        with self.assertRaisesRegex(ValueError, 'too verbose'):
            split.parse_layout(sig, 'RESET NONE\n' + ''.join(f'FIELD label{i} 1\n' for i in range(100)))

    def test_reject_invalid_stage_types_and_leaked_locals(self):
        sig = split.signature(ITEM)
        layout = split.parse_layout(sig, LAYOUT)
        for stage, raw in [(1, lean('1#1')), (1, lean('p_after')), (2, lean('p_state')),
                           (2, lean('batch')), (2, lean('p_after')), (2, lean('0#1') + '\n#eval 0'),
                           (1, lean('3#3 -- reply')), (2, lean('1#1') + lean('1#1'))]:
            with self.subTest(stage=stage, raw=raw), self.assertRaises(ValueError):
                split.parse_part(sig, layout, stage, raw)

    def test_avoid_shadowing_and_port_collision(self):
        sig = Interface([('after', 1), ('previous', 1)], [('flag', 1)], 'clk')
        layout = split.parse_layout(sig, 'RESET NONE\nFIELD flag 1')
        update = 'let splitPost := p_after\nsplitPost ^^^ p_state'
        output = 'let splitPost := p_after\np_after_ ^^^ splitPost'
        machine = split.assemble(sig, layout, update, output)
        self.assertIsNone(machine['reset'])
        observed, error = split.kernel.evaluate([('after', 1), ('state', 1)], [('test', 2)],
                                               machine['body'], [dict(after=1, state=0), dict(after=1, state=1)])
        self.assertIsNone(error)
        self.assertEqual(observed, [dict(test=2), dict(test=1)])

    def test_replay_and_reading_isolation(self):
        with TemporaryDirectory() as root:
            dest = Path(root)
            calls = []

            def ask(path, prompt, seed, limit):
                self.assertEqual(limit, 16384)
                index, stage = divmod(seed-860, 3)
                self.assertEqual(path.name, f'reading{index}_{stage}.json')
                self.assertIn(ITEM['question'], prompt)
                self.assertNotIn('p_quiet_n', prompt)
                if stage == 0:
                    self.assertNotIn('secretLayout', prompt)
                if stage == 2:
                    self.assertNotIn('batch', prompt)
                calls.append((seed, prompt))
                return ('<think>private</think>\n' +
                        [LAYOUT if index else LAYOUT.replace('tally', 'secretLayout'),
                         lean(NEXT), lean(OUTPUT)][stage])

            first = split.build(dest, ITEM, ask)
            self.assertEqual(first['readings'], [0, 1])
            self.assertEqual(first['spec'], split.pair.sha(dest/'state0.json'))
            self.assertEqual(first['files'], split.fingerprint(dest))
            self.assertEqual([c[0] for c in calls], list(range(860, 866)))
            self.assertNotEqual(calls[0][1], calls[3][1])
            self.assertIn('secretLayout', calls[1][1])
            self.assertNotIn('secretLayout', calls[4][1])
            for index in (0, 1):
                for prefix in ['layout', 'next', 'output', 'state', 'status']:
                    self.assertTrue((dest/f'{prefix}{index}.json').is_file())
                self.assertEqual(split.pair.read(dest/f'status{index}.json'),
                                 dict(stage='complete', reason='typed'))
            self.assertEqual(split.build(dest, ITEM, ask), first)
            self.assertEqual(calls[:6], calls[6:])

    def test_fail_closed_and_early_stopping(self):
        with TemporaryDirectory() as root:
            dest = Path(root)
            calls = []
            answers = {860: 'UNSUPPORTED', 863: LAYOUT, 864: ''}

            def ask(path, prompt, seed, limit):
                calls.append(seed)
                return answers[seed]

            result = split.build(dest, ITEM, ask)
            self.assertEqual(calls, [860, 863, 864])
            self.assertEqual(result['readings'], [])
            self.assertNotIn('spec', result)
            self.assertFalse(list(dest.glob('state*.json')))
            self.assertEqual(split.pair.read(dest/'status0.json'), dict(stage='layout', reason='unsupported'))
            self.assertEqual(split.pair.read(dest/'status1.json'), dict(stage='next', reason='empty'))

    def test_unclocked_and_reserved_inputs(self):
        with TemporaryDirectory() as root:
            for header, why in [('module V(input a, output b);', 'reuse_B'),
                                ('module U(input clk, input state, output flag);', 'reserved')]:
                item = dict(header=header, question='No request allowed.')
                self.assertEqual(split.build(Path(root), item, None),
                                 dict(kind=why, examples=[], files={}))


if __name__ == '__main__':
    unittest.main()
