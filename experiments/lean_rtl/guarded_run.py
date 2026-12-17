"""Seal all 297 choices before either branch is scored. Replay requires no inference."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import re
import tempfile

import guarded_direct as direct
import guarded_specs as specs
import guarded_loop as loop
from guarded_specs import pair, base, u, require, SPECS, PARENT

OUT = base.ROOT/"runs/guarded_final"


def config(data, plan):
    return dict(control=pair.sha(base.CONTROL/'sealed.json'),inputs=specs.config(data,plan),
                streams=[pair.sha(x/'sealed.json') for x in [SPECS,direct.DIRECT]],
                scripts=base.versions(loop.old.FILES+['guarded_run.py','guarded_loop.py','guarded_direct.py',
                         'guarded_specs.py','cegis_relation.py','cegis_diagnose.py']),
                request=u.payload('V','',1240,8192),extra_edits=loop.EXTRA_EDITS,
                methods=list(loop.POLICIES))


def validate_parent(data,parent):
    controls=base.verify(data)
    require(parent['manifest']==loop.old.config(), 'Parent manifest changed')
    for k,r in parent['tasks'].items():
        folder=PARENT/'repairs'/k
        require(r['files']==base.fingerprint(folder),'Parent repair changed')
    return controls


def format_state(sig, text):
    """Restore missing fences and a unique reset name. Never infer a polarity or equation."""
    match = re.fullmatch(r'STATE_BITS[ \t]+(\d{1,4})\s+RESET[ \t]+(?:(\w+)[ \t]+)?([01])\s+(.+)',
                         text.strip(), re.S)
    if not match:
        return text
    bits, pin, level, body = match.groups()
    if not pin:
        names = [n for n,w in sig.inputs[:-1] if w==1 and re.search('rst|reset|clr|clear|scrub',n,re.I)]
        if len(names)!=1 or not re.search(r'\bp_'+re.escape(names[0])+r'\b',body):
            return text
        pin = names[0]
    fence = chr(96)*3
    if fence not in body:
        body=fence+'lean\n'+body+'\n'+fence
    return f'STATE_BITS {bits}\nRESET {pin} {level}\n'+body


def inputs(data,plan):
    chat=specs.prepare(replay=True)['tasks']
    text=direct.run(replay=True)['tasks']
    jobs={}
    sources={}
    for k,existing in plan.items():
        models=list(existing)
        flags=['existing']*len(models)
        sig=specs.signature(data[k])
        state=isinstance(existing[0],dict) if existing else bool(sig.clock)
        for i in range(len(existing),2):
            for name,folder,records in [('chat',SPECS,chat),('direct',direct.DIRECT,text)]:
                rec=records[k][str(i)]
                model=rec.get('spec')
                if state and rec['status']=='invalid':
                    response=pair.read(folder/k/f'{i}.json')
                    fixed=format_state(sig,response['content'])
                    if fixed!=response['content']:
                        _,model=u.classify('C',data[k],fixed,response['finish'])
                        name+='_formatted'
                if model:
                    models.append(model)
                    flags.append(name)
                    break
        jobs[k],sources[k]=models,flags
    return jobs,sources


def collect(data,parent,plan,controls,cfg,replay,stack):
    jobs,sources=inputs(data,plan)
    dest=OUT/'repairs'
    if replay:
        root=Path(stack.enter_context(tempfile.TemporaryDirectory()))
        def ask(path,prompt,seed,cap):
            record=pair.read(dest/path.relative_to(root))
            text=u.validate(record,u.payload('V',prompt,seed,cap))
            pair.seal(path,record)
            return text
    else:
        root=dest
        ask=u.Endpoint('V',stack).ask
    def one(k):
        checkpoint=OUT/'checkpoints'/(k+'.json')
        if not replay and checkpoint.exists():
            rec=pair.read(checkpoint)
            require(rec['manifest']==pair.sha(OUT/'manifest.json') and
                    rec['readings']==base.digest(repr(jobs[k])) and
                    rec['row']['files']==base.fingerprint(dest/k), 'Stale checkpoint')
            return rec['row']
        row=loop.work(root/k,k,data[k],controls[k],jobs[k],parent['tasks'].get(k),ask)
        replies = {name for name in row['files'] if name.startswith('response')}
        require(replies == {f'response{i}.json' for i in range(row['attempts'])},
                'Orphan or missing completion '+k)
        if replay:
            require(row['files']==base.fingerprint(dest/k),'Changed proof or repair '+k)
        else:
            checkpoint.parent.mkdir(exist_ok=True,parents=True)
            pair.seal(checkpoint,dict(manifest=pair.sha(OUT/'manifest.json'),
                                      readings=base.digest(repr(jobs[k])),row=row))
        return row
    records={}
    with ThreadPoolExecutor(16) as pool:
        fs={pool.submit(one,k):k for k in jobs}
        for f in as_completed(fs):
            k=fs[f]
            row=records[k]=f.result()
            print(len(records),len(fs),k,row['reason'],row['attempts'],
                  row['witness']!=row['original'],flush=True)
    require(config(data,plan)==cfg,'Code changed during generation')
    return {k:records[k] for k in sorted(records)}, sources


def run(replay=False):
    OUT.mkdir(exist_ok=True,parents=True)
    with (OUT/'run.lock').open('a') as lock,ExitStack() as stack:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        pair.space(OUT)
        data,parent,plan=specs.source()
        controls=validate_parent(data,parent)
        cfg=config(data,plan)
        if not replay:
            u.open_run(OUT)
            pair.seal(OUT/'manifest.json',cfg)
        else:
            require(pair.read(OUT/'manifest.json')==cfg,'Wrong replay config')
        rows,sources=collect(data,parent,plan,controls,cfg,replay,stack)
        original={k:v['pool'][v['native']] for k,v in controls.items()}
        def choices(field):
            return original | {k:v[field] for k,v in rows.items()}
        result=dict(manifest=cfg,tasks=rows,selected=choices('selected'),witness=choices('witness'),
                    sources=sources)
        require(specs.source()==(data,parent,plan) and controls==validate_parent(data,parent),
                'Changed historical evidence')
        if replay:
            require(pair.read(OUT/'frozen.json')==result,'Changed trajectory')
            pair.seal(OUT/'audited.json',dict(frozen=pair.sha(OUT/'frozen.json'),
                                               replayed=len(rows)))
        else:
            u.open_run(OUT)
            pair.seal(OUT/'frozen.json',result)
        print('Replayed' if replay else 'Frozen',len(original),'decisions')


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument('--replay',action='store_true')
    run(**vars(parser.parse_args()))
