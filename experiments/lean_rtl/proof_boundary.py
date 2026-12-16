"""Synthetic boundary control, excluded from all benchmark counts."""
import argparse
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
import os
from pathlib import Path
import tempfile

import proof_pilot as pilot
import isolated

ITEM = dict(header='module TopModule(input [15:0] x, output [15:0] y);',
            question='Implement a 16-bit unsigned saturating incrementer. Output x plus one when '
                     'representable. At the maximum input, keep the maximum value.')
SPEC = 'if p_x = 65535#16 then 65535#16 else p_x + 1#16'
BAD_REF = 'p_x + 1#16'
BAD_DUT = ITEM['header']+" assign y = x + 16'd1; endmodule"
BENCH = """module test;
reg [15:0] x;
wire [15:0] y;
integer i,errors;
TopModule dut (.x(x),.y(y));
initial begin
  errors=0;
  for (i=0; i<65536; i=i+1) begin
    x=i; #1;
    if (y !== (i==65535 ? 65535 : i+1)) errors=errors+1;
  end
  $display("errors %0d",errors);
  $finish;
end
endmodule
"""


class Inject(pilot.Requests):
    """Force identical known bugs on all three initial pairs. All later calls are real."""
    def ask(self,key,prompt,seed):
        if key=='L' and seed in (51,52,53):
            f=Future()
            f.set_result('```lean\n'+BAD_REF+'\n```')
            return f
        return super().ask(key,prompt,seed)


def exhaustive(dut):
    with tempfile.TemporaryDirectory() as tmp:
        cwd=Path(tmp)
        (cwd/'dut.sv').write_text(dut)
        (cwd/'tb.sv').write_text(BENCH)
        for cmd in (['iverilog','-g2012','-s','test','-o','test.vvp','dut.sv','tb.sv'],
                    ['vvp','-n','test.vvp']):
            result=isolated.run(cmd,cwd=cwd,timeout=20)
            if result.returncode:
                raise ValueError('Failed to simulate boundary probe')
        line=next(x for x in result.stdout.splitlines() if x.startswith(b'errors '))
        return int(line.split()[1])


def run(backends,out,pool):
    req=Inject(out,backends)
    designs={}
    traces={}
    base=['```verilog\n'+BAD_DUT+'\n```']*pilot.N
    for arm in pilot.ARMS:
        trace,code=pilot.run_arm(arm,ITEM,base,SPEC if arm=='proof' else '',req,pool)
        traces[arm]=trace
        designs[arm]=code
    pilot.seal(out/'choices.json',dict(traces=traces,designs=designs,requests=req.hashes()))
    # This oracle is used only after selection. It cannot feed back into a prompt.
    result={k:dict(wrong_inputs=exhaustive(code),rounds=len(traces[k]['rounds']),
                   stop=traces[k]['stop']) for k,code in designs.items()}
    result['example']=traces['proof']['rounds'][0]['checks'][0]['example']
    result['random_agreement']=traces['control']['rounds'][0]['checks'][0]['check']['match_rate']
    pilot.seal(out/'report.json',result)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replay',action='store_true')
    parser.add_argument('--out',type=Path,default=pilot.ROOT/'runs/proof_boundary')
    opts=parser.parse_args()
    os.umask(0o077)
    opts.out.mkdir(parents=True,exist_ok=True)
    with ExitStack() as stack:
        backends=None if opts.replay else {k:pilot.pair.Inference(k,stack) for k in ('L','Q')}
        pool=stack.enter_context(ThreadPoolExecutor(3))
        print(run(backends,opts.out,pool))
