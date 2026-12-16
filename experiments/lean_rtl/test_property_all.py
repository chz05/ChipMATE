"""Synthetic tests for the full-suite math-spec protocol. No endpoint or benchmark scoring."""
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

import property_all as suite
from property_vectors import parse_cases


class TestPropertyAll(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.io = suite.rtl.interface('module Top(input [2:0] x, output [2:0] y);')

    def test_mixed_outputs_after_an_edge(self):
        io = suite.rtl.interface('module Top(input clk, input [2:0] x, output [2:0] a, output [2:0] b);')
        rows = [[4, None, None], [5, 5, 5], [3, 3, 3], [0, 0, 0]]
        cases = parse_cases(json.dumps(dict(rows=rows)), io)
        held = suite.held_cases(cases, io)
        self.assertEqual(len(held), 3)
        self.assertEqual(held[0], dict(inputs=[[4], [5], [5]], expected=[None, None, 45]))
        body = '(Signal.register 0#3 p_x) ++ p_x'
        self.assertEqual(suite.pilot.property_lean.check(body, io, held, self.folder)['status'], 'pass')
        # Reading the following stimulus too early would corrupt the feedthrough.
        self.assertEqual(suite.pilot.property_lean.check(body, io, cases, self.folder)['status'], 'fail')

    def test_blind_prompt_and_full_repair_budget(self):
        public = 'Public question placeholder'
        raw = json.dumps(dict(timing='combinational', state='none', outputs='y equals x',
                              uncertainties='none'))
        requests = {}
        def generate(messages, **kwargs):
            self.assertEqual(len(messages), 1)
            self.assertNotIn('tools', kwargs)
            seed = kwargs['seed']
            requests[seed] = messages[0]['content']
            answer = {7: 'bad', 8: '{"rows":[[0,0],[2,2],[7,7]]}', 9: raw}.get(seed, 'p_x')
            return dict(model=suite.pilot.MODEL.model, usage=dict(prompt_tokens=800, completion_tokens=80),
                        choices=[dict(finish_reason='stop', message=dict(content=answer))])

        def build(ans, io, where):
            if int(where.name) < 2:
                return 'invalid_dsl', 'mock diagnostic'
            (where/'Design.sv').write_text('synthetic')
            return 'rtl', ''

        def check(ans, io, cases, where):
            self.assertEqual(cases, parse_cases('{"rows":[[0,0],[2,2],[7,7]]}', io))
            return 'fail', [dict(cycle=0, observed=1, expected=0)]

        with patch.object(suite.batch, 'generate', side_effect=generate), \
             patch.object(suite.batch, 'collect', side_effect=AssertionError), \
             patch.object(suite.pilot.agent_review, 'build', side_effect=build), \
             patch.object(suite.pilot, 'inspect_candidate', side_effect=check):
            record = suite.trajectory((public, self.io), self.folder, False)
            self.assertEqual(list(requests), [7, 8, 9, 0, 1, 2, 3, 4, 5, 6])
            self.assertEqual(record['selected'], 2)
            self.assertIsNone(record['trace']['verified'])
            for i in (7, 8, 9):
                self.assertIn(public, requests[i])
                self.assertNotIn('y equals x', requests[i])
                self.assertNotIn('mock diagnostic', requests[i])
            self.assertIn('y equals x', requests[0])
            self.assertNotIn(public, requests[0])
            self.assertNotIn('counterexamples', requests[0])
            self.assertIn('counterexamples', requests[3])
            with patch.object(suite.batch, 'generate', side_effect=AssertionError):
                self.assertEqual(suite.trajectory((public, self.io), self.folder, True), record)

    def test_zero_is_a_valid_seed_and_no_candidate_is_a_failure(self):
        contract = dict(text=None, calls=[])
        with patch.object(suite.pilot, 'claims', return_value=dict(cases=[], calls=[])), \
             patch.object(suite.pilot, 'contract', return_value=contract):
            for i, (first, verified, selected) in enumerate([(0, None, 0), (0, 0, 0), (1, 5, 5), (None, None, None)]):
                trace = dict(first=first, verified=verified, calls=[])
                dest = self.folder/str(i)
                dest.mkdir()
                with patch.object(suite.pilot, 'design', return_value=trace) as design:
                    row = suite.trajectory(('Question', self.io), dest, True)
                    self.assertEqual(design.call_args.args[:3], ('Question', self.io, []))
                    self.assertEqual(row['selected'], selected)

    def test_reject_extra_payload_and_prompt_drift(self):
        task = dict(header=self.io['header'], question='demo')
        digest = suite.batch.digest(suite.rtl.prompt('demo', self.io).encode())
        with patch.object(suite, 'read', return_value=dict(prompts={'toy': {'demo': digest}})), \
             patch.object(suite.batch, 'SIZES', {'toy': 1}):
            self.assertIn('toy/demo', suite.public_jobs({'toy/demo': task}))
            for update in [dict(ref='gold'), dict(question='drift'), dict(header=task['header']+' body;')]:
                with self.assertRaises(ValueError):
                    suite.public_jobs({'toy/demo': dict(task, **update)})


if __name__ == '__main__':
    unittest.main()
