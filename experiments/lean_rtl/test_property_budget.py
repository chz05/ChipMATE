"""Budget extension tests with synthetic failures and repairs."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import property_budget as b


class Budget(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.io = b.rtl.interface('module Top (input [1:0] x, output [1:0] y);')
        self.public = ('Copy x to y', self.io)
        self.enterContext(patch.object(b, 'verify_calls'))

    def extend(self, first, history, builds, checks):
        row = dict(selected=first, contract=dict(text=None, calls=[{}]),
                   claims=dict(cases=[{}], calls=[{}, {}]),
                   trace=dict(first=first, verified=None, calls=history))
        calls = []
        self.enterContext(patch.object(b, 'choices', return_value=(first, None)))
        self.enterContext(patch.object(b, 'resume_prompt', return_value=('diagnostics', [])))

        def answer(messages, **kwargs):
            calls.append(kwargs['seed'])
            return dict(model=b.pilot.MODEL.model, usage=dict(prompt_tokens=20, completion_tokens=10),
                        choices=[dict(finish_reason='stop', message=dict(content='p_x'))])

        def build(ans, io, path):
            if int(path.name) in builds:
                (path/'Design.sv').write_text('synthetic')
                return 'rtl', ''
            return 'invalid_dsl', 'mock'

        self.enterContext(patch.object(b.batch, 'generate', side_effect=answer))
        self.enterContext(patch.object(b.pilot.agent_review, 'build', side_effect=build))
        self.enterContext(patch.object(b.pilot, 'inspect_candidate', side_effect=checks))
        frozen = b.extend(self.public, self.root/'old', row, self.root/'new', False)
        self.assertEqual([c['seed'] for c in frozen['extra']], calls)
        return frozen, calls

    def test_full_budget_and_no_duplicate_seeds(self):
        row, calls = self.extend(None, [dict(seed=i, stage='invalid_dsl') for i in range(3)],
                                 {14, 19}, [('fail', [dict(cycle=1)]), ('pass', [])])
        self.assertEqual(calls, [10, 11, 12, 13, 14, 3, 4, 5, 6, 15, 16, 17, 18, 19])
        self.assertEqual((row['first'], row['verified'], row['selected']), (14, 19, 19))

    def test_retry_only_after_real_mismatch_and_preserve_zero(self):
        history = [dict(seed=i, stage='rtl', check='fail') for i in [0, 3, 4, 5, 6]]
        row, calls = self.extend(0, history, set(), [])
        self.assertEqual(calls, [15, 16, 17, 18, 19])
        self.assertEqual(row['selected'], 0)

    def test_early_stops(self):
        for check in ('unknown', 'no_claims', 'pass'):
            self.assertIsNone(b.next_seed(dict(seed=0, stage='rtl', check=check), 0))
        self.assertIsNone(b.next_seed(dict(seed=6, stage='keep'), 0))
        self.assertIsNone(b.next_seed(dict(seed=14, stage='invalid_dsl'), None))
        self.assertEqual(b.next_seed(dict(seed=14, stage='rtl', check='fail'), 14), 3)
        self.assertEqual(b.next_seed(dict(seed=6, stage='invalid_dsl'), 1), 15)

    def test_resume_last_failure_includes_measured_disagreement(self):
        for n in (0, 6):
            (self.root/str(n)).mkdir()
        (self.root/'6/response.json').write_text(json.dumps(dict(content='previous answer')))
        (self.root/'0/check.json').write_text(json.dumps(dict(status='fail', actual=[[0]])))
        calls = [dict(seed=0, stage='rtl', mismatches=1), dict(seed=6, stage='invalid_dsl')]
        cases = [dict(inputs=[[1]], expected=[1])]
        with patch.object(b.pilot.agent_review, 'build', return_value=('invalid_dsl', 'build error')):
            msg, evidence = b.resume_prompt('original', self.root, self.io, 0, cases, calls)
        self.assertEqual(evidence, [dict(inputs=[[1]], cycle=0, expected=1, observed=0)])
        self.assertIn(str(evidence), msg)
        self.assertIn('build error', msg)


if __name__ == '__main__':
    unittest.main()
