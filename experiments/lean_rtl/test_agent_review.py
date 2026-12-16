"""Offline tests for the shared ten-call budget and specification review."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import agent_review as ar
import rtlflow


FIX = 'FIX\nTRACE: x=1\nEXPECTED: y=1\nACTUAL: y=0\n```lean\np_x\n```'
ORIGINAL = 'Signal.pure 0#1'
KEY = 'vev2/toy'


class TestReview(unittest.TestCase):
    def run_loop(self, first, *answers):
        model = ar.batch.CHECKPOINTS['bf16'].model
        io = rtlflow.interface('module TopModule(input x, output y);')
        prompt = rtlflow.prompt('The output y must equal input x.', io)
        usage = dict(prompt_tokens=35, completion_tokens=12)
        initial = dict(model=model, content=first, finish='stop', seed=0, temperature=1.0, usage=usage)
        calls = [dict(model=model, usage=usage, choices=[
            dict(message=dict(content=text), finish_reason='stop')]) for text in answers]
        built = []

        def build(answer, ports, folder):
            body = answer['content']
            built.append(body)
            if 'bad' in body:
                return 'lean_compile_fail', 'Repeated diagnostic'
            (folder / 'Design.sv').write_text('compiled ' + body)
            return 'rtl', ''

        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch.object(ar, 'build', side_effect=build), \
                patch.object(ar.batch, 'collect', side_effect=AssertionError), \
                patch.object(ar.batch, 'generate', side_effect=calls) as generate:
            result = ar.trajectory(KEY, (io, prompt, initial), self.out, ar.batch.SETTINGS)
            ar.batch.write_json(self.out / 'frozen.json', {KEY: result})
            self.config = dict(prompts={KEY: ar.batch.digest(prompt.encode())},
                               first_sha256={KEY: ar.base.sha(self.out / KEY / 'round_1/response.json')})
            requests = generate.call_args_list
            self.assertEqual([c.kwargs['seed'] for c in requests], list(range(1, len(answers)+1)))
            for c in requests:
                self.assertEqual(c.kwargs['model'], model)
                self.assertEqual(c.kwargs['max_tokens'], 8192)
                self.assertEqual(c.kwargs['temperature'], 1.0)
                self.assertNotIn('tools', c.kwargs)
            actions = [s['action'] for s in result['steps']]
            self.assertEqual(len(actions), len(answers)+1)
            return result['selected'], actions, [c.args[0][0]['content'] for c in requests], built

    def test_budget_counts_initial_and_stops_before_eleventh_call(self):
        self.assertEqual(ar.LIMIT, 10)
        for final, expected in [('bad', None), (ORIGINAL, 10)]:
            with self.subTest(final=final):
                selected, actions, _, _ = self.run_loop('bad', *(['bad'] * 8), final)
                self.assertEqual(selected, expected)
                self.assertNotIn('review', actions)
        selected, actions, _, _ = self.run_loop('bad', *(['bad'] * 7), ORIGINAL, FIX)
        self.assertEqual(actions[-1], 'review')
        self.assertEqual(selected, 10)

    def test_repeated_diagnostic_starts_over_without_carrying_error(self):
        selected, actions, prompts, _ = self.run_loop('bad1', 'bad2', ORIGINAL, 'KEEP')
        self.assertEqual(actions, ['initial', 'repair', 'restart', 'review'])
        self.assertEqual(selected, 3)
        self.assertIn('Repeated diagnostic', prompts[0])
        self.assertNotIn('Repeated diagnostic', prompts[1])
        self.assertNotIn('bad2', prompts[1])

    def test_review_can_replace_saved_candidate(self):
        selected, actions, prompts, built = self.run_loop(ORIGINAL, FIX)
        self.assertEqual(actions, ['initial', 'review'])
        self.assertEqual(selected, 2)
        self.assertIn('<candidate>\n' + ORIGINAL + '\n</candidate>', prompts[0])
        for phrase in ('The output y must equal input x.', 'KEEP', 'UNKNOWN', 'FIX',
                       'progress', 'handshake', 'output clock transition', 'permanently blocked'):
            self.assertIn(phrase, prompts[0])
        self.assertEqual(len(built), 2)
        self.assertIn('p_x', built[1])
        self.assertNotIn('TRACE:', built[1])

    def test_lint_checks_only_candidate_and_separates_environment_failure(self):
        with patch.object(ar.base, 'compile_attempt', return_value=('rtl', '')), \
                patch.object(ar.subprocess, 'run') as lint:
            result = lint.return_value
            result.returncode = 0
            self.assertEqual(ar.build({}, {}, Path('.')), ('rtl', ''))
            self.assertEqual(lint.call_args.args[0], ['iverilog', '-g2012', '-t', 'null', 'Design.sv'])
            result.returncode, result.stderr, result.stdout = 1, 'Design.sv: syntax error', ''
            self.assertEqual(ar.build({}, {}, Path('.')), ('lint_fail', result.stderr))
            result.stderr = 'No space left on device'
            with self.assertRaises(RuntimeError):
                ar.build({}, {}, Path('.'))

    def test_blank_separator_before_single_replacement(self):
        for gap in ('\n', '\n  \n'):
            self.assertEqual(ar.parse_review(FIX.replace('```lean', gap + '```lean')), ('FIX', 'p_x'))
        for extra in ('unrelated text\n', '```lean\np_x\n```\n'):
            self.assertEqual(ar.parse_review(FIX.replace('```lean', extra + '```lean')), ('INVALID', ''))

    def test_keep_uncertain_or_invalid_preserves_candidate(self):
        for reply in ('KEEP', 'UNKNOWN', 'unsupported', FIX.replace('TRACE: x=1\n', ''),
                      FIX.replace('ACTUAL: y=0', 'ACTUAL: y=1')):
            with self.subTest(reply=reply):
                selected, actions, _, built = self.run_loop(ORIGINAL, reply)
                self.assertEqual(actions, ['initial', 'review'])
                self.assertEqual(selected, 1)
                self.assertEqual(built, [ORIGINAL])

    def test_failed_rebuild_rolls_back_without_another_attempt(self):
        selected, actions, _, built = self.run_loop(ORIGINAL, FIX.replace('p_x', 'bad'))
        self.assertEqual(actions, ['initial', 'review'])
        self.assertEqual(len(built), 2)
        self.assertEqual(selected, 1)

    def test_offline_score_uses_only_frozen_selection(self):
        for answers, body in [((ORIGINAL, FIX), 'p_x'), ((ORIGINAL, FIX.replace('p_x', 'bad')), ORIGINAL),
                              (('bad',) * 10, None)]:
            with self.subTest(body=body):
                _, actions, _, _ = self.run_loop(*answers)
                grade = Mock(return_value='pass')
                task = {'id': 'toy'}
                groups = {'vev2': [('vev2', task, None, None, grade)]}
                with patch.object(ar.batch, 'collect', return_value=groups), \
                        patch.object(ar.batch, 'SIZES', {'vev2': 1}), \
                        patch('builtins.print'), \
                        patch.object(ar.batch, 'generate', side_effect=AssertionError):
                    ar.score(self.out, self.config, 1)
                verdicts = ar.base.read(self.out / 'verdicts.json')
                if body is None:
                    self.assertNotIn('review', actions)
                    grade.assert_not_called()
                    self.assertEqual(verdicts, {KEY: 'no_design'})
                else:
                    grade.assert_called_once_with(task, 'compiled ' + body, self.out / 'evaluation' / KEY)
                    self.assertEqual(verdicts, {KEY: 'pass'})

    def test_offline_score_rejects_tampering_before_grading(self):
        for change in ('selection', 'repair prompt', 'review prompt'):
            with self.subTest(change=change):
                self.run_loop('bad', ORIGINAL, FIX)
                freeze = self.out / 'frozen.json'
                traces = ar.base.read(freeze)
                if change == 'selection':
                    traces[KEY]['selected'] = 2
                else:
                    # Even consistent file hashes must not bypass reconstruction of the request.
                    n = 2 if change == 'repair prompt' else 3
                    folder = self.out / KEY / f'round_{n}'
                    (folder / 'prompt.txt').write_text('unexpected input')
                    digest = ar.base.sha(folder / 'prompt.txt')
                    traces[KEY]['steps'][n-1]['prompt'] = digest
                    record = folder / 'compile.json'
                    ar.batch.write_json(record, dict(ar.base.read(record), prompt=digest))
                ar.batch.write_json(freeze, traces)
                with patch.object(ar.batch, 'collect', side_effect=AssertionError), \
                        self.assertRaisesRegex(ValueError, 'Invalid selection|Changed prompt|Changed review context'):
                    ar.score(self.out, self.config, 1)


if __name__ == '__main__':
    unittest.main()
