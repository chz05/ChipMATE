"""Freeze one decision for each of the 297 tasks. The evaluator imports validated()."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import tempfile

import specfirst_specs as front
import specfirst_loop as loop
from specfirst_specs import OUT, pair, base, require, u, signature

FILES=front.FILES+loop.old.FILES+[
    'specfirst_run.py','specfirst_loop.py','guarded_loop.py','guarded_direct.py',
    'upgrade_layout.py','upgrade_machine.py','upgrade_routes.py','cegis_pair_all.py']


def settings():
    return dict(agreement=pair.sha(front.ROOT/'sealed.json'),
                control=pair.sha(base.CONTROL/'sealed.json'),scripts=base.versions(FILES),
                previous=front.previous.specs.PARENT_SHA, verify_against='A',
                request=u.payload('V','',1240,loop.MAX_TOKENS),extra_edits=loop.MAX_EDITS,
                verilog=list(pair.MODELS['V']),python=list(pair.MODELS['P']),lean=list(u.INK))


def agreement(key,item,record):
    if record['gate']!='proved':
        return None
    a,b=record['models']
    sig=signature(item)
    require(type(a) is type(b) and (isinstance(a,str) or
            a['reset'] and a['reset']==b['reset']), 'Different semantics')
    i,j=record['winner']
    path=front.ROOT/'items'/key/f'check_{i}_{j}'/'Agreement.lean'
    source=path.read_text()
    # The A vs B generator names the first function 'circuit'.
    left=loop.old.loop.definition(sig,a).replace('def spec ','def circuit ',1)
    right=loop.old.loop.definition(sig,b)
    require(source.startswith(loop.check.lean._PRE+left+right)
            and pair.sha(path)==record['files'][f'check_{i}_{j}/Agreement.lean'],
            'Certificate does not bind the accepted pair')
    return dict(spec=a,digest=front.digest(a),agreement=pair.sha(path))


def task(folder,k,item,ctrl,record,prior,ask):
    ok=agreement(k,item,record)
    result=loop.work(folder,k,item,ctrl,ok,prior,ask)
    calls={f'response{i}.json' for i in range(result['attempts'])}
    require({f for f in result['files'] if f.startswith('response')}==calls,'Untracked completion')
    require(all(len(e['statuses'])==1 for e in result['history'])
            and not any('/B/' in f for f in result['files']),'Unexpected second circuit proof')
    if not ok:
        require(not result['history'] and not calls and result['selected']==result['original'],
                'Invalid entry into RTL stage')
    return dict(result,initial=record['initial'],gate=record['gate'],spec_calls=record['spec_calls'],
                agreement=ok['agreement'] if ok else None)


def run(workers=12,replay=False):
    with (OUT/'run.lock').open('a') as lock, ExitStack() as stack:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        pair.space(OUT)
        data,readings,cfg=front.inputs()
        records=front.validate(data,readings,cfg)
        _,parent,_=front.previous.specs.source()
        ctrl=front.previous.validate_parent(data,parent)
        manifest=settings()
        dest=OUT/'repairs'
        if replay:
            require(pair.read(OUT/'manifest.json')==manifest,'Changed settings')
            root=Path(stack.enter_context(tempfile.TemporaryDirectory()))
            def ask(path,prompt,seed,cap):
                record=pair.read(dest/path.relative_to(root))
                text=u.validate(record,u.payload('V',prompt,seed,cap))
                pair.seal(path,record)
                return text
        else:
            u.open_run(OUT)
            root=dest
            pair.seal(OUT/'manifest.json',manifest)
            ask=u.Endpoint('V',stack).ask

        def one(k):
            cp=OUT/'checkpoints'/(k+'.json')
            if not replay and cp.exists():
                row=pair.read(cp)
                require(row['files']==base.fingerprint(dest/k),'Changed artifact '+k)
                return row
            row=task(root/k,k,data[k],ctrl[k],records[k],parent['tasks'].get(k),ask)
            if replay:
                require(pair.read(cp)==row and row['files']==base.fingerprint(dest/k),
                        'Replay changed '+k)
            else:
                cp.parent.mkdir(exist_ok=True,parents=True)
                pair.seal(cp,row)
            return row

        rows={}
        jobs=sorted(data,key=lambda k:(k not in parent['tasks'],k))
        with ThreadPoolExecutor(workers) as pool:
            futures={pool.submit(one,k):k for k in jobs}
            for f in as_completed(futures):
                k=futures[f]
                r=rows[k]=f.result()
                print(len(rows),len(data),k,r['gate'],r['reason'],r['attempts'],flush=True)
        require(settings()==manifest and ctrl==base.verify(data),'Frozen inputs changed')
        result=dict(manifest=manifest,tasks={k:rows[k] for k in sorted(rows)},
                    selected={k:rows[k]['selected'] for k in sorted(rows)})
        if replay:
            require(pair.read(OUT/'frozen.json')==result,'Changed selection')
            require(pair.read(front.ROOT/'audited.json')==
                    dict(sealed=manifest['agreement'],replayed=len(data)),'Spec audit missing')
            pair.seal(OUT/'audited.json',dict(frozen=pair.sha(OUT/'frozen.json'),
                      spec_audit=pair.sha(front.ROOT/'audited.json'),replayed=len(data)))
        else:
            u.open_run(OUT)
            pair.seal(OUT/'frozen.json',result)
        print('Replayed' if replay else 'Frozen',len(rows),'decisions')


def validated():
    """Recheck both links of the proof chain for every replacement, without any grades."""
    import cegis_score as primary
    digest,data,controls,selected,changes=primary.frozen(OUT)
    rec=pair.read(OUT/'frozen.json')
    require(settings()==rec['manifest'] and data.keys()==rec['tasks'].keys()
            and pair.read(OUT/'audited.json')==dict(frozen=digest,
                spec_audit=pair.sha(front.ROOT/'audited.json'),replayed=len(data))
            and pair.read(front.ROOT/'audited.json')==dict(sealed=settings()['agreement'],
                replayed=len(data)), 'Missing or stale replay')
    public,readings,cfg=front.inputs()
    require(public==data,'Changed inputs')
    records=front.validate(data,readings,cfg)
    native={k:c['pool'][c['native']] for k,c in controls.items()}
    for k,r in rec['tasks'].items():
        info=records[k]
        require(all(r[x]==info[x] for x in ('initial','gate','spec_calls'))
                and r['attempts']<=loop.MAX_EDITS,'Wrong decision metadata')
        approved=agreement(k,data[k],info)
        if not approved:
            require(r['reason']=='spec_gate' and not r['attempts'] and not r['history']
                    and selected[k]==native[k],'Unverified spec')
        if k not in changes:
            continue
        entry=r['history'][-1]
        require(approved and approved['agreement']==r['agreement'] and
                entry['rtl']==selected[k] and entry['statuses']==['proved'] and
                entry['methods'] in (['induction'],['direct']) and entry['allowed']
                and entry['replays'] and all(entry['replays']) and entry['probes']['regressions']==0,
                'Missing acceptance evidence')
        i,j=info['winner']
        agree=front.ROOT/'items'/k/f'check_{i}_{j}'/'Agreement.lean'
        branch=OUT/'repairs'/k/entry['name']
        name='Relation.lean' if entry['methods']==['induction'] else 'Proof.lean'
        theorem=branch/'A'/name
        a=loop.old.loop.definition(signature(data[k]),approved['spec'])
        require((branch/'Native.sv').read_bytes()==changes[k] and
                (branch/'A'/'Spec.lean').read_text()==a and a in theorem.read_text()
                and all(loop.check.check_lean(f.read_text())[0] for f in [agree,theorem]),
                'Proof chain failed '+k)
    return digest,data,controls,native,selected,changes


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument('--workers',type=int,default=12)
    parser.add_argument('--replay',action='store_true')
    run(**vars(parser.parse_args()))
