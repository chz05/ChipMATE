"""Screen all original V+P choices using frozen evidence. No Python vote or grade filter."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import tempfile

import cegis_readings as pilot
import upgrade_feedback as fb
import upgrade_policy as policy
from cegis_readings import PRIOR,OLD,pair,base,u,signature,require,split_state,spec_prompt,examples_bank

OUT=base.ROOT/'runs/cegis_all'
READINGS=OUT/'readings'
LIMIT=24576


def inventory(data):
    require(pair.sha(PRIOR/'frozen.json')==pilot.PARENT and
            pair.read(PRIOR/'frozen.json')['sources']==pilot.previous.sources(),'Evidence changed')
    _,stages=policy.load()
    ctrl=base.verify(data)
    earlier=pair.read(PRIOR/'repair/sealed.json')['tasks']
    extras=pair.read(PRIOR/'layout/sealed.json')['tasks']
    plan={}
    for k,item in data.items():
        pool,groups,states=stages(k)
        i=ctrl[k]['native']
        if i==states['import']['index']:
            # Reuse all checked witnesses, irrespective of who agreed with them.
            channels=[x['name'] for x in earlier[k]['issues'] if not x['diagnostic_only']]
        else:
            with tempfile.TemporaryDirectory() as td:
                fb.recover(Path(td),pool,groups)
            channels=[n for n,g in groups.items() if g['records'] and
                      g['records'][i]['status']=='counterexample' and
                      not g['records'][i].get('diagnostic_only')]
        channels.extend(z['channel'] for z in extras.values() if z['task']==k and
                        z['status']=='counterexample' and pool.codes[i]==pool.codes[z['index']])
        channels=sorted(set(channels))
        if not channels:
            continue
        # Prefer a reproducible reset-start trace over injecting visible state.
        seq=[a for a in ('D_state','C','split') if a in channels and fb.state_source(k,a)['reset']]
        channel=(seq or [a for a in policy.VISIBLE if a in channels] or channels)[0]
        plan[k]=dict(channel=channel,channels=channels)
    require(len(data)==297,'Incomplete screen')
    return plan,ctrl


def state_dir(k,a):
    return {'D_state':PRIOR/'long','C':OLD/'C/specs','split':PRIOR/'decomp'}[a]/'all'/k


def existing(k,a):
    if policy.sequence(a):
        available={int(p.stem[-1]):pair.read(p) for p in sorted(state_dir(k,a).glob('state[01].json'))}
        i=min(available)
        other=1-i
        if other not in available and a=='C':
            path=state_dir(k,'D_state')/f'state{other}.json'
            if path.exists():
                available[other]=pair.read(path)
        return list(available.values()),other
    spec=fb.routes.definition(k,a)
    old=(OLD/'B/specs/all'/k)
    info=pair.read(OLD/'B/specs/sealed.json')['tasks'][k]
    if a=='D':
        parent=pair.read(PRIOR/'cap/sealed.json')['tasks']
        value=fb.p.obligations.new_value(parent,'B',k,1)
        if not value and (old/'B.lean').exists():
            value=(old/'B.lean').read_text()
        if value:
            return [spec,value],0
    else:
        label=next((x for x in info['readings'] if x!=info.get('source')),None)
        if label:
            return [spec,(old/(label+'.lean')).read_text()],0
    return [spec],1


def prepare(folder,item,k,job,ask):
    folder.mkdir(parents=True,exist_ok=True)
    a=job['channel']
    variants,i=existing(k,a)
    sig=signature(item)
    reason='existing'
    def request(path,prompt,seed,_):
        if len(prompt.encode())>=8000:
            # Do not truncate the public requirement. The direct fallback has its own bound.
            return ''
        text=ask(path,prompt,seed,LIMIT)
        raw=pair.read(path)
        require(text==u.validate(raw,u.payload('I',prompt,seed,LIMIT)),'Request mismatch')
        return text if raw['finish']=='stop' else ''
    if len(variants)==1:
        seq=policy.sequence(a)
        alt=None
        if seq and a!='split':
            status=split_state._reading(folder,item,sig,i,request)
            if status['reason']=='typed':
                alt=pair.read(folder/f'state{i}.json')
                reason='split'
        if not alt:
            prompt=(u.state.prompt(item,sig,i) if seq else
                    examples_bank.augment(item,spec_prompt(item,sig))+
                    '\nRead the public requirements independently. Derive each output and check bit order.')
            path=folder/'blind.json'
            response=request(path,prompt,970+i if seq else 973,LIMIT)
            reason,alt=u.classify('C' if seq else 'B',item,response,pair.read(path)['finish'])
        if alt:
            variants.append(alt)
    pair.seal(folder/'specs.json',dict(variants=variants))
    return dict(channel=a,reason=reason,count=len(variants),files=u.fingerprint(folder))


def settings(data,plan):
    return dict(plan=plan,parent=pilot.PARENT,checkpoint=list(u.INK),limit=LIMIT,
                public=pair.config(data,False)['public_sha256'],
                scripts=base.versions(['cegis_all_specs.py','cegis_readings.py','examples_bank.py',
                                       'split_state.py','examples_state.py','upgrade_specs.py']))


def load(data,plan):
    return u.gen.check_stage(READINGS,settings(data,plan),plan.keys())


def run():
    READINGS.mkdir(parents=True,exist_ok=True)
    with (OUT/'lock').open('a') as lock, ExitStack() as stack:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        u.open_run(OUT)
        data=pair.public()
        plan,_=inventory(data)
        cfg=settings(data,plan)
        print('Screened',len(data),'targets',len(plan),flush=True)
        pair.seal(READINGS/'manifest.json',cfg)
        api=u.Fleet(stack,10)
        def one(k):
            r=prepare(READINGS/'all'/k,data[k],k,plan[k],api.ask)
            print(k,r['count'],r['reason'],flush=True)
            return r
        with ThreadPoolExecutor(22) as pool:
            tasks=dict(zip(plan,pool.map(one,plan),strict=True))
        require(settings(data,plan)==cfg,'Configuration drift')
        pair.seal(READINGS/'sealed.json',dict(manifest=pair.sha(READINGS/'manifest.json'),tasks=tasks))
        load(data,plan)


if __name__=='__main__':
    os.umask(0o077)
    run()
