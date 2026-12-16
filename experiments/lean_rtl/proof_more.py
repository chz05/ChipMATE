"""Matched BitVec agents for RTLLM, ChipBench-SC and CVDP. No scoring data here."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from dataclasses import replace
import fcntl
import json
import os
from pathlib import Path
import re

import proof_pilot as pilot
from proof_pilot import (N, T, SEED, digest, kernel, pair, prompts, read, seal,
                         sha, sim)
import proof_temporal as temporal

OUT = pilot.ROOT/'runs/proof_more'
SIZES = {'rtllm':33, 'chipbench':30, 'cvdp':78}
CLOCKED = {'rtllm':22, 'chipbench':27, 'cvdp':60}


# Prefer explicit active-low port descriptions over suffix guessing. This mapping
# is made only from the public questions and applies to both matched arms.
LOW = read(pilot.ROOT/'proof_resets.json')


def stimuli(key,item,seed,count=sim.NUM_TESTS):
    sig = sim.stimuli(item['header'],seed,count)
    if key not in LOW:
        return sig
    for name in LOW[key]:
        if (not sig.offset or dict(sig.inputs).get(name)!=1 or not sim.cv.is_reset(name)
                or sim.cv.is_active_low(name)):
            raise ValueError('Inapplicable reset override at '+key)
    rows = [r | {n:int(i>=3) for n in LOW[key]} for i,r in enumerate(sig.rows)]
    return on_trace(item,replace(sig,rows=rows),rows[sig.offset:])


def selection():
    data = {k:v for k,v in sorted(pair.public().items()) if not k.startswith('vev2/')}
    if Counter(k.split('/')[0] for k in data) != SIZES or not LOW.keys()<=data.keys():
        raise ValueError('Unexpected benchmark sizes')
    return data


def mode(key, sig):
    if sig.offset:
        return 'two_cycles'
    if key == 'rtllm/clkgenerator':
        # A free-running generator has no input and depends on simulation time.
        return 'time_dependent'
    return 'combinational'


def manifest(data):
    config = pilot.manifest(data)
    for f in ('proof_more.py','proof_temporal.py','proof_resets.json','plan_review.py','plan_review_more.py'):
        config['scripts'][f] = sha(pilot.ROOT/f)
    modes = {}
    for key,item in data.items():
        sig = stimuli(key,item,SEED,2)
        modes[key] = mode(key,sig)
        if not sig.offset and any(sim.cv.is_reset(n) for n,_ in sig.inputs):
            raise ValueError('Reset in clockless task')
        if sig.offset and 'state' in dict(sig.inputs):
            raise ValueError('Reserved transition argument')
        replay = on_trace(item,sig,sig.rows[sig.offset:])
        if replay != sig:
            raise ValueError('Test vector binding differs for '+key)
    if Counter(k.split('/')[0] for k,v in modes.items() if v=='two_cycles') != CLOCKED:
        raise ValueError('Unexpected clock detection')
    config.update(modes=modes, state_bits=temporal.STATE_BITS, horizon=temporal.HORIZON,
                  sizes=SIZES, low_overrides=LOW, initial_state=0, warmup_cycles=4)
    return config


def lean_prompt(item,sig,spec=False,previous='',diagnostic=''):
    if not sig.offset:
        return pilot.lean_prompt(item,sig,spec,previous,diagnostic)
    w = temporal.STATE_BITS
    width = sum(n for _,n in sig.outputs)
    task = ('Independently formalize the public specification as a mathematical state transition '
            'function. This provides an output specification for a bounded Lean equivalence proof.'
            if spec else 'Implement an executable, clocked hardware reference function in Lean 4.')
    inputs = ', '.join(f'p_{name} : BitVec {n}' for name,n in sig.inputs)
    outputs = ', '.join(f'{name} ({n} bits)' for name,n in sig.outputs)
    text = (task+'\n'+pilot.GUIDE+f"""
Each call advances one rising clock edge. Read the old state, update registers simultaneously
and return the new state and all visible outputs immediately AFTER the edge.
Respect the public reset polarity, priorities, enables, state encoding and output latency.
The clock itself is implicit. Store your registers in low bits of p_state : BitVec {w}.
Choose a consistent layout. Initially all state bits are zero. Extract old fields with
BitVec.extractLsb' and zero-extend the packed next registers to exactly {w} bits.
For example, for a one-bit enabled register with output q:
```lean
let old := BitVec.extractLsb' 0 1 p_state
let q := if p_en = 1#1 then p_d else old
(BitVec.zeroExtend {w} q) ++ q
```
<public_spec>
{pilot.question(item)}
</public_spec>
Use this as behavioral requirements only. Return Lean even if the text asks for Verilog.
Current inputs: {inputs or 'none'}.
Outputs in order, MSB to LSB: {outputs}.
Return ONE BitVec {w+width}, next state ({w} high bits) ++ outputs ({width} low bits).
""")
    if previous:
        text += '\nPrevious expression:\n```lean\n'+previous[:4800]+'\n```\n'
    if diagnostic:
        text += ('\nDiagnostic:\n'+diagnostic[:2000]+'\nRe-check the public specification. '
                 'Any agent can be wrong. Return your entire corrected expression.\n')
    return text


def on_trace(item,sig,rows):
    """Repeat the exact ChipMATE warmup on every witness trajectory, including clock aliases."""
    if not rows:
        raise ValueError('Empty replay')
    clk = pair.pr.rtl.interface(item['header'])['clock']
    if bool(clk) != bool(sig.offset):
        raise ValueError('Inconsistent interface')
    resets = [(n,w,bool(sig.rows[sig.offset][n])) for n,w in sig.inputs if sim.cv.is_reset(n)]
    for row in rows:
        if (set(row)!=dict(sig.inputs).keys() or
                any(type(row[k]) is not int or not 0<=row[k]<2**w for k,w in sig.inputs)
                or any(row[k]!=int(low) for k,_,low in resets)):
            raise ValueError('Invalid data-cycle input')
    vectors = [{k:v for k,v in row.items() if not sim.cv.is_reset(k)} for row in rows]
    alias = 'mate_output_clk_'
    wires = [(alias if n=='clk' else n,w) for n,w in sig.outputs]
    tb = sim.cv.build_stim_testbench(sig.inputs+([('clk',1)] if clk else []),
                                    wires,vectors,bool(clk),resets)
    if clk:
        tb = re.sub(r'\bclk\b',clk.name,tb)
    tb = tb.replace(alias,'clk').replace('TopModule dut (',sig.top+' dut (')
    return replace(sig, rows=sig.rows[:sig.offset]+rows, tb=tb)


def run_lean(sig,body):
    if sig.offset:
        values,err = temporal.evaluate(sig,body,sig.rows)
        return (None if err else values[sig.offset:]),err
    return kernel.evaluate(sig.inputs,sig.outputs,body,sig.rows)


def formalize(item,sig,requests,pool=None):
    body = error = ''
    for seed in pilot.SPEC_SEEDS:
        prompt = lean_prompt(item,sig,True,body,error)
        body = pilot.extract(requests.ask('L',prompt,seed).result())
        _,error = (pool.submit(run_lean,sig,body).result() if pool else run_lean(sig,body))
        if not error:
            return body
    return ''


def compare(sig,code,body):
    return sim.compare(sig,sim.verilog(code,sig),run_lean(sig,body))


def proof(item,sig,code,body,contract,check):
    if sig.offset:
        verdict = temporal.prove(sig,body,contract)
    else:
        verdict = kernel.prove(sig.inputs,sig.outputs,body,contract)
    status = verdict['status']
    if status in ('proved','unknown'):
        return status,None
    if status != 'counterexample':
        raise ValueError('Invalid decision')
    rows = verdict['rows'] if sig.offset else [verdict['row']]
    trace = on_trace(item,sig,rows)
    a,ea = run_lean(trace,body)
    b,eb = run_lean(trace,contract)
    if ea or eb or a==b:
        raise ValueError('Counterexample did not reproduce')
    values,err = sim.verilog(code,trace) if not check['sv_error'] else (None,check['sv_error'])
    return status,dict(inputs=rows,reference=a,contract=b,rtl=None if err else values,
                       new_input=(rows!=sig.rows[sig.offset:sig.offset+len(rows)]
                                  if sig.offset else rows[0] not in sig.rows))


def witness_check(item,sig,code,witnesses):
    for ex in witnesses:
        rows = ex['inputs']
        values,err = sim.verilog(code,on_trace(item,sig,rows))
        if err:
            return dict(replay_error=err)
        if values!=ex['contract']:
            return dict(rtl_disagreement=dict(inputs=rows,rtl=values,contract=ex['contract']))
    return {}


def messages(sig,info,witnesses):
    vm,rm = pilot.next_prompt(info,witnesses)
    if sig.offset:
        note = ('Proof information concerns only the first two data cycles after four warmup '
                'edges. Inputs and outputs are in chronological order. This does not prove later cycles.\n')
        if witnesses or (info['status']=='proved' and info['check']['match_rate']<1.):
            vm = note+vm
            rm = note+rm
    return vm,rm


class Arm:
    def __init__(self,contract):
        self.contract = contract
        self.witnesses = []
        self.rounds = []
        self.stop = None
        self.best = -1.
        self.chosen = self.carry = None
        self.old_v = self.old_r = self.vm = self.rm = ''

    def ask(self,requests,item,sig,t):
        vs = []
        if t:
            request = prompts.build_v_prompt(pilot.question(item),t,[self.old_v],self.vm)
            vs = [requests.ask('Q',request,SEED+t*N+i) for i in range(N)]
        request = lean_prompt(item,sig,False,self.old_r,self.rm)
        refs = [requests.ask('L',request,SEED+(T+t)*N+i) for i in range(N)]
        return vs,refs

    def decide(self,item,sig,t,codes,refs,results,pool):
        for r in results:
            ex = r['example']
            if ex and not any(z['inputs']==ex['inputs'] for z in self.witnesses):
                self.witnesses.append(ex)
        if self.witnesses:
            jobs = [(r,pool.submit(witness_check,item,sig,v,self.witnesses))
                    for v,r in zip(codes,results) if not r['check']['sv_error']]
            for r,job in jobs:
                r.update(job.result())
        winner,rate = pair.rank([r['check'] for r in results])
        self.rounds.append(dict(verilog=list(map(digest,codes)),references=list(map(digest,refs)),
                                winner=winner,checks=results,feedback_with_witness=False))
        if codes[winner]:
            self.carry = (t,winner,codes[winner])
        if rate>self.best:
            self.chosen = (t,winner,codes[winner])
            self.best = rate
        proved = next((i for i,r in enumerate(results) if pilot.eligible(r)),None)
        if proved is not None:
            self.chosen = (t,proved,codes[proved])
            self.stop = 'proved_and_matched'
        elif rate==1. and (not self.contract or
                           (not self.witnesses and results[winner]['status']=='unknown')):
            self.stop = 'random_match'
        elif t+1==T:
            self.stop = 'budget'
        else:
            self.old_v = codes[winner] or self.old_v
            self.old_r = refs[winner] or self.old_r
            self.vm,self.rm = messages(sig,results[winner],self.witnesses)
            self.rounds[-1]['feedback_with_witness'] = bool(self.witnesses)

    def result(self):
        if not self.stop:
            raise ValueError('Incomplete agent trajectory')
        picked = self.chosen or self.carry
        return dict(rounds=self.rounds,stop=self.stop,witnesses=len(self.witnesses),
                    selected=list(picked[:2]) if picked else None),picked[2] if picked else ''


def run_round(arms,item,sig,t,requests,base,pool):
    # Launch both arms together. Same prompt and seed have one response. Identical
    # pairs at the same turn use one simulation, including any timeout result.
    active = [a for a in arms.values() if not a.stop]
    answers = [a.ask(requests,item,sig,t) for a in active]
    tests,work = {},[]
    for a,(vs,rs) in zip(active,answers):
        raw = [v.result() for v in vs] if t else base
        codes = [sim.prepare_dut(prompts.extract_verilog(v),sig.top) for v in raw]
        refs = [pilot.extract(r.result()) for r in rs]
        for v,r in zip(codes,refs):
            if (v,r) not in tests:
                tests[v,r] = pool.submit(compare,sig,v,r)
        work.append((a,codes,refs))
    proofs = {}
    for a,codes,refs in work:
        results = []
        for v,r in zip(codes,refs):
            check = tests[v,r].result()
            result = dict(check=check,status='unchecked',example=None)
            if a.contract and not check['py_error']:
                if (v,r) not in proofs:
                    proofs[v,r] = pool.submit(proof,item,sig,v,r,a.contract,check)
            results.append(result)
        for v,r,info in zip(codes,refs,results):
            if a.contract and (v,r) in proofs:
                info['status'],info['example'] = proofs[v,r].result()
        a.decide(item,sig,t,codes,refs,results,pool)


def run_task(out,key,item,backends,pool):
    folder = out/key
    folder.mkdir(parents=True,exist_ok=True)
    req = pilot.Requests(folder,backends)
    sig = stimuli(key,item,SEED,2)
    kind = mode(key,sig)
    # Independent first-round references can run while formalization is in flight.
    # Neither request includes the other agent's output.
    if kind!='time_dependent':
        req.ask('L',lean_prompt(item,sig,True),pilot.SPEC_SEEDS[0])
    control = Arm('')
    control.ask(req,item,sig,0)
    contract = formalize(item,sig,req,pool) if kind!='time_dependent' else ''
    seal(folder/'contract.json',dict(expression=contract))
    base = [s for _,s in pilot.initial(key,item)]
    arms = dict(control=control,proof=Arm(contract))
    for t in range(T):
        run_round(arms,item,stimuli(key,item,SEED+t),t,req,base,pool)
        if all(a.stop for a in arms.values()):
            break
    records,designs = {},{}
    for name,arm in arms.items():
        records[name],code = arm.result()
        path = folder/(name+'.sv')
        if code and backends is not None and not path.exists():
            path.write_text(code)
        if (code and path.read_text()!=code) or (not code and path.exists()):
            raise ValueError(f'Different selected design at {path}')
        designs[name] = sha(path) if code else None
    for field in ('verilog','references'):
        if records['control']['rounds'][0][field]!=records['proof']['rounds'][0][field]:
            raise ValueError('Unequal starting candidates')
    trace = dict(mode=kind,contract=digest(contract),responses=req.hashes(),arms=records)
    if backends is None and read(folder/'trace.json')!=trace:
        raise ValueError('Replay diverged at '+key)
    seal(folder/'trace.json',trace)
    return designs,sha(folder/'trace.json')


def execute(out,phase,workers):
    data = selection()
    with (out/'lock').open('a') as lock, ExitStack() as stack:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        cfg = manifest(data)
        if phase=='prepare':
            seal(out/'manifest.json',cfg)
            print('Prepared',len(data),dict(Counter(cfg['modes'].values())))
            return
        if read(out/'manifest.json')!=cfg:
            raise ValueError('Run settings changed')
        pair.space(out)
        backends = None
        if phase=='generate':
            if any((out/k).exists() for k in ('frozen.json','scoring.json','scores.json','evaluation')):
                raise ValueError('Run is closed')
            backends = {k:pair.Inference(k,stack) for k in ('Q','L')}
        checks = stack.enter_context(ThreadPoolExecutor(workers))
        # Task threads wait on bounded model and simulation pools.
        active = stack.enter_context(ThreadPoolExecutor(len(data)))
        futures = {active.submit(run_task,out,k,data[k],backends,checks):k
                   for k in sorted(data,key=lambda k:-len(data[k]['question']))}
        designs,hashes = {},{}
        for future in as_completed(futures):
            key = futures[future]
            try:
                designs[key],hashes[key] = future.result()
            except Exception:
                print('Interrupted at',key,flush=True)
                raise
            print(len(designs),key,flush=True)
        if manifest(data)!=cfg:
            raise ValueError('Run settings changed during execution')
        seal(out/'traces.json',dict(sorted(hashes.items())))
        if phase=='replay':
            seal(out/'frozen.json',dict(manifest_sha256=sha(out/'manifest.json'),
                                        traces_sha256=sha(out/'traces.json'),
                                        tasks=dict(sorted(designs.items()))))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase',choices=['prepare','generate','replay'])
    parser.add_argument('--out',type=Path,default=OUT)
    parser.add_argument('--workers',type=int,default=32)
    args = parser.parse_args()
    os.umask(0o077)
    path = args.out.resolve()
    if not 1<=args.workers<=64 or path.is_relative_to(pilot.ROOT/'results'):
        parser.error('Use a private output directory and 1 to 64 simulation workers')
    path.mkdir(parents=True,exist_ok=True)
    execute(path,args.phase,args.workers)
