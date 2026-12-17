"""Build checked 16k obligations, then decompose clocked tasks still missing a state spec."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import tempfile
import upgrade_specs as u
from upgrade_specs import ROOT, OLD, pair, require, base, signature, fingerprint
import select_spec
import split_state as split

FILES=['upgrade_specs.py','upgrade_obligations.py','split_state.py','select_spec.py',
       'select_import.py','examples_state.py','examples_bank.py','proof_kernel.py',
       'tri_inputs.py','dual_checks.py','proof_pilot.py','select_base.py']


def settings(stage):
    previous={'long':'cap','split':'long','decomp':'split'}[stage]
    return dict(stage=stage,scripts=base.versions(FILES),
                parent=pair.sha(ROOT/previous/'sealed.json'),limits=list(split.LIMITS),
                seed=split.SEED,checkpoint=list(u.INK))


def new_value(records,arm,key,i):
    name=f'{arm}/{key}/{i}'
    if records.get(name,{}).get('status')=='typed':
        return pair.read(ROOT/'cap/all'/name/'typed.json')['spec']


def prepare(dest,key,item,records,earlier):
    dest.mkdir(parents=True,exist_ok=True)
    visible=earlier['B'][key]
    state=earlier['C'][key]
    out=dict(visible=None, readings=[],kind='reuse',new_state=False)
    values={}
    for i,label in enumerate('AB'):
        add=new_value(records,'B',key,i)
        if add:
            values[label]=add
        elif label in visible['readings']:
            values[label]=(OLD/'B/specs/all'/key/(label+'.lean')).read_text()
    # Keep all already corroborated readings and public laws. A new single
    # reading can measure coverage but cannot authorize a change.
    spec=None
    if visible['kind'] in ('unresolved','single') and len(values)>len(visible['readings']):
        if len(values)==1:
            spec=next(iter(values.values()))
            out['visible']='single'
        else:
            proof=select_spec.certify(signature(item),*values.values())
            if proof:
                u.check.put(dest/'Agreement.lean',proof)
                spec=next(iter(values.values()))
                out['visible']='agreement'
            else:
                out['conflict']=True
        if spec:
            u.check.put(dest/'Spec.lean',spec)
            out['visible_sha']=pair.sha(dest/'Spec.lean')
    fresh={i:m for i in range(2) if (m:=new_value(records,'C',key,i))}
    if fresh:
        out.update(kind='extended',new_state=True)
        for i in range(2):
            model=fresh.get(i)
            if model is None and i in state.get('readings',[]):
                model=pair.read(OLD/'C/specs/all'/key/f'state{i}.json')
            if model is not None:
                pair.seal(dest/f'state{i}.json',model)
                out['readings'].append(i)
    return dict(out,files=fingerprint(dest))


def load(stage,keys):
    return u.gen.check_stage(ROOT/stage,settings(stage),set(keys))


def long_stage(data):
    cap=u.load(data)
    old={a:u.fixed.spec_records(a,data) for a in 'BC'}
    return u.execute(ROOT/'long',lambda:settings('long'),list(data),
                lambda k:prepare(ROOT/'long/all'/k,k,data[k],cap,old),20)


def outstanding(data,extended):
    old=u.fixed.spec_records('C',data)
    return [k for k,item in data.items() if signature(item).clock and
            not (old[k].get('readings') or extended[k]['readings'])]


def split_jobs(keys):
    return sorted([f'{k}/{i}' for k in keys for i in (0,1)],key=base.digest)


def split_one(folder,job,data,ask):
    k,index=job.rsplit('/',1)
    i=int(index)
    folder.mkdir(parents=True,exist_ok=True)
    item=data[k]
    status=split._reading(folder,item,signature(item),i,ask)
    pair.seal(folder/f'status{i}.json',status)
    return dict(status,files=fingerprint(folder))


def run_split(data,width):
    long=load('long',data)
    keys=outstanding(data,long)
    jobs=split_jobs(keys)
    print(len(keys),'clocked tasks without any state specification,',len(jobs),'readings')
    with ExitStack() as stack:
        api=u.Fleet(stack,width)
        def one(job):
            return split_one(ROOT/'split/all'/job,job,data,api.ask)
        u.execute(ROOT/'split',lambda:settings('split'),jobs,one,api.workers)


def collect(dest,k,jobs):
    readings=[]
    for i in (0,1):
        key=k+'/'+str(i)
        if jobs.get(key,{}).get('reason')=='typed':
            dest.mkdir(parents=True,exist_ok=True)
            pair.seal(dest/f'state{i}.json',pair.read(ROOT/'split/all'/key/f'state{i}.json'))
            readings.append(i)
    return dict(kind='extended' if readings else 'reuse',visible=None,
                readings=readings,new_state=bool(readings),files=fingerprint(dest))


def decomp_stage(data):
    jobs=load('split',split_jobs(outstanding(data,load('long',data))))
    return u.execute(ROOT/'decomp',lambda:settings('decomp'),list(data),
               lambda k:collect(ROOT/'decomp/all'/k,k,jobs),16)


def replay(data):
    from concurrent.futures import ThreadPoolExecutor
    clipped=u.load(data)
    tasks=u.schedule(data)
    extended=load('long',data)
    old={a:u.fixed.spec_records(a,data) for a in 'BC'}
    jobs=load('split',split_jobs(outstanding(data,extended)))
    complete=load('decomp',data)
    def replay_one(work,stage,job,fn,row):
        def ask(path,prompt,seed,limit):
            response=pair.read(ROOT/stage/'all'/job/path.name)
            pair.seal(path,response)
            return u.validate(response,u.payload('I',prompt,seed,limit))
        require(fn(work,ask)==row,'Nonreproducible reading '+job)
    def audit(k):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for i in (0,1):
                for a in 'BC':
                    j=f'{a}/{k}/{i}'
                    if j in tasks:
                        replay_one(root/'cap','cap',j,
                            lambda w,f:u.process(w,j,data[k],tasks[j],f),clipped[j])
                job=k+'/'+str(i)
                if job in jobs:
                    replay_one(root/'split'/str(i),'split',job,
                        lambda w,f:split_one(w,job,data,f),jobs[job])
            require(prepare(root/'long',k,data[k],clipped,old)==extended[k],'Changed 16k spec')
            require(collect(root/'steps',k,jobs)==complete[k],'Changed multipart spec')
    with ThreadPoolExecutor(18) as workers:
        list(workers.map(audit,data))
    print('Rechecked all stored requests, parsing and specifications for',len(data),'tasks')


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument('stage',choices=('long','split','decomp','replay'))
    parser.add_argument('--width',type=int,default=16)
    args=parser.parse_args()
    data=pair.public()
    if args.stage=='long':
        long_stage(data)
    elif args.stage=='split':
        run_split(data,args.width)
    elif args.stage=='decomp':
        decomp_stage(data)
    else:
        replay(data)
