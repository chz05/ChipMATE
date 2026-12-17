"""Synthetic-only tests of the independently generated property checker."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import arbitration_properties as props


COMB = dict(header='module M(input [2:0] wax, input stop, output lamp, output [2:0] seal);',
            question='Copy wax to seal and stop to lamp.')
SEQ = dict(header='module M(input clk, input wipe, input mark, output stamp);',
           question='On each rising edge, toggle stamp on mark. Wipe clears stamp.')
MACHINE = dict(bits=1, visible=False, reset=['wipe', 1], body=(
    'let n := if p_wipe = 1#1 then 0#1 else p_state ^^^ p_mark\nn ++ n'))


def response(name, guard, expression):
    return json.dumps(dict(output=name, when=guard, expect=expression))


def visible(item, body):
    sig = props.signature(item)
    return props.lean._definition('spec', sig.inputs, sig.outputs, body)


class TestProperty(unittest.TestCase):
    def check(self, item, spec, answer, status, kind=None):
        with TemporaryDirectory() as tmp:
            result = props.assess(Path(tmp), item, spec, answer)
            self.assertEqual(result['status'], status, result)
            if kind:
                self.assertEqual(result['kind'], kind)
            path = Path(tmp) / 'Properties.lean'
            self.assertEqual(path.exists(), status in {'partial', 'conflict'})
            if path.exists():
                ok, log = props.check.check_lean(path.read_text())
                self.assertTrue(ok, log)
            return result

    def test_public_only(self):
        prompt = props.prompt(SEQ | dict(secret='Private candidate.'), True)
        self.assertIn(SEQ['question'], prompt)
        self.assertNotIn('Private candidate.', prompt)
        self.assertNotIn(MACHINE['body'], prompt)

    def test_output_packing(self):
        spec = visible(COMB, 'p_stop ++ p_wax')
        for name, rhs in [('seal', 'p_wax'), ('lamp', 'p_stop')]:
            r = self.check(COMB, spec, response(name, {}, rhs), 'partial', 'semantic_comb')
            self.assertEqual((r['when'], r['output'], r['cycle']), ({}, name, None))
        self.check(COMB, spec, response('seal', {'stop': 1}, '0#3'), 'conflict')

    def test_reset_and_reachable_update(self):
        # The first released update agrees for any marking, but a direct
        # arbitrary-state check would reject it on old stamp = 1.
        for gate, expr, cycle, kind in [(1, '0#1', 0, 'semantic_reset'),
                                        (0, 'p_mark', 1, 'semantic_next')]:
            answer = response('stamp', {'wipe': gate}, expr)
            r = self.check(SEQ, MACHINE, answer, 'partial', kind)
            self.assertEqual(r['cycle'], cycle)
        self.check(SEQ, MACHINE, response('stamp', {'wipe': 1}, '1#1'), 'conflict')
        self.check(SEQ, MACHINE, response('stamp', {'wipe': 0}, '0#1'), 'conflict')
        self.check(SEQ, MACHINE, response('stamp', {'wipe': 0}, 'p_state'), 'unknown')
        self.check(SEQ, MACHINE, response('stamp', {'wipe': 0}, 'p_previous'), 'unknown')

    def test_visible_step(self):
        spec = visible(SEQ, 'if p_wipe = 1#1 then 0#1 else p_previous ^^^ p_mark')
        self.check(SEQ, spec, response('stamp', {'wipe': 0}, 'p_previous ^^^ p_mark'),
                   'partial', 'semantic_step')
        self.check(SEQ, spec, response('stamp', {'previous': 0}, 'p_mark'), 'unknown')

    def test_adversarial_or_vacuous(self):
        spec = visible(COMB, 'p_stop ++ p_wax')
        for answer in [
            response('seal', {'stop': 2}, 'p_wax'), response('seal', {'stop': -1}, 'p_wax'),
            response('seal', {'stop': True}, 'p_wax'), response('seal', {'ghost': 0}, 'p_wax'),
            response('seal', {'stop': 0, 'wax': 3}, '3#3'),
            response('seal', {}, 'p_seal'), response('wax', {}, 'p_wax'),
            response('seal', {}, '0#3\n#eval 1'), response('seal', {}, 'p_wax\nrun_meta foo'),
            '{"output":"seal","when":{"stop":0,"stop":1},"expect":"p_wax"}',
        ]:
            with self.subTest(answer=answer), patch.object(props.check, 'check_lean') as lean:
                self.check(COMB, spec, answer, 'unknown')
                lean.assert_not_called()
        self.check(COMB, spec, 'UNSUPPORTED', 'absent')

    def test_failed_lean_is_not_a_conflict(self):
        spec = visible(COMB, 'p_stop ++ p_wax')
        with patch.object(props.check, 'check_lean', return_value=(False, 'Lean proof timed out')):
            self.check(COMB, spec, response('seal', {}, 'p_wax'), 'unknown')
        self.check(COMB, spec, response('seal', {}, '0#1'), 'unknown')
        self.check(COMB, spec + '#eval 1\n', response('seal', {}, 'p_wax'), 'unknown')


if __name__ == '__main__':
    unittest.main()
