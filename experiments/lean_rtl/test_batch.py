"""Offline tests with synthetic fixtures. Does not invoke a model or a benchmark question."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import batch
import client
import bench_vev2
import report
from sparkle_tutorial import EXAMPLES, TUTORIAL
from rtlflow import body_from, compile_lean, interface, lean_source, prompt, wrap


class TestBatch(unittest.TestCase):
    def test_declared_dtype(self):
        nested = {'text_config': {'torch_dtype': 'bfloat16'}}
        self.assertEqual(client.declared_dtype(nested), 'bfloat16')
        self.assertEqual(client.declared_dtype(dict(nested, dtype='float16')), 'float16')
        self.assertEqual(client.declared_dtype(dict(nested, torch_dtype='float32')), 'float32')
        self.assertIsNone(client.declared_dtype({'text_config': None}))

    def test_checkpoint_routing(self):
        served = {'fp8': 'Goedel-Prover-V3', 'bf16': 'Goedel-Prover-V3',
                  'pythagoras_bf16': 'Pythagoras-Prover-32B',
                  'oprover_bf16': 'OProver-32B',
                  'seed_coder_bf16': 'Seed-Coder-8B-Instruct'}
        for key, model in served.items():
            with self.subTest(key=key), tempfile.TemporaryDirectory() as tmp:
                selected = batch.CHECKPOINTS[key]
                self.assertEqual(selected.model, model)
                root = Path(tmp)/selected.repository.split('/')[1]
                root.mkdir()
                def fixture(dtype):
                    return {
                        'fp8': {'quantization_config': {'quant_method': 'fp8'}},
                        'bf16': {'text_config': {'dtype': dtype}},
                        'pythagoras_bf16': {'dtype': dtype},
                        'oprover_bf16': {'torch_dtype': dtype},
                        'seed_coder_bf16': {'torch_dtype': dtype},
                    }[key]

                config = fixture('bfloat16')
                (root/'config.json').write_text(json.dumps(config))
                entry = {'id': model, 'root': str(root)}
                with patch.dict(os.environ, MODEL_ROOT=str(root)), patch.object(
                        client, 'request', return_value={'data':[entry]}):
                    client.verify_service(selected.precision, model=model)
                    if selected.precision == 'bf16':
                        for bad in ({}, fixture('float16')):
                            (root/'config.json').write_text(json.dumps(bad))
                            with self.assertRaisesRegex(RuntimeError, 'Expected a BF16 checkpoint'):
                                client.verify_service(selected.precision, model=model)
                        (root/'config.json').write_text(json.dumps(config))
                    entry['id'] = 'wrong'
                    with self.assertRaises(RuntimeError):
                        client.verify_service(selected.precision, model=model)

                ans = dict(model=model, usage={'completion_tokens': 2},
                           choices=[dict(finish_reason='stop',message={'content':'p_a'})])
                with patch.object(client, 'request', return_value=ans) as call:
                    answer = batch.predict('Toy', root, 'vev2', 4, model=model)
                    payload = dict(model=model, messages=[dict(role='user', content='Toy')],
                                   seed=4, temperature=1.0, **batch.SETTINGS)
                    call.assert_called_once_with('/chat/completions', payload)
                    self.assertEqual(answer['model'], model)
                    with self.assertRaises(ValueError):
                        batch.predict('Toy', root, 'vev2', 4, model='other')

    def test_replay_is_model_specific(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)
            folder = source/'vev2/toy/sample_0'
            folder.mkdir(parents=True)
            selected = batch.CHECKPOINTS['seed_coder_bf16']
            cfg = dict(checkpoint=batch.asdict(selected), model=selected.model, seeds=[0],
                       prompts={'vev2': {'toy': batch.digest(b'Toy')}}, params=batch.SETTINGS,
                       temperatures=batch.TEMP, chipbench_revision='test', chipbench_subset='toy')
            batch.write_json(source/'manifest.json', cfg)
            (folder/'prompt.txt').write_text('Toy')
            answer = dict(model=selected.model, seed=0, temperature=1.0, content='p_a')
            batch.write_json(folder/'response.json', answer)
            hashes = batch.validate_replay(source, cfg)
            dest = source/'replay/vev2/toy/sample_0'
            dest.mkdir(parents=True)
            with patch.object(client, 'request', side_effect=AssertionError('Unexpected HTTP')):
                self.assertEqual(batch.predict('Toy', dest, 'vev2', 0, (source, hashes),
                                               selected.model), answer)
            with self.assertRaises(ValueError):
                batch.validate_replay(source, dict(cfg, model='other'))
            with self.assertRaises(ValueError):
                batch.validate_replay(source, dict(cfg, checkpoint=dict(cfg['checkpoint'],revision='other')))
            # A manifest without compiler metadata belongs to historical CKTLean runs.
            with self.assertRaisesRegex(ValueError, 'different compiler'):
                batch.validate_replay(source, dict(cfg, **batch.TOOLCHAINS['sparkle']))
            self.assertEqual(batch.validate_replay(source, dict(cfg, **batch.TOOLCHAINS['cktlean'])), hashes)
            sparkle = dict(cfg, **batch.TOOLCHAINS['sparkle'])
            batch.write_json(source/'manifest.json', sparkle)
            self.assertEqual(batch.validate_replay(source, sparkle), hashes)
            for field in ('compiler_version', 'revision', 'lean', 'exact_signature'):
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'different '+field):
                    batch.validate_replay(source, dict(sparkle, **{field:None}))
            with self.assertRaisesRegex(ValueError, 'tutorial'):
                batch.validate_replay(source, dict(sparkle, tutorial=True))
            with self.assertRaisesRegex(ValueError, 'params'):
                batch.validate_replay(source, dict(sparkle, params=batch.BASELINE_SETTINGS))

    def test_default_compiler(self):
        io = interface('module M(input a, output b);')
        spec = 'Test CKTLean and preserve the original specification.'
        msg = prompt(spec, io)
        baseline = prompt(spec, io, tutorial=False)
        self.assertEqual(msg.count(TUTORIAL), 1)
        self.assertEqual(msg.replace('\n\n' + TUTORIAL, ''), baseline)
        self.assertNotIn(TUTORIAL, prompt(spec, io, 'cktlean'))
        self.assertIn(spec, msg)
        self.assertIn('Translate the above Verilog specification into Sparkle.', msg)
        self.assertIn("Signal.map (fun x => BitVec.extractLsb' 2 3 x)", msg)
        self.assertIn('Signal.map (fun x => BitVec.zeroExtend 12 x)', msg)
        self.assertIn('Signal.map (fun x => BitVec.signExtend 12 x)', msg)
        self.assertNotIn('Signal.registerNoReset', msg)
        self.assertIn('Signal.registerNoReset', prompt(spec, io, 'cktlean'))
        self.assertTrue(lean_source('p_a', io).startswith('import Sparkle.Compiler.Elab\n'))
        self.assertTrue(lean_source('p_a', io, 'cktlean').startswith('import cktlean\n'))
        with self.assertRaisesRegex(ValueError, 'BF16'):
            batch.manifest({}, batch.CHECKPOINTS['fp8'])

    def test_token_limit_independent_of_examples(self):
        self.assertEqual(batch.generation_settings('sparkle')['max_tokens'], 8192)
        self.assertEqual(batch.generation_settings('cktlean')['max_tokens'], 4096)
        with self.assertRaises(ValueError):
            batch.generation_settings('sparkle', 0)
        for tutorial in (True, False):
            msg = prompt('Toy', interface('module M(input a, output b);'), tutorial=tutorial)
            for limit in (4096, 8192):
                with self.subTest(tutorial=tutorial, limit=limit), tempfile.TemporaryDirectory() as tmp:
                    ans = dict(model=batch.MODEL, usage={'completion_tokens': limit},
                               choices=[dict(finish_reason='length', message={'content': ''})])
                    with patch.object(batch, 'generate', return_value=ans) as generate:
                        job = ('vev2', {'id': 'toy'}, None, msg, None)
                        result = batch.evaluate(job, Path(tmp), 0,
                            params=batch.generation_settings('sparkle', limit))
                    self.assertEqual(result['status'], 'generation_limit')
                    self.assertEqual(generate.call_args.kwargs['max_tokens'], limit)
                    self.assertEqual(TUTORIAL in generate.call_args.args[0][0]['content'], tutorial)

    def test_signature_echo(self):
        io = interface('module M(input a, output b);')
        sig = io['signature']
        block = f"```lean\n{sig}\n  let x := p_a\n  x\n```"
        self.assertEqual(body_from(block, io), 'let v_x := p_a\nv_x')
        with self.assertRaisesRegex(ValueError, 'Unknown name: def'):
            body_from(block, io, 'cktlean')
        for bad in [block.replace('BitVec 1', 'BitVec 8'), block.replace('leanCircuit', 'other'),
                    block.replace('let x', 'let match'), block+block, sig+' p_a',
                    block.replace(sig, sig+'\n'+sig), block.replace('let x := p_a', 'by sorry'),
                    block.replace('let x := p_a', 'let x := IO.bad p_a')]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                body_from(bad, io)
        with self.assertRaisesRegex(ValueError, 'Unknown name: Signal.registerNoReset'):
            body_from('Signal.registerNoReset 0#1 p_a', io)
        with self.assertRaisesRegex(ValueError, 'Unknown name: BitVec.zeroExtend'):
            body_from('Signal.map (fun x => BitVec.zeroExtend 1 x) p_a', io, 'cktlean')

    def test_tutorial_examples(self):
        # Independent RTL oracles for the exact four bodies shown in the prompt.
        references = [
            """module RefModule(input [15:0] bus, output [8:0] y);
            assign y = {bus[10:3], bus[1]};
            endmodule""",
            """module RefModule(input [1:0] op, input [3:0] a, input [3:0] b,
                                  output [3:0] y, output z);
            assign y = op == 0 ? a+b : op == 1 ? a-b : op == 2 ? a&b : a|b;
            assign z = (y == 0);
            endmodule""",
            """module RefModule(input clk, input [3:0] a, input [3:0] b,
                                  input [3:0] c, output reg [3:0] y);
            reg [3:0] stage;
            always @(posedge clk) begin stage <= a*b+c; y <= stage; end
            endmodule""",
            """module RefModule(input clk, input reset, input en, output reg [7:0] count, output odd);
            always @(posedge clk) if (reset) count <= 0; else if (en) count <= count+1;
            assign odd = count[0];
            endmodule""",
        ]
        for (spec, body), ref in zip(EXAMPLES, references, strict=True):
            with self.subTest(spec=spec), tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp)
                io = interface(ref.partition(';')[0].replace('RefModule', 'TopModule') + ';')
                answer = f"```lean\n{body}\n```"
                self.assertIn(spec + '\n' + answer, TUTORIAL)
                raw = compile_lean(lean_source(body_from(answer, io), io), dest)
                self.assertTrue(raw, (dest/'lean.log').read_text())
                self.assertEqual(bench_vev2.score({'ref': ref}, wrap(raw, io), dest), 'pass')

    def test_metrics(self):
        # The first task passes seeds 0 and 1, but only seed 1 meets the structural gate.
        rows = [dict(suite='chipbench', id=str(i), sample=j,
                     status='pass' if i == 0 and j < 2 else 'mismatch')
                for i in range(2) for j in range(5)]
        rows[0]['strict'] = 'spec_violation'
        stats = batch.stats(rows[::-1], 2)
        self.assertEqual(stats['strict'], dict(passed_samples=1, first_passed=0, solved=1,
                                               pass_at_1=0.0, pass_at_5=0.5))
        self.assertEqual(stats['functional'], dict(passed_samples=2, first_passed=1, solved=1,
                                                   pass_at_1=0.5, pass_at_5=0.5))
        partial = batch.stats(rows[:-1], 2)
        for mode in ('strict', 'functional'):
            self.assertIsNone(partial[mode]['pass_at_1'])
            self.assertIsNone(partial[mode]['pass_at_5'])
        for replacement in [rows[0], dict(rows[-1], sample=5), dict(rows[-1], id='extra')]:
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                batch.stats(rows[:-1]+[replacement], 2)

    def test_later_success_and_report_audit(self):
        # The second suite has a task of the same name. Its only success is seed 0.
        tasks = [{j: dict(suite=suite, id='toy', sample=j,
                          status='pass' if j in hits else 'mismatch')
                  for j in (4, 1, 2, 3, 0)}
                 for suite, hits in [('vev2', {1, 4}), ('rtllm', {0})]]
        later = batch.stats(list(tasks[0].values()), 1)
        for mode in ('strict', 'functional'):
            self.assertEqual(later[mode]['pass_at_1'], 0.0)
            self.assertEqual(later[mode]['pass_at_5'], 1.0)
        stats = batch.stats([row for task in tasks for row in task.values()], 2)
        report.audit_metrics('combined', stats, tasks)
        for mode in ('strict', 'functional'):
            self.assertEqual(stats[mode], dict(passed_samples=3, first_passed=1, solved=2,
                                               pass_at_1=0.5, pass_at_5=1.0))
            for field, bad in [('pass_at_1', 3/10), ('pass_at_5', 0.5), ('first_passed', 3),
                               ('passed_samples', 1), ('solved', 1)]:
                modified = {**stats, mode: {**stats[mode], field: bad}}
                with self.subTest(mode=mode, field=field), self.assertRaisesRegex(ValueError, field):
                    report.audit_metrics('combined', modified, tasks)

    def test_terms_only(self):
        io=interface('module M(input a, output b);')
        for bad in ['by sorry','p_a\n#eval 3', 'open IO','run_cmd pure ()', 'let x := IO.println "bad"\np_a',
                    'Signal.pure 0#1\nimport Mathlib', 'p_a\n#writeVerilogDesign leanCircuit "other.sv"']:
            with self.subTest(term=bad),self.assertRaises(ValueError):
                body_from(bad,io)

    def test_local_names(self):
        io = interface('module M(input a, output b);')
        for name in ('x', 'run_elab', 'structure', 'run_meta', 'local', 'v_x'):
            with self.subTest(name=name):
                self.assertEqual(body_from(f'let {name} := p_a\n{name}', io),
                                 f'let v_{name} := p_a\nv_{name}')
        for term in ['let Signal := p_a\nSignal','let p_a := p_a\np_a','0#1p_a']:
            with self.assertRaises(ValueError):
                body_from(term, io)

    def test_fake_model(self):
        header='module Toy(input [6:0] x, output [2:0] hi, output [1:0] lo);'
        io=interface(header)
        expr=f"""```lean
{io['signature']}
  let y := Signal.map (fun x => BitVec.extractLsb' 4 3 x) p_x
  let z := (Signal.map (fun x => BitVec.extractLsb' 0 2 x) p_x) ^^^ (Signal.pure 2#2)
  y ++ z
```"""
        ref=header.replace('Toy','RefModule')+"\nassign hi=x[6:4]; assign lo=x[1:0]^2; endmodule"
        task=dict(id='fake',ref=ref)
        job=('vev2',task,io,'Toy problem',bench_vev2.score)
        with tempfile.TemporaryDirectory() as d:
            dest=Path(d)
            ans=dict(model=batch.MODEL,usage={'completion_tokens':61},
                     choices=[dict(finish_reason='stop',message={'content':expr})])
            with patch.object(batch,'generate',return_value=ans) as generate:
                result=batch.evaluate(job,dest,3)
                self.assertEqual(generate.call_args.kwargs['seed'],3)
                self.assertEqual(result['status'],'pass',result)
                cached=batch.predict('Toy problem',dest,'vev2',3)
                self.assertEqual(cached['content'],expr)
                self.assertEqual(generate.call_count,1)
            design=(dest/'Design.sv').read_text()
            self.assertEqual(bench_vev2.score(task,design.replace('._gen_p_x(x)','._gen_p_x(~x)'),dest),'mismatch')

    def test_various_ports(self):
        examples=[
            ('module M(output wire [5:0] y);','Signal.pure 43#6'),
            ('module M(input CLK, input [7:0] x,output reg [7:0] z);','Signal.register 0#8 p_x'),
            ('module M(input [3:0] a, output [15:0] z);',
             'Signal.map (fun x => BitVec.zeroExtend 8 x) p_a ++ Signal.map (fun x => BitVec.signExtend 8 x) p_a'),
            ('module M #(parameter W=3)(input [W-1:0] a, output [2*W-1:0] b);','p_a ++ p_a'),
            ('module M(input oe, inout [2:0] bus,output [2:0] r);','p_bus ++ p_oe ++ p_bus')]
        for h, expr in examples:
            with self.subTest(header=h),tempfile.TemporaryDirectory() as d:
                dest=Path(d)
                io=interface(h)
                raw=compile_lean(lean_source(body_from(expr,io),io),dest)
                self.assertIsNotNone(raw,(dest/'lean.log').read_text()[:300])
                (dest/'d.sv').write_text(wrap(raw,io))
                subprocess.run(['iverilog','-g2012','-tnull','d.sv'],cwd=dest,check=True)

if __name__=='__main__':
    unittest.main()
