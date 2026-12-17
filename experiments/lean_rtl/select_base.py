"""Immutable V+P controls. No Lean request or benchmark evaluation in this module."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from hashlib import sha256
import fcntl
import os

import tri_vp
from tri_inputs import (OUT as PREVIOUS, ROOT, check_v, compat, fingerprint, open_run,
                        pair, payload, question, require, validate)

OUT = ROOT/'runs'/'lean_select'
ORIGINAL = '004f191a1e05772c1206dada7f22425cf743e9f0aa43ee902e23f942c112fd5f'
CONTROL = OUT/'baseline'


def digest(code):
    return sha256(code.encode()).hexdigest() if code else None


def v_source(key,item):
    prompt=pair.prompts.build_v_prompt(question(item),0,[],'')
    return [validate(pair.read(compat.OUT/'first'/key/f'v{i}.json'),payload('V',prompt,42+i))
            for i in range(3)]


def versions(files):
    return {f:pair.sha(ROOT/f) for f in files}


def config(data):
    cfg=pair.config(data,False)
    cfg['roles']={'verilog':'V','python':'P'}
    cfg['checkpoints'].pop('L',None)
    cfg.update(initial_hash=ORIGINAL,
               p_source=pair.sha(PREVIOUS/'initial/P/sealed.json'),
               verilog={k:[pair.sha(compat.OUT/'first'/k/f'v{j}.json') for j in range(3)]
                        for k in sorted(data)})
    cfg['scripts'].update(versions(['select_base.py','tri_vp.py','tri_inputs.py','chipmate_v_compat.py']))
    return cfg


def cross(signal, codes, sims, texts):
    """Original 3x3 control with the task's own top name, including non-VE tasks."""
    refs=[pair.prompts.extract_python(t) for t in texts]
    ps=[tri_vp._python(ref,signal) for ref in refs]
    p=tri_vp.Pool(codes,refs,signal,sims,ps,[],0)
    p.scores=[p._score(v) for v in sims]
    p.pick=max(range(3),key=p.scores.__getitem__)
    if p.scores[p.pick]<0:
        p.pick=next((i for i,c in enumerate(codes) if c),0)
    return p


def responses(root, item):
    prompt=pair.prompts.build_p_prompt(question(item),0,[],'')
    return [validate(pair.read(root/'turn_0'/f'r{j}.json'),payload('P',prompt,51+j)) for j in range(3)]


def pool_codes(key,item,turns):
    top=pair.sim.rtlflow.interface(item['header'])['top']
    texts=v_source(key,item)
    for t in range(1,turns):
        folder=CONTROL/'python'/key/f'turn_{t}'
        texts.extend(pair.read(folder/f'v{i}.json')['content'] for i in range(3))
    return [compat.normalize(pair.prompts.extract_verilog(raw),top) for raw in texts]


def task(key,item,agents,simulator,checks,prior):
    pair.space(CONTROL)
    q=question(item)
    signal=pair.sim.stimuli(item['header'],pair.SEED)
    codes=pool_codes(key,item,1)
    sims=[simulator.submit(pair.sim.verilog,c,signal) for c in codes]
    root=CONTROL/'python'/key
    if key.startswith('vev2/'):
        initial=root/'turn_0'
        initial.mkdir(parents=True,exist_ok=True)
        for j in range(3):
            path=PREVIOUS/'initial/P'/key.split('/')[1]/f'p{j}.json'
            pair.seal(initial/f'r{j}.json',pair.read(path))
    # This is the original repository routine with the original V and P endpoints.
    # Its stopping rule, feedback formatter, responses, seeds and winner are untouched.
    result=pair.trace_arm(CONTROL,key,'python',q,item['header'],(signal,codes,sims),
                          agents,simulator,checks)
    first=cross(signal,codes,[s.result() for s in sims],responses(root,item))
    turns=len(result['history'])
    codes=pool_codes(key,item,turns)
    hashes=[digest(c) for c in codes]
    idx=result['selected']
    native=3*idx[0]+idx[1] if idx is not None else 0
    require(hashes[native]==result['design'],'Wrong native decision')
    if key.startswith('vev2/'):
        require(prior[key.split('/')[1]]['vp']==hashes[first.pick],'Old VP selection changed')
    return dict(pool=hashes,vp=first.pick,native=native,turns=turns,
                first=first.record(),files=fingerprint(root))


def verify(data):
    frozen=pair.read(CONTROL/'sealed.json')
    require(frozen['manifest']==pair.sha(CONTROL/'manifest.json') and
            pair.read(CONTROL/'manifest.json')==config(data) and
            data.keys()==frozen['tasks'].keys(), 'Baseline configuration changed')
    for key,r in frozen['tasks'].items():
        require(r['files']==fingerprint(CONTROL/'python'/key) and
                [digest(c) for c in pool_codes(key,data[key],r['turns'])]==r['pool'],
                'Changed V+P trajectory')
    return frozen['tasks']


def run():
    data=pair.public()
    require(len(data)==297 and pair.sha(PREVIOUS/'frozen.json')==ORIGINAL,'Unknown control')
    check_v({k.split('/')[1]:v for k,v in data.items() if k.startswith('vev2/')})
    prior=pair.read(PREVIOUS/'frozen.json')['tasks']
    CONTROL.mkdir(parents=True,exist_ok=True)
    with ExitStack() as stack:
        lock=stack.enter_context((CONTROL/'lock').open('a'))
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        open_run(OUT)
        cfg=config(data)
        pair.seal(CONTROL/'manifest.json',cfg)
        agents={'verilog':pair.Inference('V',stack),'python':pair.Inference('P',stack)}
        sim,checks,active=[stack.enter_context(ThreadPoolExecutor(n)) for n in (16,20,48)]
        stack.enter_context(compat.adapter())
        keys=sorted(data,key=lambda k:(k.startswith('vev2/'),-len(data[k]['question']),k))
        jobs={active.submit(task,k,data[k],agents,sim,checks,prior):k for k in keys}
        records={}
        for n,f in enumerate(as_completed(jobs),1):
            records[jobs[f]]=f.result()
            if n%10==0 or n==len(jobs):
                print(n,'tasks,',sum(r['turns'] for r in records.values()),'native rounds',flush=True)
        require(cfg==config(data),'Original agent code changed')
        open_run(OUT)
        pair.seal(CONTROL/'sealed.json',dict(manifest=pair.sha(CONTROL/'manifest.json'),
                                            tasks={k:records[k] for k in sorted(data)}))
    verify(data)


if __name__=='__main__':
    os.umask(0o077)
    run()
