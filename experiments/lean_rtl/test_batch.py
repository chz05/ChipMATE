"""Offline tests with synthetic fixtures. Does not invoke a model or a benchmark question."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import batch
import bench_vev2
from rtlflow import body_from, compile_lean, interface, lean_source, wrap


class TestBatch(unittest.TestCase):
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
