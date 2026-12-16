"""Small, offline checks of the compiler-only stopping policy."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import agent_a as agent
import agent_a_report as report


def sample(code):
    return dict(content=code, finish='stop', usage=dict(prompt_tokens=21, completion_tokens=4))


class TestLoop(unittest.TestCase):
    def test_repair_and_stop(self):
        io = agent.rtl.interface('module TopModule(input x, output y);')
        job = io, 'public prompt', sample('bad_name')
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(agent.bench_vev2, 'score', side_effect=AssertionError), \
                patch.object(agent.rtl, 'compile_lean', return_value='module'), \
                patch.object(agent.rtl, 'wrap', return_value='rtl candidate'), \
                patch.object(agent.batch, 'generate') as generate:
            generate.return_value = dict(model=agent.MODEL.model,
                choices=[dict(message=dict(content='p_x'), finish_reason='stop')],
                usage=dict(prompt_tokens=22, completion_tokens=2))
            steps = agent.trajectory('toy', job, Path(tmp), 5, agent.batch.SETTINGS)
            self.assertEqual([s['stage'] for s in steps], ['invalid_dsl', 'rtl'])
            generate.assert_called_once()
            self.assertIn('Unknown name: bad_name', generate.call_args.args[0][0]['content'])
            self.assertEqual(generate.call_args.kwargs['seed'], 1)
            self.assertEqual(generate.call_args.kwargs['temperature'], 1.0)
            self.assertEqual(generate.call_args.kwargs['max_tokens'], 8192)
            self.assertEqual(agent.trajectory('toy', job, Path(tmp), 5, agent.batch.SETTINGS), steps)
            generate.assert_called_once()

    def test_budget_includes_first_answer(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(agent.batch, 'generate') as generate:
            generate.return_value = dict(model=agent.MODEL.model,
                choices=[dict(message=dict(content='truncated'), finish_reason='length')],
                usage=dict(prompt_tokens=10, completion_tokens=8192))
            job = {}, 'question', dict(sample('x'), finish='length')
            steps = agent.trajectory('bad', job, Path(tmp), 5, agent.batch.SETTINGS)
            self.assertEqual([s['stage'] for s in steps], ['generation_limit'] * 5)
            self.assertEqual([c.kwargs['seed'] for c in generate.call_args_list], [1,2,3,4])

    def test_first_rtl_stops_regardless_of_correctness(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(agent.batch, 'generate') as generate, \
                patch.object(agent, 'compile_attempt', return_value=('rtl','')) as compile_one:
            (Path(tmp) / 'toy/round_1').mkdir(parents=True)
            (Path(tmp) / 'toy/round_1/Design.sv').write_text('example')
            steps = agent.trajectory('toy', ({}, 'q', sample('x')), Path(tmp), 5, agent.batch.SETTINGS)
            self.assertEqual(len(steps), 1)
            compile_one.assert_called_once()
            generate.assert_not_called()

    def test_score_rejects_partial_or_cherry_picked_trajectories(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(agent.bench_vev2, 'score') as score:
            path = Path(tmp)
            for stages in (['invalid_dsl'], ['rtl','rtl'], []):
                agent.batch.write_json(path/'frozen.json', dict(toy=[dict(stage=s) for s in stages]))
                with self.assertRaises(ValueError):
                    agent.score(path, dict(rounds=5, prompts={'toy': 'hash'}), 1)
            score.assert_not_called()

    def test_lean_error_and_infrastructure_error(self):
        io = agent.rtl.interface('module TopModule(input x, output y);')
        with tempfile.TemporaryDirectory() as tmp, patch.object(agent.rtl, 'compile_lean', return_value=None):
            folder = Path(tmp)
            (folder/'lean.log').write_text('Design.lean:5:4: error: Type mismatch')
            stage, error = agent.compile_attempt(sample('p_x'), io, folder)
            self.assertEqual(stage, 'lean_compile_fail')
            self.assertIn('Type mismatch', error)
            (folder/'lean.log').write_text('error: No space left on device')
            with self.assertRaises(RuntimeError):
                agent.compile_attempt(sample('p_x'), io, folder)


class TestReport(unittest.TestCase):
    def test_first_export_not_first_golden_success(self):
        samples = report.control()
        self.assertEqual(report.stats(samples)[-1]['passed'], 63)
        rows = [dict(row, prompt_tokens=1200) for group in samples.values() for row in group]
        self.assertEqual(report.analyze(rows)['gained'], [])
        wrong = next(r for r in rows if r['verdict'] == 'mismatch' and r['round'] == 1)
        with self.assertRaisesRegex(ValueError, 'after first RTL'):
            report.analyze(rows + [dict(wrong, round=2, verdict='pass')])
        with self.assertRaises(ValueError):
            report.analyze(rows[:-1])
        with self.assertRaisesRegex(ValueError, 'Round one differs'):
            report.analyze([dict(rows[0], tokens=rows[0]['tokens'] + 1)] + rows[1:])


if __name__=='__main__':
    unittest.main()
