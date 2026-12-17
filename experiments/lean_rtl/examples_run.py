"""Generate Lean specifications without access to candidates, tests or grades."""
import argparse
from concurrent.futures import ThreadPoolExecutor,as_completed
from contextlib import ExitStack
import fcntl
import os

import select_base as base
import select_spec as specs
from tri_inputs import INK,Endpoint,open_run,pair,payload,validate,require,fingerprint

OUT=base.ROOT/'runs'/'lean_examples'
PRIOR=base.OUT/'specs'


def config(arm,data):
    files=['examples_run.py','select_spec.py','select_import.py','select_base.py',
           'tri_inputs.py','proof_pilot.py','dual_agent.py','dual_checks.py','proof_kernel.py',
           'loop_laws.py','loop_tables.py','loop_transitions.py']
    if arm!='A':
        files.append('examples_bank.py')
    if arm=='C':
        files.append('examples_state.py')
    return dict(arm=arm,model=list(INK),scripts=base.versions(files),params=pair.PARAMS,
                max_tokens=3072,seeds=[830,831,833,834,840],
                public=pair.config(data,False)['public_sha256'],
                cache=pair.sha(PRIOR/'sealed.json') if arm=='A' else None)


def check_stage(folder,config,keys):
    sealed=pair.read(folder/'sealed.json')
    require(pair.read(folder/'manifest.json')==config and
            sealed['manifest']==pair.sha(folder/'manifest.json') and sealed['tasks'].keys()==keys,
            'Incomplete stage or configuration drift')
    for k,v in sealed['tasks'].items():
        require(fingerprint(folder/'all'/k)==v['files'],'Changed record: '+k)
    return sealed['tasks']


def execute(folder,cfg,keys,worker,width):
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        open_run(OUT)
        initial=cfg()
        pair.seal(folder/'manifest.json',initial)
        records={}
        with ThreadPoolExecutor(width) as pool:
            jobs={pool.submit(worker,k):k for k in keys}
            for i,f in enumerate(as_completed(jobs),1):
                try:
                    records[jobs[f]]=f.result()
                except Exception as exc:
                    for pending in jobs:
                        pending.cancel()
                    raise RuntimeError('Stage failed: '+jobs[f]) from exc
                if i%20==0 or i==len(keys):
                    print(i,'/',len(keys),'completed,',sum('spec'in r for r in records.values()),
                          'with spec',flush=True)
        require(initial==cfg(),'Configuration changed')
        open_run(OUT)
        pair.seal(folder/'sealed.json',dict(manifest=pair.sha(folder/'manifest.json'),
                                           tasks={k:records[k] for k in sorted(keys)}))
    return check_stage(folder,initial,set(keys))


def generate(arm):
    data=pair.public()
    require(len(data)==297,'Wrong public corpus')
    folder=OUT/arm/'specs'
    specs.DEST=folder
    prior=pair.read(PRIOR/'sealed.json')['tasks'] if arm=='A' else {}
    if arm!='A':
        import examples_bank as bank
        bank.preflight(data)
    if arm=='C':
        import examples_state as state
    with ExitStack() as stack:
        api=Endpoint('I',stack)
        def generate_one(key):
            item=data[key]
            dest=folder/'all'/key
            if arm=='C':
                return state.build(dest,item,api.ask)
            def request(path,prompt,seed,limit):
                if arm=='A' and not key.startswith('vev2/'):
                    old=PRIOR/key/path.name
                    require(pair.sha(old)==prior[key]['files'][path.name],'Changed control response')
                    record=pair.read(old)
                    answer=validate(record,payload('I',prompt,seed,limit))
                    pair.seal(path,record)
                    return answer
                if arm=='B':
                    prompt=bank.augment(item,prompt)
                return api.ask(path,prompt,seed,limit)
            # The all/ prefix requests two Inkling readings on EVERY suite,
            # bypassing the earlier VerilogEval mixed-model shortcut.
            result=specs.build('all/'+key,item,None,request)
            if arm=='B':
                result['examples']=bank.names(item)
            if arm=='A' and not key.startswith('vev2/'):
                require(result==prior[key],'Replayed control changed')
            return result
        keys=sorted(data,key=lambda k:(not k.startswith('vev2/') if arm=='A' else k.startswith('vev2/'),
                                      -len(data[k]['question']),k))
        execute(folder,lambda:config(arm,data),keys,generate_one,48)


if __name__=='__main__':
    os.umask(0o077)
    p=argparse.ArgumentParser()
    p.add_argument('arm',choices=['A','B','C'])
    generate(p.parse_args().arm)
