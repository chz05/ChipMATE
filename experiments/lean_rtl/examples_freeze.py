"""Reconstruct selections before attaching ANY evaluator verdicts."""
import fcntl
from itertools import product
import os
import tempfile
from pathlib import Path

import examples_bank as bank
import examples_fixed as fixed
import examples_state as state
import examples_temporal as temporal
import select_base as base
import select_verify as verify
import select_import
import tri_vp
from examples_run import OUT,pair,require,open_run,validate,payload

PREVIOUS='b0d171ed9f4e5cb1156acbaea2c7ff827878b2342fe622a175fe23e94572c36c'
PAIRS=[('native','native_lean',''),('vp','lean','_first')]


def audit_prompts(arm,key,item,record):
    root=OUT/arm/'specs'/'all'/key
    sig=select_import.signature(item)
    if arm=='C':
        if record['kind'] in ('reuse_B','reserved'):
            require(not record['files'],'Unexpected extra prompt')
            return
        expected=[l.label for l in state.chosen(item)]
    else:
        expected=bank.names(item) if arm=='B' else []
    require(record.get('examples',[])==expected,'Unexpected lesson selection')
    for i in range(2):
        for attempt in range(2):
            path=root/f'reading{i}_{attempt}.json'
            if attempt and not path.exists():
                continue
            raw=pair.read(path)
            prompt=raw['payload']['messages'][0]['content']
            validate(raw,payload('I',prompt,830+3*i+attempt,3072))
            require('p_quiet_n' not in prompt and
                    ('Example for two outputs high' in prompt)==(arm=='A'),'Wrong lesson guide')
            if arm=='C':
                require(all(l.text in prompt for l in state.chosen(item)),'State lesson missing')
                if attempt==0:
                    require(prompt==state.prompt(item,sig,i),'Edited state prompt')
            elif arm=='B':
                require(bank.lessons(item) in prompt,'Example missing')
                if attempt==0:
                    a=OUT/'A'/'specs'/'all'/key/path.name
                    before=pair.read(a)['payload']['messages'][0]['content']
                    require(prompt==bank.augment(item,before),'Other changes in initial prompts')


def temporal_pick(old,limit,b,c,rank):
    """An inconclusive proof or a sampled match cannot promote a replacement."""
    ts=c['records']
    rs=b['records']
    if (not c['agreement'] or not ts or ts[old]['status']!='counterexample'
            or ts[old].get('votes',[]).count('spec')<2 or rs[old]['startup']
            or rs[old]['status']=='proved'):
        return old
    choices=[]
    for i in range(limit):
        v=rs[i]
        if (ts[i]['status']!='proved' or v['abi']!='proved' or v['startup']
                or v['reset']=='refuted' or v['status']=='counterexample'):
            continue
        score=rank(i)
        if score>=0:
            choices.append((score,-i))
    return -max(choices)[1] if choices else old


def verify_switch(key,item,old,new,codes,control):
    """Recreate a changed temporal decision including both native and mathematical checks."""
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        sig=select_import.signature(item)
        model=pair.read(OUT/'C'/'specs'/'all'/key/'state0.json')
        require(model['reset'] is not None,'Missing reset for a Python witness')
        for i,status in ((old,'counterexample'),(new,'proved')):
            rec=temporal.check_candidate(root/str(i),key,item,codes[i],sig,model,True,True)
            require(rec['status']==status and control['pool'][i]==base.digest(codes[i]),
                    'State verification changed')
            if i==old:
                require(rec['votes'].count('spec')>=2,'Lost Python support')


def selections(key,item,control,prior,arms):
    pool=control['pool']
    require(all(control[k]==prior[k] for k in ('pool','native','vp')),'Pool or baseline drift')
    codes=base.pool_codes(key,item,control['turns'])
    require([base.digest(c) for c in codes]==pool,'Candidate changed')
    a,b,c=arms
    require(not c['records'] or len(c['records'])==len(pool),'Missing candidate')
    ranks={}
    def rank(i):
        if not ranks:
            signal=pair.sim.stimuli(item['header'],pair.SEED)
            p=base.cross(signal,codes[:3],[pair.sim.verilog(v,signal) for v in codes[:3]],
                         base.responses(base.CONTROL/'python'/key,item))
            require(p.record()==control['first'],'Python replay diverged')
            ranks.update({j:p.evaluate(v)[0] for j,v in enumerate(codes)})
        return ranks[i]
    result={}
    for before,after,suffix in PAIRS:
        limit=3 if suffix else len(pool)
        old=control[before]
        result['baseline'+suffix]=old
        result['original'+suffix]=prior[after]
        for name,arm in [('A',a),('B',b)]:
            recs=arm['records']
            require(arm['picks']['pool']==pool and arm['picks'][before]==old and
                    len(recs)==len(pool),'Source pool mismatch')
            index,why=verify.choose(old,limit,recs,arm['kind'],rank)
            require(index==arm['picks'][after] and why==arm['reasons'][after],
                    'Unjustified change')
            result[name+suffix]=index
        old=result['B'+suffix]
        index=temporal_pick(old,limit,b,c,rank)
        if index!=old:
            verify_switch(key,item,old,index,codes,control)
        result['C'+suffix]=index
    return result


def audit_bank(data):
    bank.preflight(data)
    lesson=state.PRISM
    require(not any(bank.shingles(lesson.text)&bank.shingles(v['question']) for v in data.values()),
            'Additional state example overlaps a question')
    ports=list(lesson.ports)
    xs=list(product(*(range(1<<w) for _,w in ports)))
    rows=[dict(zip((n for n,_ in ports),x,strict=True)) for x in xs]
    out,err=bank.kernel.evaluate(ports,[('packed',lesson.size)],lesson.lean,rows)
    require(not err and [v['packed'] for v in out]==[lesson.expected(*x) for x in xs],
            'Incorrect state example')


def snapshot():
    data=pair.public()
    audit_bank(data)
    baseline=base.verify(data)
    previous_file=base.OUT/'frozen.json'
    require(pair.sha(previous_file)==PREVIOUS,'Original freeze changed')
    previous=pair.read(previous_file)['tasks']
    specs={a:fixed.spec_records(a,data) for a in 'ABC'}
    checks={a:fixed.verify_records(a,data) for a in 'AB'}
    checks['C']=temporal.load(data)
    tasks={}
    for k,item in sorted(data.items()):
        for a in 'ABC':
            audit_prompts(a,k,item,specs[a][k])
        tasks[k]=selections(k,item,baseline[k],previous[k],[checks[a][k] for a in 'ABC'])
    cfg=dict(previous=PREVIOUS,script=pair.sha(Path(__file__)),baseline=pair.sha(base.CONTROL/'sealed.json'),
             stages={a:{s:pair.sha(OUT/a/s/'sealed.json') for s in ('specs','checks')} for a in 'ABC'})
    return dict(manifest=cfg,tasks=tasks),specs,checks


def freeze():
    with (OUT/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        open_run(OUT)
        record,_,_=snapshot()
        open_run(OUT)
        pair.seal(OUT/'frozen.json',record)
        print('Frozen',len(record['tasks']),'paired decisions')


if __name__=='__main__':
    os.umask(0o077)
    freeze()
