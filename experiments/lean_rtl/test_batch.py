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
from rtlflow import body_from, compile_lean, interface, lean_source, wrap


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

    def test_metrics(self):
        # Two tasks with 2/5 passes and 0/5, including one rejected by the extra structural gate.
        rows=[dict(suite='chipbench', id=str(i), sample=j, status='pass' if i==0 and j<2 else 'mismatch')
              for i in range(2) for j in range(5)]
        rows[0]['strict']='spec_violation'
        s=batch.stats(rows,2)
        self.assertEqual(s['strict']['pass_at_1'],0.1)
        self.assertEqual(s['functional']['pass_at_1'],0.2)
        self.assertEqual(s['strict']['pass_at_5'],0.5)
        self.assertIsNone(batch.stats(rows[:-1],2)['strict']['pass_at_5'])
        with self.assertRaises(ValueError):
            batch.stats(rows[:-1]+[rows[0]],2)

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
        expr="""let y := Signal.map (BitVec.extractLsb' 4 3) p_x
let z := (Signal.map (BitVec.extractLsb' 0 2) p_x) ^^^ (Signal.pure 2#2)
y ++ z"""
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
            ('module M(input CLK, input [7:0] x,output reg [7:0] z);','Signal.registerNoReset 0#8 p_x'),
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
