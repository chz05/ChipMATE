"""Synthetic generation, missing-cache and audit checks with no network access."""
from contextlib import ExitStack
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import inkling_pair as ink
from inkling_pair import pair, run
from test_paired_agents import HEADER, VERILOG, LEAN


class TestInkling(unittest.TestCase):
    def test_matched_run(self):
        key = 'demo/sum'
        data = {key: dict(question='Sum.', header=HEADER)}
        with ExitStack() as stack:
            base = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
            source, out = base / 'source', base / 'new'
            token = base / 'key'
            token.write_text('test')
            stack.enter_context(patch.dict(ink.os.environ, VLLM_KEY_FILE=str(token),
                                           V_PORTS='1', L_PORTS='2'))
            stack.enter_context(patch.object(ink.compat, 'OUT', source))
            stack.enter_context(patch.object(run, 'SIZES', {'demo': 1}))
            stack.enter_context(patch.object(pair, 'public', return_value=data))
            stack.enter_context(ink.adapter())
            q = pair.prompts.build_v_prompt('Sum.\n\nRequired module interface:\n'+HEADER, 0, [], '')
            digest = hashlib.sha256()
            for j in range(3):
                path = source / 'first' / key / f'v{j}.json'
                path.parent.mkdir(exist_ok=True, parents=True)
                payload = dict(model=pair.MODELS['V'][0], seed=42+j,
                               messages=[dict(role='user', content=q)], **pair.PARAMS)
                pair.seal(path, dict(payload=payload, tokens=41, finish='stop',
                                     content=f'```verilog\n{VERILOG}\n```'))
                digest.update(f'{key}/v{j}.json'.encode() + b'\0' + hashlib.sha256(path.read_bytes()).digest())
            stack.enter_context(patch.object(ink, 'INITIAL_SHA', digest.hexdigest()))
            cfg = ink.config(data)
            self.assertEqual(cfg['checkpoints']['L'], list(ink.MODEL))
            ink.seed_pool(out, data)
            calls = []

            def fake(agent, port, payload):
                if payload is None:
                    return dict(data=[dict(id=agent.name, root=agent.name, max_model_len=32768)])
                self.assertEqual(port, 2)
                self.assertEqual(payload['reasoning_effort'], 'none')
                calls.append(payload['seed'])
                reply = dict(message=dict(content=LEAN), finish_reason='stop')
                return dict(model=agent.name, choices=[reply], usage=dict(completion_tokens=42))

            stack.enter_context(patch.object(ink.Inference, 'request', fake))
            run.generate(out, data, cfg, 1)
            run.verify(out, data, cfg)
            run.generate(out, data, cfg, 1)
            self.assertEqual(sorted(calls), [51, 52, 53])
            path = out / 'lean' / key / 'turn_0/r0.json'
            row = pair.read(path)
            row['payload']['reasoning_effort'] = 'high'
            pair.pr.batch.write_json(path, row)
            with self.assertRaisesRegex(ValueError, 'Invalid Inkling'):
                run.verify(out, data, cfg)
            (out / 'first' / key / 'v0.json').write_text('{}')
            with self.assertRaises((KeyError, ValueError)):
                ink.verify_pool(out / 'first', data)


class TestScores(unittest.TestCase):
    def test_denominators_and_pairing(self):
        import inkling_report as report

        rows = [dict(task=key, first=a, goedel=b, inkling=b, turns=3, exact_agreement=0)
                for key, (a, b) in sorted(report.baseline().items())]
        good = next(r for r in rows if r['inkling'] == 'pass')
        bad = next(r for r in rows if r['inkling'] != 'pass')
        good['inkling'], bad['inkling'] = 'no_submission', 'pass'
        res = report.summarize(rows)['combined']
        self.assertEqual(res['tasks'], 297)
        self.assertEqual(res['rates'], dict(first='64.65%', goedel='67.34%', inkling='67.34%'))
        self.assertEqual((res['gained_vs_goedel'], res['lost_vs_goedel']), (1, 1))
        with self.assertRaises(ValueError):
            report.summarize(rows[1:])

    def test_diagnostic(self):
        import inkling_report as report
        header = 'task,length_4096,empty_4096,runnable_4096,length_8192,empty_8192,runnable_8192\n'
        with patch.object(report, 'baseline', return_value={'cvdp/a': ('pass', 'pass')}):
            result = report.diagnostic((header+'cvdp/a,1,1,0,0,0,1\n').encode())
            self.assertEqual((result['tasks'], result['runnable_4096'], result['runnable_8192']),
                             (1, 0, 1))
            with self.assertRaises(ValueError):
                report.diagnostic((header+'cvdp/a,1,1,1,0,0,1\n').encode())

    def test_compiler_review_rejects_other_designs(self):
        import inkling_compile_check as check
        with self.assertRaisesRegex(ValueError, 'Unrecognized candidate'):
            check.diagnose(VERILOG)
