"""Exercise the full prompt chain and stopping policy without a model or hidden tests."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import plan_review as pr

SPEC = 'Copy datum x to output y (task sentinel).'
MATH = json.dumps(dict(timing='combinational', state='none',
                       outputs='y equals x (math sentinel)', uncertainties='none'))
PLAN = 'Connect x directly to y (plan sentinel).'
FIX = 'FIX\nTRACE: x=1\nEXPECTED: y=1\nACTUAL: y=0\n```lean\np_x\n```'


class TestPlan(unittest.TestCase):
    def trial(self, *replies, math=MATH, plan=PLAN):
        io = pr.rtl.interface('module TopModule(input x, output y);')
        model = pr.MODEL.model
        outputs = [dict(model=model, usage=dict(completion_tokens=20, prompt_tokens=150),
                        choices=[dict(finish_reason='stop', message=dict(content=answer))])
                   for answer in (math, plan, *replies)]

        def build(ans, io, folder):
            body = ans['content'].strip().removeprefix('```lean\n').removesuffix('\n```')
            if body == 'bad':
                return 'invalid_dsl', 'sample error'
            (folder/'Design.lean').write_text('Lean artifact ' + body)
            (folder/'Design.sv').write_text('RTL artifact ' + body)
            return 'rtl', ''

        with tempfile.TemporaryDirectory() as root, patch.object(pr.batch, 'collect', side_effect=AssertionError), \
                patch.object(pr.agent_review, 'build', side_effect=build), \
                patch.object(pr.batch, 'generate', side_effect=outputs) as gen:
            path = Path(root)
            row = pr.trajectory(SPEC, io, path/'run')
            self.assertEqual(gen.call_count, len(outputs))
            self.assertEqual(row, pr.trajectory(SPEC, io, path/'replay', path/'run'))
            self.assertEqual(gen.call_count, len(outputs))
            for request in gen.call_args_list:
                self.assertNotIn('tools', request.kwargs)
                self.assertEqual(request.kwargs['max_tokens'], 8192)
                self.assertEqual(request.kwargs['model'], model)
            self.prompts = [c.args[0][0]['content'] for c in gen.call_args_list]
            return row

    def test_joint_review_and_recheck(self):
        row = self.trial('zero', FIX, 'KEEP')
        self.assertEqual((row['first'], row['selected']), (3, 4))
        self.assertIn('math sentinel', self.prompts[1])
        self.assertIn('math sentinel', self.prompts[2])
        self.assertIn('plan sentinel', self.prompts[2])
        for prompt, body in zip(self.prompts[3:], ('zero', 'p_x'), strict=True):
            self.assertIn(SPEC, prompt)
            self.assertIn('Lean artifact '+body, prompt)
            self.assertIn('RTL artifact '+body, prompt)
            self.assertNotIn('math sentinel', prompt)
            self.assertNotIn('plan sentinel', prompt)

    def test_fallback(self):
        for reply, why in [('UNKNOWN','unknown'), ('I think this is OK','invalid'), (FIX, 'repeated_design')]:
            row = self.trial('zero', FIX, reply)
            self.assertEqual((row['first'], row['selected'], row['stop']), (3, 3, why))
        row = self.trial('zero', FIX.replace('p_x', 'bad'), 'bad')
        self.assertEqual((row['selected'], row['stop']), (3, 'fix_build_failed'))
        row = self.trial('zero', FIX.replace('p_x', 'bad'), 'p_x', 'KEEP')
        self.assertEqual(row['selected'], 5)

    def test_invalid_preprocessing_and_build_exhaustion(self):
        row = self.trial(*(['bad']*8), math='bad math', plan='')
        self.assertEqual([c['stage'] for c in row['calls'][:2]], ['math_fallback', 'plan_fallback'])
        self.assertEqual(row['calls'][4]['action'], 'restart')
        self.assertIn(SPEC, self.prompts[2])
        self.assertNotIn('bad math', self.prompts[2])
        self.assertIsNone(row['selected'])
        self.assertEqual(row['stop'], 'build_limit')

    def test_budget_includes_preprocessing_and_unconfirmed_edits(self):
        row = self.trial(*(['bad']*7), 'zero', *(FIX.replace('p_x','body'+str(i)) for i in range(10)))
        self.assertEqual(len(row['calls']), 20)
        self.assertEqual({c['seed'] for c in row['calls']}, set(range(20)))
        self.assertEqual((row['selected'], row['stop']), (10, 'review_limit'))

    def test_live_sparkle_build_with_stubbed_model(self):
        io = pr.rtl.interface('module TopModule(input x, output y);')
        outputs = [dict(model=pr.MODEL.model, usage=dict(completion_tokens=20, prompt_tokens=150),
                        choices=[dict(finish_reason='stop', message=dict(content=answer))])
                   for answer in (MATH, PLAN, 'Signal.pure 0#1', FIX, 'KEEP')]
        with tempfile.TemporaryDirectory() as root, patch.object(pr.batch,'generate',side_effect=outputs):
            path = Path(root)
            row = pr.trajectory(SPEC, io, path)
            self.assertEqual((row['first'],row['selected']), (3,4))
            for i in (3,4):
                msg = (path/f'round_{i+1}'/'prompt.txt').read_text()
                for f in ('Design.lean','Design.sv'):
                    self.assertIn((path/f'round_{i}'/f).read_text(), msg)


if __name__ == '__main__':
    unittest.main()
