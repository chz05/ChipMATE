"""Blind, incremental 16k rescue of clipped Inkling specification readings."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
from queue import Queue
from types import SimpleNamespace

import examples_run as gen
import examples_fixed as fixed
import examples_state as state
import select_base as base
from tri_inputs import (INK, Endpoint, pair, payload, validate, require, parse_spec,
                        open_run, check, fingerprint)
from select_import import signature

ROOT=base.ROOT/'runs'/'lean_upgrade'
OLD=gen.OUT
LIMIT=16384
SOURCES=['upgrade_specs.py','tri_inputs.py','examples_run.py','examples_fixed.py',
         'examples_state.py','select_base.py','select_spec.py','examples_bank.py',
         'select_import.py','dual_checks.py','proof_kernel.py','paired_agents.py']


class Fleet:
    """At most width in-flight requests per server. No retries on a different model."""
    def __init__(self, stack, width):
        pair.MODELS['I']=INK
        api=pair.Inference('I',stack)
        self.slots=Queue()
        for _ in range(width):
            for port in api.ports:
                proxy=SimpleNamespace(name=api.name,ports=[port],request=api.request)
                self.slots.put(SimpleNamespace(role='I',api=proxy))
        self.workers=self.slots.qsize()

    def ask(self,path,prompt,seed,limit):
        req=payload('I',prompt,seed,limit)
        if path.exists():
            return validate(pair.read(path),req)
        endpoint=self.slots.get()
        try:
            return Endpoint.ask(endpoint,path,prompt,seed,limit)
        finally:
            self.slots.put(endpoint)


def settings(data):
    return dict(inputs=pair.config(data,False)['public_sha256'],checkpoint=list(INK),
                specs={a:pair.sha(OLD/a/'specs/sealed.json') for a in 'BC'},
                scripts=base.versions(SOURCES),limit=LIMIT,model_request=payload('I','',0,LIMIT))


def schedule(data):
    tasks={}
    for arm in 'BC':
        for k,v in fixed.spec_records(arm,data).items():
            for i in range(2):
                name='AB'[i] if arm=='B' else i
                if name in v.get('readings',[]):
                    continue
                for a in range(2):
                    path=OLD/arm/'specs/all'/k/f'reading{i}_{a}.json'
                    if not path.exists():
                        continue
                    raw=pair.read(path)
                    if raw['finish']!='length':
                        continue
                    user=raw['payload']['messages'][0]['content']
                    validate(raw,payload('I',user,830+i*3+a,3072))
                    tasks[f'{arm}/{k}/{i}']=raw['payload']|dict(max_tokens=LIMIT)
                    break
    return tasks


def classify(arm,item,text,finish):
    sig=signature(item)
    if finish=='length':
        return 'limit',None
    if 'UNSUPPORTED' in text:
        return 'unsupported',None
    try:
        spec=parse_spec(sig,text) if arm=='B' else state.parse(sig,text)
    except (check.Invalid,ValueError):
        return 'invalid',None
    return 'typed',spec


def process(path,job,item,req,ask):
    dst=path/'all'/job
    dst.mkdir(parents=True,exist_ok=True)
    answer=ask(dst/'answer.json',req['messages'][0]['content'],req['seed'],LIMIT)
    raw=pair.read(dst/'answer.json')
    require(answer==validate(raw,req),'Different answer')
    status,spec=classify(job[0],item,answer,raw['finish'])
    if spec is not None:
        pair.seal(dst/'typed.json',dict(spec=spec))
    return dict(status=status,tokens=raw['tokens'],files=fingerprint(dst))


def execute(path,config,keys,fn,workers):
    path.mkdir(exist_ok=True,parents=True)
    with (path/'lock').open('a') as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        open_run(ROOT)
        cfg=config()
        pair.seal(path/'manifest.json',cfg)
        if (path/'sealed.json').exists():
            return gen.check_stage(path,cfg,set(keys))
        rows={}
        with ThreadPoolExecutor(workers) as pool:
            jobs={pool.submit(fn,k):k for k in keys}
            for i,future in enumerate(as_completed(jobs),1):
                k=jobs[future]
                try:
                    rows[k]=future.result()
                except BaseException:
                    for pending in jobs:
                        pending.cancel()
                    raise
                if not i%10 or i==len(keys):
                    pair.space(ROOT)
                    print(i,'/',len(keys),flush=True)
        require(cfg==config(),'Configuration changed')
        open_run(ROOT)
        pair.seal(path/'sealed.json',dict(manifest=pair.sha(path/'manifest.json'),
                                          tasks={k:rows[k] for k in sorted(keys)}))
    return gen.check_stage(path,cfg,set(keys))


def load(data):
    tasks=schedule(data)
    path=ROOT/'cap'
    records=gen.check_stage(path,settings(data),tasks.keys())
    for key,row in records.items():
        d=path/'all'/key
        raw=pair.read(d/'answer.json')
        validate(raw,tasks[key])
        require((d/'typed.json').exists()==(row['status']=='typed') and
                (raw['finish']=='length')==(row['status']=='limit') and
                raw['tokens']==row['tokens'],'Invalid archived answer')
    return records


def run(width):
    ROOT.mkdir(exist_ok=True,parents=True)
    open_run(ROOT)
    data=pair.public()
    tasks=schedule(data)
    # Deterministic interleaving across suites, independent of all candidate outcomes.
    order=sorted(tasks,key=base.digest)
    print(len(order),'previously clipped, unresolved readings across',len(data),'tasks')
    with ExitStack() as stack:
        pool=Fleet(stack,width)
        def job(k):
            return process(ROOT/'cap',k,data[k[2:-2]],tasks[k],pool.ask)
        execute(ROOT/'cap',lambda:settings(data),order,job,pool.workers)
    load(data)


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument('--width',type=int,default=16)
    run(parser.parse_args().width)
