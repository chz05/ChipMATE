"""Matched VerilogEval pilot. Generation and proof never import a scoring harness."""
import argparse
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from dataclasses import replace
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import re
import shutil

import paired_agents as pair
from paired_agents import sim, prompts, feedback, read, seal, sha
import proof_kernel as kernel

ROOT = pair.ROOT
OUT = ROOT/'runs/proof_pilot'
SAMPLE = 24
SPEC_SEEDS = (901, 902)
N, T, SEED = pair.PAIRS, pair.TURNS, pair.SEED
ARMS = ('control', 'proof')


def digest(s):
    return sha256(s.encode()).hexdigest()


def selection():
    data = pair.public()
    # A level-sensitive D latch has no clock port but retains state.
    ids = [k for k,v in sorted(data.items()) if k.startswith('vev2/')
           and not pair.pr.rtl.interface(v['header'])['clock']
           and not k.startswith('vev2/Prob028_')]
    if len(ids) != 81:
        raise RuntimeError('Unexpected VerilogEval task list')
    return {k:data[k] for k in sorted(random.Random(42).sample(ids, SAMPLE))}


def question(item):
    return item['question'].strip()+'\n\nRequired module interface:\n'+item['header'].strip()


def initial(key,item):
    """Read only the three pre-existing round-zero completions. Verify the full request."""
    prompt = prompts.build_v_prompt(question(item),0,[],'')
    results = []
    for i in range(N):
        f = pair.BASE/'first'/key/f'v{i}.json'
        r = read(f)
        payload = dict(model=pair.MODELS['Q'][0],messages=[dict(role='user',content=prompt)],
                       seed=SEED+i,chat_template_kwargs=dict(enable_thinking=False),**pair.PARAMS)
        if r['payload']!=payload or r['finish'] not in ('stop','length'):
            raise ValueError(f'First candidate prompt or settings changed at {f}')
        results.append((sha(f),r['content']))
    return results


def manifest(data):
    scripts = ['proof_pilot.py','proof_kernel.py','paired_agents.py','isolated.py','isolated_exec.c',
               'mate_sim.py','rtlflow.py']
    scripts += sorted(p.name for p in ROOT.glob('proof_isolated*') if p.suffix in {'.c','.py'})
    deps = {name:sha(ROOT/name) for name in scripts}
    for name in ['prompts.py','cross_verify.py','feedback.py']:
        deps['chipmate/'+name] = sha(ROOT.parents[1]/'chipmate'/name)
    lean = Path(os.environ['LEAN_BIN'])
    return dict(ids=list(data), scripts=deps, pairs=N, turns=T, seed=SEED, spec_seeds=list(SPEC_SEEDS),
                stimuli=sim.NUM_TESTS, params=pair.PARAMS, precision='BF16', thinking=False,
                models={k:list(pair.MODELS[k]) for k in 'QL'},
                lean=sha(lean), cadical=sha(lean.with_name('cadical')),
                tools={n:sha(Path(shutil.which(n))) for n in ('iverilog','vvp')},
                public_sha256=digest(json.dumps(data,sort_keys=True)),
                candidates={k:[h for h,_ in initial(k,v)] for k,v in data.items()})


GUIDE = """Use only the following Lean 4 syntax. Produce ONE fenced lean block containing just an expression,
optionally preceded by one let binding per line. Omit def, := headers, imports, proof, theorem,
tactics, IO, comments, strings, recursion, loops, function definitions and Verilog.
Inputs are unsigned BitVec values. Even a single bit is BitVec 1. Use exactly the p_ names below.
Use 0#1, 1#1, 0#8, 255#8 or other width-annotated decimal literals.
Allowed: + - * &&& ||| ^^^ ~~~ <<< >>> ++. Match operand widths exactly. ++ concatenates MSB first.
Use if p_sel = 1#1 then p_a else p_b. For a comparison result use if ... then 1#1 else 0#1.
Extract a slice: BitVec.extractLsb' 2 3 p_x returns three bits starting at index 2 (LSB is 0).
Resize: BitVec.zeroExtend 8 p_x or BitVec.signExtend 8 p_x. For a variable shift use p_x >>> p_sel.
Use BitVec.replicate 3 p_x for three copies, BitVec.reverse p_x to reverse all bits.
In a let binding the right-hand side must stay on one line. Put the final expression on its own line.
Example for two outputs high[3:0], low[3:0] of an 8-bit x:
```lean
let hi := BitVec.extractLsb' 4 4 p_x
let lo := BitVec.extractLsb' 0 4 p_x
hi ++ lo
```
"""


def lean_prompt(item, signal, spec=False, previous='', diagnostic=''):
    if spec:
        task = ('Independently formalize the public hardware specification as an exact mathematical '
                'function on finite bitvectors. This function defines the right side of an equality '
                'to be proved for ALL possible inputs. Derive the equations directly from the '
                'truth table or stated constraints. Check bit order, polarity, signedness and carries.')
    else:
        task = ('Implement a combinational reference model for the hardware in Lean 4. '
                'Compute the outputs from the input wires. Check widths and indexing carefully.')
    ins = ', '.join(f'p_{n} : BitVec {w}' for n,w in signal.inputs) or 'none'
    outs = ', '.join(f'{n} ({w} bits)' for n,w in signal.outputs)
    width = sum(w for _,w in signal.outputs)
    request = (task+'\n'+GUIDE+'\n<public_spec>\n'+question(item)+'\n</public_spec>\n'
               'Use the above as behavioral requirements only. Return Lean, even when the text asks '
               'for Verilog.\nInputs: '+ins+'\nOutputs in order, MSB to LSB: '+outs+
               f'\nReturn one packed BitVec {width}. Use ++ between outputs.\n')
    if previous:
        request += '\nYour previous expression:\n```lean\n'+previous[:4800]+'\n```\n'
    if diagnostic:
        request += ('\nDiagnostic:\n'+diagnostic[:2000]+'\nRe-check the public specification. '
                    'Any agent can be wrong. Return your entire corrected expression.\n')
    return request


def extract(text):
    clean = text.strip().rsplit('</think>',1)[-1].strip()
    blocks = re.findall(r'```(?:lean4?)?[ \t]*\r?\n(.*?)```',clean,re.S|re.I)
    if len(blocks)==1:
        return blocks[0].strip()
    return clean if '```' not in clean else ''


class Requests:
    """A prompt/seed shared by both arms has one physical response per task."""
    def __init__(self, folder, backends):
        self.folder=folder/'requests'
        self.folder.mkdir(exist_ok=True)
        self.backends=backends
        self.requests={}

    def ask(self, key, prompt, seed):
        name=key+'-'+str(seed)+'-'+digest(prompt)+'.json'
        if name not in self.requests:
            path=self.folder/name
            if self.backends is None:
                row=read(path)
                expected=dict(model=pair.MODELS[key][0],seed=seed,**pair.PARAMS,
                              chat_template_kwargs=dict(enable_thinking=False),
                              messages=[dict(role='user',content=prompt)])
                if row['payload']!=expected or row['finish'] not in ('length','stop'):
                    raise RuntimeError(f'Mismatched request {name}')
                fut=Future()
                fut.set_result(row['content'])
            else:
                fut=self.backends[key].submit(path,prompt,seed)
            self.requests[name]=fut
        return self.requests[name]

    def hashes(self):
        names={p.name for p in self.folder.glob('*.json')}
        if names != self.requests.keys():
            raise RuntimeError('Unaccounted model output')
        return {name:sha(self.folder/name) for name in sorted(names)}


def fresh_contract(item,sig,requests):
    body=error=''
    for seed in SPEC_SEEDS:
        prompt=lean_prompt(item,sig,True,body,error)
        body=extract(requests.ask('L',prompt,seed).result())
        _,error=kernel.evaluate(sig.inputs,sig.outputs,body,sig.rows[:1])
        if not error:
            return body
    return ''


def witness_signals(sig,rows):
    if not rows or sig.offset or any(sim.cv.is_reset(n) for n,_ in sig.inputs):
        raise ValueError('Expected combinational non-reset ports')
    for row in rows:
        if set(row)!=dict(sig.inputs).keys() or any(type(row[k])!=int or not 0<=row[k]<2**w
                                                  for k,w in sig.inputs):
            raise ValueError('Bad witness input')
    tb=sim.cv.build_stim_testbench(sig.inputs,sig.outputs,rows,False,[])
    return replace(sig,rows=rows,tb=tb)


def ce_message(ex):
    return ('Lean found a concrete disagreement on this input. Values are unsigned decimal. '
            'The independently formalized specification is fallible. Reconcile it with the '
            'public requirement before changing logic.\n'+json.dumps(ex,sort_keys=True)+'\n')


def assess(sig, verilog, ref, contract, prove):
    vs=sim.verilog(verilog,sig)
    rs=kernel.evaluate(sig.inputs,sig.outputs,ref,sig.rows)
    check=sim.compare(sig,vs,rs)
    result=dict(check=check, status='unchecked', example=None)
    if prove and contract and rs[1] is None:
        verdict=kernel.prove(sig.inputs,sig.outputs,ref,contract)
        status=verdict['status']
        if status not in ('proved','counterexample','unknown'):
            raise RuntimeError('Unexpected prover status')
        result['status']=status
        if status=='counterexample':
            row=verdict['row']
            replay=witness_signals(sig,[row])
            a,ea=kernel.evaluate(sig.inputs,sig.outputs,ref,[row])
            b,eb=kernel.evaluate(sig.inputs,sig.outputs,contract,[row])
            if ea or eb or a==b:
                raise RuntimeError('Counterexample did not replay in Lean')
            v,err=sim.verilog(verilog,replay) if vs[1] is None else (None,vs[1])
            result['example']=dict(inputs=row,reference=a[0],contract=b[0],
                                   rtl=None if err else v[0],new_input=row not in sig.rows)
    return result


def compare_witnesses(sig, codes, results, witnesses):
    # Once discovered, all distinct examples remain tests in later turns.
    for r in results:
        ex=r['example']
        if ex:
            if ex['inputs'] not in [z['inputs'] for z in witnesses]:
                witnesses.append(ex)
    if not witnesses:
        return
    tb=witness_signals(sig,[z['inputs'] for z in witnesses])
    for code,r in zip(codes,results):
        if r['check']['sv_error']:
            continue
        outputs,err=sim.verilog(code,tb)
        if err:
            r['replay_error']=err
            continue
        for v,z in zip(outputs,witnesses):
            if v!=z['contract']:
                r['rtl_disagreement']=dict(inputs=z['inputs'],rtl=v,contract=z['contract'])
                break


def eligible(r):
    return (r['status']=='proved' and r['check']['match_rate']==1.0
            and not r.get('rtl_disagreement') and not r.get('replay_error'))


def next_prompt(r, witnesses=()):
    outcome=r['check']
    vm=feedback.format_v_feedback(outcome).replace('Python','Lean')
    rm=feedback.format_p_feedback(outcome).replace('Python','Lean')
    if r['example']:
        prefix=ce_message(r['example'])
        vm=prefix+vm
        rm=prefix+rm
    if r.get('rtl_disagreement') and not r['example']:
        vm=ce_message(r['rtl_disagreement'])+vm
    if r['status']=='proved' and outcome['match_rate']<1. and not outcome['sv_error']:
        vm='Lean proved the peer equals a separate formalization. Check these mismatches.\n'+vm
        rm='Your expression passed a Lean equivalence proof. Preserve its behavior.\n'+rm
    if witnesses and not r['example'] and not r.get('rtl_disagreement'):
        other=witnesses[-1]
        message=('A different pair disagreed with a proposed specification. Check the following '
                 'input against the public requirement. The proposed output may be wrong.\n'
                 +json.dumps(dict(inputs=other['inputs'],contract=other['contract']),sort_keys=True)+'\n')
        vm=message+vm
        rm=message+rm
    return vm,rm


def run_arm(arm, item, base_v, contract, requests, pool):
    use_proof=arm=='proof' and bool(contract)
    reason='budget'
    history=[]
    witnesses=[]
    best=-1.
    chosen=carry=None
    old_v=old_r=vm=rm=''
    for turn in range(T):
        sig=sim.stimuli(item['header'],SEED+turn)
        if turn:
            msg=prompts.build_v_prompt(question(item),turn,[old_v],vm)
            vs=[requests.ask('Q',msg,SEED+turn*N+i) for i in range(N)]
        msg=lean_prompt(item,sig,False,old_r,rm)
        rs=[requests.ask('L',msg,SEED+(T+turn)*N+i) for i in range(N)]
        raw_vs=[f.result() for f in vs] if turn else base_v
        codes=[sim.prepare_dut(prompts.extract_verilog(s),sig.top) for s in raw_vs]
        refs=[extract(f.result()) for f in rs]
        jobs=[pool.submit(assess,sig,v,r,contract,use_proof) for v,r in zip(codes,refs)]
        results=[f.result() for f in jobs]
        if use_proof:
            compare_witnesses(sig,codes,results,witnesses)
        win,rate=pair.rank([r['check'] for r in results])
        if codes[win]:
            carry=(turn,win,codes[win])
        if rate>best:
            chosen=(turn,win,codes[win])
            best=rate
        # Same random-match fallback in both arms. Only a proof plus a
        # successful witness and random replay can override it in the proof arm.
        proven=next((i for i,r in enumerate(results) if eligible(r)),None)
        history.append(dict(verilog=[digest(c) for c in codes],references=[digest(r) for r in refs],
                            winner=win,checks=results,feedback_with_witness=False))
        if proven is not None:
            chosen=(turn,proven,codes[proven])
            reason='proved_and_matched'
            break
        if rate==1. and (not use_proof or not witnesses and results[win]['status']=='unknown'):
            reason='random_match'
            break
        old_v=codes[win] or old_v
        old_r=refs[win] or old_r
        vm,rm=next_prompt(results[win],witnesses)
        history[-1]['feedback_with_witness']=bool(witnesses) and turn+1<T
    picked=chosen or carry
    return dict(rounds=history,stop=reason,witnesses=len(witnesses),
                selected=list(picked[:2]) if picked else None),picked[2] if picked else ''


def run_task(out,key,item,backends,pool):
    folder=out/key
    folder.mkdir(exist_ok=True,parents=True)
    requests=Requests(folder,backends)
    contract=fresh_contract(item,sim.stimuli(item['header'],SEED,1),requests)
    seal(folder/'contract.json',dict(expression=contract))
    base=[s for _,s in initial(key,item)]
    record={}
    designs={}
    for arm in ARMS:
        log,code=run_arm(arm,item,base,contract if arm=='proof' else '',requests,pool)
        record[arm]=log
        path=folder/(arm+'.sv')
        if code and backends is not None and not path.exists():
            path.write_text(code)
        if (code and path.read_text()!=code) or (not code and path.exists()):
            raise RuntimeError(f'Changed candidate at {path}')
        designs[arm]=sha(path) if code else None
    for field in ('verilog','references'):
        if record['proof']['rounds'][0][field]!=record['control']['rounds'][0][field]:
            raise RuntimeError('Unequal starting candidates')
    trace=dict(contract=digest(contract),responses=requests.hashes(),arms=record)
    if backends is None and read(folder/'trace.json')!=trace:
        raise RuntimeError('Replay diverged at '+key)
    seal(folder/'trace.json',trace)
    return designs,sha(folder/'trace.json')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('phase',choices=['prepare','generate','replay'])
    p.add_argument('--out',type=Path,default=OUT)
    args=p.parse_args()
    os.umask(0o077)
    out=args.out.resolve()
    if out.is_relative_to(ROOT/'results'):
        p.error('Private runs only')
    out.mkdir(parents=True,exist_ok=True)
    data=selection()
    with (out/'lock').open('a') as lock, ExitStack() as stack:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        cfg=manifest(data)
        if args.phase=='prepare':
            seal(out/'manifest.json',cfg)
            print('Prepared',len(data),'tasks')
            return
        if read(out/'manifest.json')!=cfg:
            raise RuntimeError('Run settings changed')
        pair.space(out)
        backends=None
        if args.phase=='generate':
            if any((out/k).exists() for k in ('frozen.json','scoring.json','scores.json','evaluation')):
                raise RuntimeError('Run is closed')
            backends={k:pair.Inference(k,stack) for k in ('Q','L')}
        checks=stack.enter_context(ThreadPoolExecutor(10))
        tasks=stack.enter_context(ThreadPoolExecutor(24))
        jobs={tasks.submit(run_task,out,k,v,backends,checks):k for k,v in data.items()}
        designs={}
        trace_hashes={}
        for f in as_completed(jobs):
            k=jobs[f]
            designs[k],trace_hashes[k]=f.result()
            print(len(designs),k,flush=True)
        if manifest(data)!=cfg:
            raise RuntimeError('Configuration changed')
        seal(out/'traces.json',dict(sorted(trace_hashes.items())))
        if args.phase=='replay':
            seal(out/'frozen.json',dict(manifest_sha256=sha(out/'manifest.json'),
                                        tasks=dict(sorted(designs.items()))))


if __name__=='__main__':
    main()
