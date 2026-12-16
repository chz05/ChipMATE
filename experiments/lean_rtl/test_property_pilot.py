"""Small offline checks with scripted answers. No real benchmark or inference."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import property_pilot as pilot
from property_score import choices, score
from property_vectors import parse_cases


class TestPilot(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.io = pilot.rtl.interface('module Top(input [1:0] x, output [1:0] y);')
        self.text = json.dumps(dict(rows=[[n, n] for n in range(4)]))
        self.cases = parse_cases(self.text, self.io)

    def test_ranges_duplicates_and_initial_state(self):
        for text in ('{}', '[]', 'garbage', '{"rows":[[0,1],[0,0],[2,2],[3,3]]}',
                     '{"rows":[[0,1],[0,1],[2,2]]}', self.text.replace('3, 3', '4, 3'),
                     self.text.replace('2, 2', 'true, 2'), self.text.replace('1, 1', '1, "x"')):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_cases(text, self.io)
        io = pilot.rtl.interface('module Top(input clk, input x, output a, output b);')
        rows = dict(rows=[[1, 0, 1], [0, 1, 0], [1, 0, 1], [1, 1, 1]])
        self.assertEqual(parse_cases(json.dumps(rows), io)[0]['expected'], [None, 1, 2, 1, 3])

    def script(self, *answers):
        replies = [dict(model=pilot.MODEL.model, usage=dict(prompt_tokens=1200, completion_tokens=50),
                        choices=[dict(finish_reason='stop', message=dict(content=v))]) for v in answers]
        return self.enterContext(patch.object(pilot.batch, 'generate', side_effect=replies))

    def test_sampling_after_each_input_edge(self):
        io = pilot.rtl.interface('module Top(input clk, input x, output y);')
        cases = parse_cases('{"rows":[[1,1],[0,0],[1,1],[0,0]]}', io)
        self.assertEqual(cases[0]['inputs'], [[1], [0], [1], [0], [0]])
        self.assertEqual(cases[0]['expected'], [None, 1, 0, 1, 0])
        result = pilot.property_lean.check('Signal.register 0#1 p_x', io, cases, self.root)
        self.assertEqual(result['status'], 'pass')

    def test_independent_claims_retry(self):
        script = self.script('invalid', self.text)
        record = pilot.claims('public only', self.io, self.root, False)
        self.assertEqual(record['cases'], self.cases)
        self.assertEqual([c['seed'] for c in record['calls']], [7, 8])
        for call in script.call_args_list:
            self.assertEqual(len(call.args[0]), 1)
            self.assertNotIn('leanCircuit', call.args[0][0]['content'])
            self.assertIn('public only', call.args[0][0]['content'])

    def test_actual_lean_counterexample_and_replay(self):
        spec = 'Output equals the two-bit input.'
        script = self.script('Signal.pure 0#2', 'p_x')
        with patch.object(pilot.bench_vev2, 'score', side_effect=AssertionError):
            run = pilot.design(spec, self.io, self.cases, self.root, False)
            self.assertEqual(choices(self.root, 'original', run), (0, 3))
            self.assertEqual([c['seed'] for c in run['calls']], [0, 3])
            self.assertEqual([c['check'] for c in run['calls']], ['fail', 'pass'])
            self.assertNotIn('<counterexamples>', script.call_args_list[0].args[0][0]['content'])
            self.assertIn('"expected": 1, "observed": 0', script.call_args_list[1].args[0][0]['content'])
            self.assertEqual(run, pilot.design(spec, self.io, self.cases, self.root, True))
            self.assertEqual(script.call_count, 2)
            (self.root/'3/Design.sv').write_text('changed')
            with self.assertRaises(ValueError):
                choices(self.root, 'original', run)

    def test_frozen_selection_precedes_reference_simulation(self):
        requests = []
        k = 'toy'
        tasks = {k: ('Copy x to y.', self.io)}
        ref = 'module RefModule(input [1:0] x, output [1:0] y); assign y=x; endmodule'
        contract = json.dumps(dict(timing='combinational', state='none', outputs='y = x', uncertainties='none'))

        def reply(messages, **kwargs):
            msg = messages[0]['content']
            self.assertNotIn('RefModule', msg)
            requests.append(msg)
            response = {7:self.text, 9:contract, 0:'p_x'}[kwargs['seed']]
            return dict(model=pilot.MODEL.model, usage=dict(prompt_tokens=700, completion_tokens=20),
                        choices=[dict(finish_reason='stop', message=dict(content=response))])

        def build(ans, io, where):
            (where / 'Design.sv').write_text('module Top(input [1:0] x, output [1:0] y); assign y=x; endmodule')
            return 'rtl', ''

        pilot.seal(self.root / 'manifest.json', pilot.manifest(tasks))
        with patch.object(pilot.batch, 'verify_service'), patch.object(pilot.batch, 'generate', side_effect=reply), \
             patch.object(pilot.agent_review, 'build', side_effect=build), \
             patch.object(pilot.bench_vev2, 'score', side_effect=AssertionError), \
             patch.object(pilot, 'inspect_candidate', return_value=('pass', [])):
            pilot.generate(tasks, self.root, 'pilot', 2, False)
            pilot.generate(tasks, self.root, 'variants', 2, False)
        self.assertEqual(len(requests), 5)
        with patch.object(pilot.batch, 'generate', side_effect=AssertionError), \
             patch.object(pilot.bench_vev2, 'tasks', return_value=[dict(id=k, header=self.io['header'], ref=ref)]):
            score(self.root, 1)
            self.assertEqual(set(pilot.read(self.root/'scores.json')[k].values()), {'pass'})
            self.assertEqual(pilot.read(self.root/'reference_check.json')[k]['matched'], 4)
            (self.root/'properties.json').write_text('{}')
            with self.assertRaisesRegex(ValueError, 'Frozen input mismatch'):
                score(self.root, 1)

    def test_budget_without_first_build(self):
        self.script(*['bad'] * 3)
        run = pilot.design('spec', self.io, self.cases, self.root, False)
        self.assertEqual(choices(self.root, 'original', run), (None, None))
        self.assertEqual(len(run['calls']), 3)

    def test_unverified_is_not_a_pass(self):
        def build(ans, io, where):
            (where / 'Design.sv').write_text('synthetic')
            return 'rtl', ''
        self.script('p_x', 'KEEP', 'p_x', 'p_x')
        with patch.object(pilot.agent_review, 'build', side_effect=build), \
             patch.object(pilot, 'inspect_candidate', side_effect=[('fail', [dict(cycle=1)]), ('no_claims', [])]):
            for name, cases in [('original', self.cases), ('structured', []), ('clean', None)]:
                run = pilot.design('spec', self.io, cases, self.root/name, False)
                self.assertEqual(choices(self.root/name, name, run), (0, None))

    def test_budget_with_failed_repairs(self):
        def build(ans, io, where):
            (where / 'Design.sv').write_text('synthetic')
            return 'rtl', ''
        self.script(*['p_x'] * 5)
        with patch.object(pilot.agent_review, 'build', side_effect=build), \
             patch.object(pilot, 'inspect_candidate', return_value=('fail', [dict(cycle=1)])):
            run = pilot.design('spec', self.io, self.cases, self.root, False)
            self.assertEqual(choices(self.root, 'original', run), (0, None))
            self.assertEqual([c['seed'] for c in run['calls']], [0, 3, 4, 5, 6])


if __name__ == '__main__':
    unittest.main()
