"""Synthetic matched trials with real Lean and Icarus, without model services."""
from concurrent.futures import Future,ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import proof_more as m

HEADER = 'module Delayed(input clock, rst, input [15:0] d, output reg [15:0] q);'
ITEM = dict(header=HEADER,question='Output the previous saturating increment. Reset active low.')
KEY = 'toy/delay'
BAD = """let old := BitVec.extractLsb' 0 16 p_state
let y := if p_rst = 0#1 then 0#16 else old
let nxt := if p_rst = 0#1 then 0#16 else p_d + 1#16
BitVec.zeroExtend 1024 nxt ++ y"""
GOOD = BAD.replace('else p_d +', 'else if p_d = 65535#16 then p_d else p_d +')
DUT = HEADER+"""
reg [15:0] mem;
always @(posedge clock) begin
  if (!rst) begin mem <= 0; q <= 0; end
  else begin mem <= d + 16'd1; q <= mem; end
end
endmodule"""
REPAIRED = DUT.replace("mem <= d +", "mem <= &d ? d : d +")


class Script:
    def __init__(self):
        self.calls=[]

    def submit(self,path,prompt,seed):
        self.calls.append((seed,prompt))
        future = Future()
        if seed in (51,52,53):
            text = '```lean\n'+BAD+'\n```'
        elif seed in (45,46,47):
            text = '```verilog\n'+REPAIRED+'\n```'
        elif seed in (54,55,56,901):
            text = '```lean\n'+GOOD+'\n```'
        else:
            raise AssertionError('Unexpected request')
        future.set_result(text)
        return future


class More(unittest.TestCase):
    def test_two_cycle_repair(self):
        with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(4) as pool, \
                patch.dict(m.LOW,{KEY:['rst']}):
            agent = Script()
            req = m.pilot.Requests(Path(tmp),{'L':agent,'Q':agent})
            sig = m.stimuli(KEY,ITEM,42)
            self.assertEqual([r['rst'] for r in sig.rows[:6]],[0,0,0,1,1,1])
            base = ['```verilog\n'+DUT+'\n```']*3
            contract = m.formalize(ITEM,sig,req)
            self.assertEqual(contract,GOOD)
            arms = dict(control=m.Arm(''),proof=m.Arm(contract))
            m.run_round(arms,ITEM,sig,0,req,base,pool)
            self.assertEqual(arms['control'].stop,'random_match')
            self.assertIsNone(arms['proof'].stop)
            self.assertEqual(len(arms['proof'].witnesses),1)
            ex = arms['proof'].witnesses[0]
            self.assertEqual(ex['inputs'][0]['d'],65535)
            self.assertEqual(ex['rtl'],ex['reference'])
            self.assertNotEqual(ex['contract'][1],ex['rtl'][1])
            m.run_round(arms,ITEM,m.stimuli(KEY,ITEM,43),1,req,base,pool)
            self.assertEqual(arms['proof'].stop,'proved_and_matched')
            self.assertEqual(len(agent.calls),10)
            self.assertTrue(all('65535' in text and 'two data cycles' in text
                                for seed,text in agent.calls if seed in (45,46,47,54,55,56)))
            self.assertEqual(arms['proof'].result()[0]['selected'],[1,0])

    def test_two_arm_replay(self):
        class Backend(Script):
            def submit(self,path,prompt,seed):
                f=super().submit(path,prompt,seed)
                payload=dict(model=m.pair.MODELS[path.name[0]][0],seed=seed,
                             messages=[dict(role='user',content=prompt)],**m.pair.PARAMS,
                             chat_template_kwargs=dict(enable_thinking=False))
                m.seal(path,dict(payload=payload,finish='stop',content=f.result(),tokens=95))
                return f

        base=[('digest','```verilog\n'+DUT+'\n```')]*3
        with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(4) as pool, \
                patch.dict(m.LOW,{KEY:['rst']}), patch.object(m.pilot,'initial',return_value=base):
            trial=Backend()
            args=(Path(tmp),KEY,ITEM)
            first=m.run_task(*args,dict(Q=trial,L=trial),pool)
            self.assertEqual(len(trial.calls),10)
            self.assertNotEqual(first[0]['control'],first[0]['proof'])
            self.assertEqual(first,m.run_task(*args,None,pool))
            (Path(tmp)/KEY/'proof.sv').write_text(DUT)
            with self.assertRaisesRegex(ValueError,'Different selected design'):
                m.run_task(*args,None,pool)

    def test_clock_alias_and_reset_rejection(self):
        h = 'module VGA(input clock, reset_n, i, output clk);'
        item = dict(header=h)
        sig = m.sim.stimuli(h,42,2)
        with self.assertRaises(ValueError):
            m.on_trace(item,sig,[dict(reset_n=0,i=1)])
        tb = m.on_trace(item,sig,[dict(reset_n=1,i=1),dict(reset_n=1,i=0)])
        self.assertEqual(m.sim.verilog(h+' assign clk = i; endmodule',tb),
                         ([dict(clk=1),dict(clk=0)],None))

    def test_nonstandard_top(self):
        item = dict(header='module Logic(input [3:0] d, output [3:0] x);')
        sig = m.sim.stimuli(item['header'],42,2)
        tb = m.on_trace(item,sig,[dict(d=10)])
        self.assertEqual(m.sim.verilog(item['header']+' assign x = d; endmodule',tb),
                         ([dict(x=10)],None))

    def test_missing_contract(self):
        a=m.Arm('')
        checks=[dict(check=dict(match_rate=1.),status='unchecked',example=None)]*3
        a.decide(ITEM,None,0,[DUT]*3,[BAD]*3,checks,None)
        self.assertEqual(a.stop,'random_match')

    @unittest.skipUnless((m.pair.BASE/'first').is_dir(),'requires archived initial candidates')
    def test_manifest(self):
        cfg=m.manifest(m.selection())
        self.assertEqual(m.Counter(cfg['modes'].values()),
                         dict(two_cycles=109,combinational=31,time_dependent=1))
        self.assertEqual(len(cfg['low_overrides']),20)


if __name__=='__main__':
    unittest.main()
