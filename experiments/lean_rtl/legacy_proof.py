"""Conservative proof and repair pass on frozen ChipMATE / Nat-reference trajectories.

Generation can read public questions and the original paired agents' responses.
It cannot use historical grades, references or benchmark tests for selection.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import re
import shutil

import legacy_inputs
import legacy_theorem as theorem
import proof_more as more
import proof_pilot as pilot
from paired_agents import lean_reference, sim, prompts, read, seal, sha
from proof_pilot import pair, digest

OUT = pair.ROOT/'runs/legacy_proof'
NO_STEP = {'vev2/Prob028_m2014_q4a', 'rtllm/clkgenerator'}
BLIND_SEEDS = (1301,1302)
REPAIR_SEED = 1401
SEQUENTIAL_PROBES = 12


def digest_code(code):
    return digest(code) if code else None


def unsupported(key):
    return key in NO_STEP


def manifest(data,stamp):
    files = ['legacy_inputs.py','legacy_theorem.py','legacy_proof.py','paired_agents.py',
             'paired_audit.py','lean_reference.py','mate_sim.py','proof_kernel.py',
             'proof_pilot.py','proof_more.py','proof_temporal.py','proof_resets.json',
             'isolated.py','isolated_exec.c','rtlflow.py','plan_review.py','plan_review_more.py']
    sources = {f:sha(pair.ROOT/f) for f in files}
    for f in ('prompts.py','cross_verify.py','feedback.py'):
        sources['chipmate/'+f] = sha(pair.ROOT.parents[1]/'chipmate'/f)
    return dict(ids=sorted(data),scripts=sources,archive=stamp,public_sha256=stamp['public_sha256'],
                models={k:list(pair.MODELS[k]) for k in ('Q','L')},precision='bf16',
                settings=pair.PARAMS, thinking=False,blind_seeds=list(BLIND_SEEDS),
                spec_seeds=list(pilot.SPEC_SEEDS),repair_seed=REPAIR_SEED,
                pairs=pair.PAIRS,stimuli=sim.NUM_TESTS,probes=SEQUENTIAL_PROBES,
                tools={n:sha(Path(p)) for n,p in [('lean',os.environ['LEAN_BIN']),
                       ('iverilog',shutil.which('iverilog')),('vvp',shutil.which('vvp'))]})


def blind_prompt(item,sig,rows):
    sample = {n:0 for n,_ in sig.outputs}
    prompt = ('Compute the expected digital output directly from the public requirements for the '
              'given input sequence. Use only this question. Do not write code or explain. '
              'If under-specified return UNKNOWN. Return one JSON array of output objects, '
              'exactly one object per data cycle in chronological order. Use the exact output '
              'names and unsigned decimal integers, including 0 or 1 for one-bit outputs.\n'
              '<requirements>\n'+pilot.question(item)+'\n</requirements>\n')
    if sig.offset:
        prompt += ('Start with zero state. Every row is a rising edge, observe outputs just '
                   'after the edge. Apply these warmup inputs first without reporting them: '
                   +json.dumps(sig.rows[:sig.offset])+'\n')
    return (prompt+'Data inputs: '+json.dumps(rows)+'\nRequired result shape only '
            '(zeros are placeholders): '+json.dumps([sample]*len(rows))+'\nReturn values only.')


def parse_prediction(text, sig, n):
    cleaned = text.strip().rsplit('</think>',1)[-1].strip()
    match = re.fullmatch(r'```(?:json)?\s*(.*?)\s*```',cleaned,re.S|re.I)
    try:
        def unique(fields):
            obj = dict(fields)
            if len(obj)!=len(fields):
                raise ValueError('Duplicate field')
            return obj
        values = json.loads(match[1] if match else cleaned,object_pairs_hook=unique)
    except (ValueError,RecursionError):
        return None
    if type(values) is not list or len(values)!=n:
        return None
    for row in values:
        if (not isinstance(row,dict) or set(row)!=dict(sig.outputs).keys()
                or any(type(row[k]) is not int or not 0<=row[k]<2**w for k,w in sig.outputs)):
            return None
    return values


def independent(req,item,sig,ex):
    # No candidate, proposed answer, proof diagnostic or testbench is in this prompt.
    prompt = blind_prompt(item,sig,ex['rows'])
    for seed in BLIND_SEEDS:
        reply = req.ask('Q',prompt,seed).result()
        if reply.strip().upper()=='UNKNOWN':
            return 'abstained'
        values = parse_prediction(reply,sig,len(ex['rows']))
        if values is not None:
            return 'confirmed' if values==ex['contract'] else 'disagrees'
    return 'invalid'


def reference(sig,code):
    return pair.reference('lean',code,sig)


def probes(sig):
    cases = theorem.domain_rows(sig)
    if not sig.offset:
        return [[case[0] for case in cases]]
    # Each pair of cycles is a separate, freshly initialized RTL simulation.
    return cases[:SEQUENTIAL_PROBES]


def first_rtl_difference(item,sig,code,ref,contract):
    """Use the proved domain to look for an actual RTL mismatch."""
    for rows in probes(sig):
        ts = more.on_trace(item,sig,rows)
        prediction,err = reference(ts,ref)
        if err:
            return None,'reference_error'
        actual,err = sim.verilog(code,ts)
        if err:
            return None,'rtl_error'
        if prediction==actual:
            continue
        if not sig.offset:
            idx = next(i for i,(x,y) in enumerate(zip(prediction,actual)) if x!=y)
            rows = [rows[idx]]
        return make_witness(item,sig,code,ref,contract,rows,True)
    return None,'probe_match'


def make_witness(item,sig,code,ref,contract,rows,proved):
    ts = more.on_trace(item,sig,rows)
    prediction,err = reference(ts,ref)
    if err:
        return None,'reference_error'
    expected,err = more.run_lean(ts,contract)
    if err:
        return None,'contract_error'
    if (expected==prediction)!=proved:
        return None,'inconsistent_probe'
    actual,err = sim.verilog(code,ts)
    if err:
        return None,'rtl_error'
    if actual==expected:
        return None,'rtl_agrees_with_contract'
    return dict(rows=rows, reference=prediction, contract=expected, rtl=actual),'witness'


def check_original(item,sig,code,ref,contract):
    result = theorem.decide(sig,ref,contract)
    if result['status']=='unknown':
        return result,None,'unknown'
    if result['status']=='counterexample':
        ex,outcome = make_witness(item,sig,code,ref,contract,result['rows'],False)
    elif result['status']=='proved':
        ex,outcome = first_rtl_difference(item,sig,code,ref,contract)
    else:
        raise ValueError('Unexpected Lean decision')
    return result,ex,outcome


def vet(key,item,sig,code,ref,contract,ex):
    """Only allow replacement after all checks, without any grading data."""
    if not code or not ref:
        return 'empty'
    ts = more.on_trace(item,sig,ex['rows'])
    actual,err = sim.verilog(code,ts)
    if err or actual!=ex['contract']:
        return 'rtl_witness_fail'
    predicted,err = reference(ts,ref)
    if err or predicted!=ex['contract']:
        return 'lean_witness_fail'
    signals = [sig]
    if key in more.LOW:
        # Keep the original agent's random vectors as well as the public reset correction.
        signals.append(sim.stimuli(item['header'],pair.SEED+item['selected'][0]))
    for data in signals:
        v = sim.verilog(code,data)
        if v[1] or sim.compare(data,v,reference(data,ref))['match_rate']!=1.:
            return 'random_fail'
    if theorem.decide(sig,ref,contract)['status']!='proved':
        return 'proof_fail'
    _,outcome = first_rtl_difference(item,sig,code,ref,contract)
    return 'accepted' if outcome=='probe_match' else 'rtl_probe_fail'


def repair_requests(req,item,sig,ex,need_lean):
    question = pilot.question(item)
    hint = ('A separate reading of the specification supports the proposed output on this input. '
            'Check it against the public requirements. Return the complete corrected implementation '
            'without commentary. Do not special-case the given input.\n')
    if sig.offset:
        hint += ('Rows are consecutive rising edges, sampling outputs just after each edge. '
                 'First apply these warmup inputs: '+json.dumps(sig.rows[:sig.offset])+'\n')
    hint += 'Data inputs: '+json.dumps(ex['rows'])+'\nProposed outputs: '+json.dumps(ex['contract'])
    v_prompt = prompts.build_v_prompt(question,pair.TURNS,[item['code']],
                                      hint+'\nObserved RTL outputs: '+json.dumps(ex['rtl']))
    vs = [req.ask('Q',v_prompt,REPAIR_SEED+i) for i in range(pair.PAIRS)]
    if need_lean:
        r_prompt = lean_reference.build_prompt(question,sig.inputs,sig.outputs,pair.TURNS,
                                               item['ref'][:6000],
                                               hint+'\nYour outputs: '+json.dumps(ex['reference']))
        rs = [req.ask('L',r_prompt,REPAIR_SEED+pair.PAIRS+i) for i in range(pair.PAIRS)]
    codes = [sim.prepare_dut(prompts.extract_verilog(v.result()),sig.top) for v in vs]
    refs = ([lean_reference.extract(r.result()) for r in rs] if need_lean else
            [item['ref']]*pair.PAIRS)
    return list(zip(codes,refs))


def try_repair(key,item,sig,req,contract,ex,trace,pool):
    # Prefer witnessed alternatives already in the original, score-blind trajectory.
    proved = trace['decision']['status']=='proved'
    seen = set()
    def attempt(code,ref,origin):
        if (not code or not ref or code==item['code'] or (code,ref) in seen):
            return False
        seen.add((code,ref))
        status = pool.submit(vet,key,item,sig,code,ref,contract,ex).result()
        trace['attempts'].append(dict(source=origin,rtl=digest(code),ref=digest(ref),status=status))
        return status=='accepted'
    for r in sorted(item['candidates'], key=lambda v:-v['rate']):
        ref = item['ref'] if proved else r['ref']
        if attempt(r['code'],ref, ['archived',r['turn'],r['index']]):
            return r['code'],'archived'
    for i,(code,ref) in enumerate(repair_requests(req,item,sig,ex,not proved)):
        if attempt(code,ref,['new',i]):
            return code,'repaired'
    return item['code'],'kept_after_repair'


def augment(key,item,req,pool):
    original = item['code']
    trace = dict(contract=None,decision=None,witness=None,blind=None,attempts=[],evidence=None)
    if not original:
        return original,'no_submission',trace
    if not item['ref']:
        return original,'no_reference',trace
    if unsupported(key):
        return original,'unsupported_timing',trace
    seed = pair.SEED+item['selected'][0]
    short = more.stimuli(key,item,seed,2)
    contract = more.formalize(item,short,req,pool)
    if not contract:
        return original,'no_contract',trace
    trace['contract'] = digest(contract)
    sig = more.stimuli(key,item,seed)
    decision,ex,reason = pool.submit(check_original,item,sig,original,item['ref'],contract).result()
    trace.update(decision=decision,witness=ex,evidence=reason)
    if ex is None:
        return original,reason,trace
    trace['blind'] = independent(req,item,sig,ex)
    if trace['blind']!='confirmed':
        return original,'unconfirmed',trace
    chosen,action = try_repair(key,item,sig,req,contract,ex,trace,pool)
    return chosen,action,trace


def run_task(out,key,item,backends,pool):
    folder = out/key
    folder.mkdir(parents=True,exist_ok=True)
    req = pilot.Requests(folder,backends)
    code,action,trace = augment(key,item,req,pool)
    designs = dict(baseline=digest_code(item['code']),proof=digest_code(code))
    changed = designs['baseline']!=designs['proof']
    if changed!=(action in ('archived','repaired')):
        raise ValueError('Unexpected replacement')
    if changed and (trace['blind']!='confirmed' or not trace['witness']
                    or trace['attempts'][-1]['status']!='accepted'
                    or trace['attempts'][-1]['rtl']!=designs['proof']):
        raise ValueError('Unsubstantiated replacement')
    path = folder/'Design.sv'
    if code and backends is not None and not path.exists():
        path.write_text(code)
    if (code and (path.is_symlink() or path.read_text()!=code)) or (not code and os.path.lexists(path)):
        raise ValueError(f'Different selected design for {key}')
    trace.update(action=action,designs=designs,responses=req.hashes())
    record = folder/'trace.json'
    if backends is None and read(record)!=trace:
        raise ValueError('Replay diverged at '+key)
    seal(record,trace)
    return designs,sha(record),action


def execute(out,phase,workers):
    with (out/'lock').open('a') as lock, ExitStack() as stack:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        data,stamp = legacy_inputs.load()
        cfg = manifest(data,stamp)
        if phase=='prepare':
            seal(out/'manifest.json',cfg)
            print('Prepared',len(data),'tasks with',stamp['pairs'],'old pairs')
            return
        if read(out/'manifest.json')!=cfg:
            raise ValueError('Run version changed')
        pair.space(out)
        backends = None
        if phase=='generate':
            if any((out/k).exists() for k in ('frozen.json','scoring.json','scores.json','evaluation')):
                raise ValueError('Generation closed')
            backends = {k:pair.Inference(k,stack) for k in ('Q','L')}
        checks = stack.enter_context(ThreadPoolExecutor(workers))
        active = stack.enter_context(ThreadPoolExecutor(112))
        futures = {active.submit(run_task,out,k,data[k],backends,checks):k
                   for k in sorted(data,key=lambda k:-len(data[k]['question']))}
        designs,hashes = {},{}
        for f in as_completed(futures):
            k = futures[f]
            try:
                designs[k],hashes[k],action = f.result()
            except Exception:
                print('Interrupted at',k,flush=True)
                raise
            print(len(designs),k,action,flush=True)
        if manifest(*legacy_inputs.load())!=cfg:
            raise ValueError('Changed generation inputs')
        seal(out/'traces.json',dict(sorted(hashes.items())))
        if phase=='replay':
            seal(out/'frozen.json',dict(manifest_sha256=sha(out/'manifest.json'),
                                       traces_sha256=sha(out/'traces.json'),
                                       tasks=dict(sorted(designs.items()))))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase',choices=['prepare','generate','replay'])
    parser.add_argument('--out',type=Path,default=OUT)
    parser.add_argument('--workers',type=int,default=32,choices=range(1,65),metavar='N')
    args = parser.parse_args()
    os.umask(0o077)
    path = args.out.resolve()
    if path.is_relative_to(pair.ROOT/'results') or path.is_relative_to(pair.BASE):
        parser.error('Select a private output directory')
    path.mkdir(parents=True,exist_ok=True)
    execute(path,args.phase,args.workers)
