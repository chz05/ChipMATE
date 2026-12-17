"""Stage 1. Close disagreements between two mathematical readings before RTL work."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import tempfile
import time

import guarded_run as previous
from guarded_specs import pair, base, require, u, signature
import specfirst_equiv as equiv
import specfirst_inventory as bank

OUT = base.ROOT/'runs/specfirst'
ROOT = OUT/'specifications'
N_REPAIR = 2
MAX_TOKENS = 8192
FILES = u.SOURCES + [
    'specfirst_specs.py','specfirst_equiv.py','specfirst_inventory.py','guarded_specs.py',
    'guarded_direct.py','guarded_run.py','cegis_all_specs.py','cegis_relation.py',
    'cegis_diagnose.py','enhanced_witness.py','examples_replay.py','examples_proof.py',
    'examples_state.py','examples_bank.py','select_import.py','proof_pilot.py']


def digest(models):
    return base.digest(json.dumps(models, sort_keys=True, ensure_ascii=False))


def settings(data, readings):
    require(data.keys() == readings.keys() and len(data) == 297, 'Incomplete task set')
    return dict(specs=digest(readings), public=pair.config(data,False)['public_sha256'],
                engine=pair.sha(Path(os.environ['LEAN_BIN'])), scripts=base.versions(FILES),
                checkpoint=list(u.INK), repair_limit=N_REPAIR,
                template=payload('',0), missing_budget=2)


def payload(prompt, step):
    body=previous.direct.request(prompt,step)
    body.update(seed=1820+step,max_tokens=MAX_TOKENS)
    return body


def issue_prompt(item, state, direction, conflict=None):
    sig=signature(item)
    require(set(item)=={'question','header'}, 'Only public description and ports')
    if state:
        q=u.state.prompt(item,sig,direction)
    else:
        q=previous.specs.prompt(item,direction,False)
        if sig.clock:
            q+='\nThe additional input p_previous packs all pre-edge outputs in the stated order. Model one rising edge. Return UNSUPPORTED if extra hidden state is required.'
    if conflict:
        # Do not provide either answer, existing spec source, Python or implementation.
        inputs = {k:conflict[k] for k in ('inputs','rows') if k in conflict}
        q+=('\nTwo mathematical readings disagree on this input or input trace: '+
            json.dumps(inputs,sort_keys=True,separators=(',',':'))+
            '\nRe-derive the intended result from the public requirement alone. '
            'Account for all other inputs too. Never special-case the example. '
            'Check reset priority, latency, bit order and default values.')
    q+=('\nUse exactly the required Lean format and no explanation. Do not use Python, '
        'Verilog, theorem statements or proof tactics. No placeholder terms.')
    return q


def obtain(path, item, state, direction, step, witness, complete):
    q=issue_prompt(item,state,direction,witness)
    req=payload(q,step)
    if len(req['prompt'].encode())>35000:
        return 'context',None
    text,rec=complete(path,req)
    require(text==u.validate(rec,req),'Incorrect spec request')
    if state:
        text=previous.format_state(signature(item),text.strip())
    status,model=u.classify('C' if state else 'B',item,text,rec['finish'])
    if state and model and not model['reset']:
        return 'reset_missing',None
    return status,model


def resolve(folder,item,initial,complete):
    """No voting. Accept the first pair with a kernel-checked agreement."""
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    models=list(initial)
    require(len(models)<=2,'Unexpected number of readings')
    state=isinstance(models[0],dict) if models else bool(signature(item).clock)
    trials=[]
    requests=[]
    winner=None
    witness=None
    def test(i,j):
        nonlocal winner,witness
        dest=folder/f'check_{i}_{j}'
        verdict=equiv.check_pair(dest,item,[models[i],models[j]])
        record=dict(i=i,j=j,**verdict)
        trials.append(record)
        if verdict['status']=='proved':
            require((dest/'Agreement.lean').is_file(), 'Missing agreement')
            winner=[i,j]
        elif verdict['status']=='conflict':
            require((dest/'Conflict.lean').is_file(), 'Missing refutation')
            witness=verdict['witness']
        return verdict['status']
    def propose(n,direction,issue):
        path=folder/f'answer{n}.json'
        status,model=obtain(path,item,state,direction,n,issue,complete)
        requests.append(dict(step=n,status=status,returned=model is not None))
        if model is not None:
            models.append(model)
            return len(models)-1
        return None
    initial_status=status=test(0,1) if len(models)==2 else 'missing'
    # Missing readings get at most two calls. The first pair makes no reference
    # to another answer. Do not silently turn an unknown proof into a conflict.
    for n in range(2):
        if len(models)>=2:
            break
        propose(n,len(models),None)
        if len(models)==2:
            status=test(0,1)
    if status in ('conflict','reset_conflict'):
        for n in range(N_REPAIR):
            j=propose(2+n,n%2,witness)
            if j is None:
                continue
            for i in range(j):
                status=test(i,j)
                if winner:
                    break
            if winner:
                break
    if not winner and witness:
        status='conflict'
    selected=[models[i] for i in winner] if winner else []
    return dict(initial=initial_status,gate=status,models=selected,winner=winner,
                trials=trials,requests=requests,spec_calls=sum(x['status']!='context' for x in requests),
                files=base.fingerprint(folder))


def inputs():
    data,_,plan=previous.specs.source()
    readings=bank.inventory(data,plan)
    return data,readings,settings(data,readings)


def validate(data,readings,cfg):
    require(pair.read(ROOT/'manifest.json')==cfg,'Different specification setup')
    result=pair.read(ROOT/'sealed.json')
    require(result['config']==cfg and data.keys()==result['tasks'].keys(),'Incorrect inventory')
    for k,row in result['tasks'].items():
        path=ROOT/'items'/k
        require(row['files']==base.fingerprint(path),'Specification inputs changed '+k)
        require((row['gate']=='proved')==(len(row['models'])==2),'Invalid spec decision')
        if row['gate']=='proved':
            i,j=row['winner']
            require(i<j and row['trials'][-1]=={'i':i,'j':j,'status':'proved'} and
                    (path/f'check_{i}_{j}'/'Agreement.lean').is_file(), 'Unproved pair')
    return result['tasks']


def connect(stack):
    # Model initialization can overlap the proof-only checks on existing pairs.
    for n in range(180):
        try:
            return u.Endpoint('I',stack).api
        except OSError:
            if n==179:
                raise
            time.sleep(5)


def run(workers=12,replay=False):
    ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (OUT/'run.lock').open('a') as fp, ExitStack() as stack:
        fcntl.flock(fp,fcntl.LOCK_EX|fcntl.LOCK_NB)
        data,readings,cfg=inputs()
        if not replay:
            u.open_run(OUT)
            pair.seal(ROOT/'manifest.json',cfg)
            startup=stack.enter_context(ThreadPoolExecutor(1))
            api=startup.submit(connect,stack)
        else:
            validate(data,readings,cfg)
            api=None
        dest=ROOT/'items'
        start=Path(stack.enter_context(tempfile.TemporaryDirectory())) if replay else dest
        def complete(path,body):
            incoming=dest/path.relative_to(start)
            text,rec=previous.direct.complete(None if replay else api.result(),incoming,body)
            if replay:
                pair.seal(path,rec)
            return text,rec
        def one(k):
            cp=ROOT/'checkpoints'/(k+'.json')
            if cp.exists() and not replay:
                row=pair.read(cp)
                require(row['files']==base.fingerprint(dest/k),'Changed checkpoint')
                return row
            row=resolve(start/k,data[k],readings[k],complete)
            require(sum(n.startswith('answer') for n in row['files'])==row['spec_calls'],
                    'Orphaned request '+k)
            if replay:
                require(pair.read(cp)==row,'Changed replay '+k)
            else:
                cp.parent.mkdir(parents=True,exist_ok=True)
                pair.seal(cp,row)
            return row
        jobs=sorted(data,key=lambda k:(-len(readings[k]),k))
        rows={}
        with ThreadPoolExecutor(workers) as pool:
            futures={pool.submit(one,k):k for k in jobs}
            for f in as_completed(futures):
                k=futures[f]
                row=rows[k]=f.result()
                print(len(rows),len(jobs),k,row['initial'],row['gate'],row['spec_calls'],flush=True)
        require(settings(data,readings)==cfg,'Changed specification protocol')
        result=dict(config=cfg,tasks={k:rows[k] for k in sorted(rows)})
        if replay:
            require(result==pair.read(ROOT/'sealed.json'),'Replay mismatch')
            pair.seal(ROOT/'audited.json',dict(sealed=pair.sha(ROOT/'sealed.json'),replayed=len(rows)))
        else:
            u.open_run(OUT)
            pair.seal(ROOT/'sealed.json',result)
        print({s:dict(Counter(r[s] for r in rows.values())) for s in ['initial','gate']},
              'requests',sum(r['spec_calls'] for r in rows.values()))


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument('--workers',type=int,default=12)
    parser.add_argument('--replay',action='store_true')
    run(**vars(parser.parse_args()))
