"""Small cross-verification checks that require no inference or benchmark inputs."""
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
import os
from pathlib import Path
import tempfile
import unittest

import paired_agents as pair
from paired_agents import sim

HEADER = 'module TopModule(input i_clk, input reset_n, input [7:0] d, output reg [7:0] q);'
VERILOG = HEADER + ' always @(posedge i_clk) if (!reset_n) q <= 0; else q <= q + d; endmodule'
PYTHON = """class TopModule:
    def __init__(self):
        self.q = 0
    def eval(self, x):
        self.q = (self.q + x["d"]) & 255 if x["reset_n"] else 0
        return {"q": self.q}
"""
LEAN = """def step (s : List Nat) (i_reset_n i_d : Nat) : List Nat × List Nat :=
  let q := if i_reset_n = 0 then 0 else (reg s 0 + i_d) &&& 255
  ([q], [q])"""


class Stub:
    def __init__(self,lang,text):
        self.lang=lang
        self.text=text
        self.seeds=[]

    def submit(self,path,prompt,seed):
        self.seeds.append(seed)
        result=Future()
        result.set_result('```'+self.lang+'\n'+self.text+'\n```')
        return result


class TestPairs(unittest.TestCase):
    def test_harness(self):
        sig=sim.stimuli(HEADER,42)
        self.assertEqual(sig.offset,4)
        self.assertEqual([r['reset_n'] for r in sig.rows[:4]],[0,0,0,1])
        dut=sim.verilog(VERILOG,sig)
        self.assertIsNone(dut[1])
        for lang,ref in [('python',PYTHON),('lean',LEAN)]:
            oracle=pair.reference(lang,ref,sig)
            self.assertIsNone(oracle[1])
            self.assertEqual(sim.compare(sig,dut,oracle)['match_rate'],1.0)

    def test_clock_output(self):
        header='module Demo(input clock,output clk);'
        sig=sim.stimuli(header,42,count=3)
        result=sim.verilog(header+' assign clk = clock; endmodule',sig)
        self.assertEqual(result,([{'clk':1}]*3,None))

    def test_no_clock(self):
        sig=sim.stimuli('module Foo(input x, output y);',42,8)
        code=sim.prepare_dut('module other(input x,output y); assign y = ~x; endmodule','Foo')
        result=sim.verilog(code,sig)
        self.assertEqual(sig.offset,0)
        self.assertEqual(result[0],[dict(y=1-r['x']) for r in sig.rows])
        diff=sim.compare(sig,result,([dict(y=r['x']) for r in sig.rows],None))
        self.assertEqual(diff['match_rate'],0.)
        self.assertEqual(len(diff['mismatches']),5)

    def test_exclude_non_design(self):
        for bad in ('initial $finish;', 'initial $display("pass");','`include "example.sv"'):
            self.assertFalse(sim.prepare_dut(HEADER+bad+' endmodule','TopModule'))
        sig=sim.stimuli('module Foo(output y);',42,1)
        self.assertEqual(sim.compare(sig,([{'y':None}],None),([{}],None))['match_rate'],0.)

    def test_upstream_ranking(self):
        for rates,index,score in [([0,0,0],2,-1.),([0,.25,.25],1,.25),([1,.5,1],0,1.)]:
            self.assertEqual(pair.rank([dict(match_rate=x) for x in rates]),(index,score))

    def test_shared_and_stopped(self):
        for broken in (False, True):
            with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
                arms=[stack.enter_context(ThreadPoolExecutor(3)) for _ in range(3)]
                backends=dict(verilog=Stub('verilog',VERILOG),python=Stub('python',PYTHON),
                              lean=Stub('lean','' if broken else LEAN))
                results=pair.trajectory(Path(tmp),'demo/accumulator',dict(header=HEADER,question='sum'),
                                        backends,*arms)
                self.assertEqual(len(backends['verilog'].seeds),9 if broken else 3)
                self.assertEqual([len(results[k]['history']) for k in ('python','lean')],
                                 [1,3 if broken else 1])
                self.assertEqual(len({v['design'] for v in results.values()}),1)
                self.assertEqual(results['lean']['selected'],[2,2] if broken else [0,0])


if __name__=='__main__':
    unittest.main()
