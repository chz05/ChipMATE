"""Prepare a second independent reading for the RTL-repair pilot. No RTL in any prompt."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path

import examples_bank
import split_state
import upgrade_specs as u
import upgrade_freeze as previous
from tri_inputs import spec_prompt
from upgrade_specs import ROOT as PRIOR, OLD, pair, base, signature, require, fingerprint

OUT=base.ROOT/'runs'/'cegis'
READINGS=OUT/'readings'
PARENT='dc06384fbe4c7284783e46ee24d46cae9a15e613e23c73bf341184736e510a3f'


def inventory(data):
    require(pair.sha(PRIOR/'frozen.json')==PARENT and
            pair.read(PRIOR/'frozen.json')['sources']==previous.sources(),'Changed pilot parent')
    controls=base.verify(data)
    tasks=pair.read(PRIOR/'repair/sealed.json')['tasks']
    long=u.gen.check_stage(PRIOR/'long',previous.fb.p.obligations.settings('long'),data.keys())
    visible=u.fixed.spec_records('B',data)
    eligible={}
    for k,r in tasks.items():
        if r['attribution']!='suspect_rtl':
            continue
        require(len(r['issues'])==1 and not r['issues'][0]['diagnostic_only'] and
                controls[k]['native']==r['states']['witness']['index'] and
                not r['states']['witness']['proved'],'Inconsistent pilot inputs')
        channel=r['issues'][0]['name']
        if channel=='D_state':
            indices=long[k]['readings']
            require(indices in ([0],[1],[0,1]),'Missing state interpretation')
        else:
            require(channel=='B' and visible[k]['kind'] not in ('single','agreement')
                    and visible[k]['source']=='revision','Expected a public-rule reading')
            # The earlier law-guided revision cannot double as an independent reading.
            indices=[]
        eligible[k]=dict(channel=channel,indices=indices)
    return eligible,controls


def config(data,eligible):
    return dict(parent=PARENT,eligible=eligible,checkpoint=list(u.INK),limit=u.LIMIT,
                scripts=base.versions(['cegis_readings.py','examples_bank.py','split_state.py',
                                       'examples_state.py','tri_inputs.py','upgrade_specs.py']),
                public=pair.config(data,False)['public_sha256'])


def prepare(folder,item,job,ask):
    folder.mkdir(exist_ok=True,parents=True)
    sig=signature(item)
    def request(path,prompt,seed,limit):
        answer=ask(path,prompt,seed,limit)
        require(answer==u.validate(pair.read(path),u.payload('I',prompt,seed,limit)),
                'Changed reading request')
        return answer if pair.read(path)['finish']=='stop' else ''
    if job['channel']=='B':
        # The first definition is already separately checked against the public transition law.
        prompt=examples_bank.augment(item,spec_prompt(item,sig))
        prompt+='\nRead the public requirements independently. Derive each output and check bit order.'
        text=request(folder/'second.json',prompt,973,u.LIMIT)
        why,value=u.classify('B',item,text,pair.read(folder/'second.json')['finish'])
        if value:
            pair.seal(folder/'second_typed.json',dict(value=value))
    elif len(job['indices'])==2:
        why='reused'
    else:
        i=1-job['indices'][0]
        info=split_state._reading(folder,item,sig,i,request)
        why=info['reason']
        if why!='typed':
            # One direct retry of the missing reading, still blind to all other artifacts.
            prompt=u.state.prompt(item,sig,i)
            text=request(folder/'direct.json',prompt,970+i,u.LIMIT)
            why,value=u.classify('C',item,text,pair.read(folder/'direct.json')['finish'])
            if value:
                pair.seal(folder/f'state{i}.json',value)
    return dict(status=why,files=fingerprint(folder))


def load(data,eligible):
    return u.gen.check_stage(READINGS,config(data,eligible),eligible.keys())


def definitions(k,job,result):
    second=result['status'] in ('typed','reused')
    folder=READINGS/'all'/k
    if job['channel']=='B':
        first=(OLD/'B/specs/all'/k/'Spec.lean').read_text()
        return [first]+([pair.read(folder/'second_typed.json')['value']] if second else [])
    earlier=PRIOR/'long/all'/k
    values=[pair.read(earlier/f'state{i}.json') for i in job['indices']]
    if len(values)==1 and second:
        values.append(pair.read(folder/f"state{1-job['indices'][0]}.json"))
    return values


def run():
    READINGS.mkdir(parents=True,exist_ok=True)
    with (OUT/'lock').open('a') as lock,ExitStack() as stack:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        u.open_run(OUT)
        data=pair.public()
        eligible,_=inventory(data)
        cfg=config(data,eligible)
        pair.seal(READINGS/'manifest.json',cfg)
        service=u.Endpoint('I',stack)
        def work(k):
            record=prepare(READINGS/'all'/k,data[k],eligible[k],service.ask)
            print(k,record['status'],flush=True)
            return record
        with ThreadPoolExecutor(8) as pool:
            tasks=dict(zip(eligible,pool.map(work,eligible),strict=True))
        require(cfg==config(data,eligible),'Reading configuration changed')
        pair.seal(READINGS/'sealed.json',dict(manifest=pair.sha(READINGS/'manifest.json'),tasks=tasks))
        load(data,eligible)


if __name__=='__main__':
    os.umask(0o077)
    run()
