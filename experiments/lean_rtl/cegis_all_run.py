"""Full four-suite counterexample loop. Generation and replay never read scores."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import subprocess
import tempfile
import time

import cegis_loop as loop
import cegis_pair_all as partners
import cegis_run as pilot
from cegis_all_specs import (settings,u, OUT, READINGS, pair, base, require, inventory, load, signature)
from upgrade_specs import check
from upgrade_prove import verify

V_LIMIT=8192
BUDGET=10
FILES=pilot.SCRIPTS+['cegis_all_specs.py','cegis_all_run.py','cegis_pair_all.py',
       'examples_import.py','examples_temporal.py','upgrade_routes.py','enhanced_import.py',
       'chipmate_v_compat.py']


def config():
    return dict(readings_manifest=pair.sha(READINGS/'manifest.json'),scripts=base.versions(FILES),
                control=pair.sha(base.CONTROL/'sealed.json'),v=list(pair.MODELS['V']),
                p=list(pair.MODELS['P']),lean=list(u.INK),max_edits=BUDGET,
                request=u.payload('V','',980,V_LIMIT))


def stage(folder,k,item,code,specs):
    sig=signature(item)
    if isinstance(specs[0],dict):
        return loop.stage(folder,k,item,code,specs)
    # Also cover visible-register steps from a specified previous output. The
    # paired Python model has no state injection API and must abstain there.
    folder.mkdir(parents=True,exist_ok=True)
    check.put(folder/'Native.sv',code)
    if not code or verify.startup(code) or verify.interface(
            folder,verify.declaration(item['header']),code,{})!='proved':
        return [dict(status='invalid')]
    results=[]
    for label,spec in zip('AB',specs):
        dest=folder/label
        dest.mkdir(exist_ok=True)
        row=loop.visible(dest,item,code,sig,spec)
        if row['status']=='unsupported' and not sig.clock:
            # Native disagreement can refute an unimportable design, never prove one.
            try:
                copy=loop.upgrade_routes.top(item,code)
                w=verify.diagnostic_witness(sig,copy,spec)
                src=verify.confirmed(sig,copy,spec,w) if w else None
                if src:
                    check.put(dest/'Refutation.lean',src)
                    check.put(dest/'Spec.lean',spec)
                    row=dict(status='counterexample',witness=w,route='native_only')
            except (check.Invalid,subprocess.TimeoutExpired):
                pass
        if row['status'] in ('proved','counterexample'):
            require((dest/'Spec.lean').read_text()==spec,'Specification drift')
        results.append(row)
    return results


def action(statuses,turn,models,previous,rate,history_ok):
    decision=loop.decide(statuses)
    if decision!='review':
        return 'budget' if decision=='repair' and turn>=BUDGET else decision
    if not turn:
        return 'already_proved'
    if isinstance(models[0],dict) and models[0]['reset']!=models[1]['reset']:
        return 'reset_conflict'
    if not history_ok:
        return 'regression'
    if rate is None or previous is None or rate<previous:
        return 'python_regression'
    return 'accepted'


def reproduce(item,code,w,spec):
    try:
        return loop.holds(item,code,w,spec)
    except (check.Invalid,subprocess.TimeoutExpired):
        return False


def work(root,k,item,ctrl,ask):
    models=pair.read(READINGS/'all'/k/'specs.json')['variants']
    require(1<=len(models)<=2,'Wrong readings')
    sig=signature(item)
    partner=partners.partner(k,item,ctrl)
    current=initial=base.pool_codes(k,item,ctrl['turns'])[ctrl['native']]
    dest=root/k
    dest.mkdir(parents=True,exist_ok=True)
    for n,m in zip('AB',models):
        check.put(dest/f'Spec{n}.lean',loop.definition(sig,m))
    history,events,tests=[],[],[]
    for t in range(BUDGET+1):
        folder=dest/f'rtl_{t}'
        results=stage(folder,k,item,current,models)
        statuses=[r['status'] for r in results]
        rate=partner.original if t==0 else (partner.agreement(current) if current else None)
        replay=[reproduce(item,current,w,models[i]) if current and statuses!=['invalid'] else False
                for i,w in tests]
        entry=dict(turn=t,rtl=base.digest(current),statuses=statuses,agreement=rate,issues=[],
                   prior_replays=replay,details=[r.get('reason',r.get('route')) for r in results])
        history.append(entry)
        reason=action(statuses,t,models,partner.original,rate,all(replay))
        if reason not in ('repair','budget'):
            break
        for i,r in enumerate(results):
            if r['status']!='counterexample':
                continue
            w=r['witness']
            field='rows' if 'rows' in w else 'inputs'
            require(w['spec']!=w['rtl'],'Invalid discrepancy')
            if any(e.get(field)==w[field] and e['expected']==w['spec'] for e in entry['issues']):
                continue
            other=loop.expected_at(sig,models[1-i],w) if len(models)>1 else None
            evt=dict(revision=t,reading='AB'[i],actual=w['rtl'],expected=w['spec'],
                     other_reading=other,paired_python=partner.observe(w))
            evt[field]=w[field]
            events.append(evt)
            tests.append((i,w))
            entry['issues'].append(evt)
        require(entry['issues'],'Missing counterexample')
        if reason=='budget':
            break
        prompt=loop.prompt(item,current,events)
        if sig.clock and isinstance(models[0],str):
            prompt+='\nThe previous field is the packed visible output before the rising edge, MSB first.'
        if len(prompt.encode())>24000:
            reason='context'
            break
        text=ask(folder/'response.json',prompt,980+t,V_LIMIT)
        current=loop.compat.normalize(pair.prompts.extract_verilog(text),
                                      pair.sim.rtlflow.interface(item['header'])['top'])
    selected=current if reason=='accepted' else initial
    check.put(dest/'Selected.sv',selected)
    require(base.digest(initial)==ctrl['pool'][ctrl['native']],'Wrong incumbent')
    return dict(reason=reason,original=base.digest(initial),selected=base.digest(selected),
                attempts=len(history)-1,history=history,files=u.fingerprint(dest),
                specs=[pair.sha(dest/f'Spec{n}.lean') for n in 'AB'[:len(models)]])


def run(replay=False):
    with (OUT/'repair.lock').open('a') as lock,ExitStack() as stack:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        data=pair.public()
        jobs,controls=inventory(data)
        # Each immutable specs.json is finalized before that task's first repair.
        # Overlap independent tasks only. Never start a new reading from a repair.
        require(pair.read(READINGS/'manifest.json')==settings(data,jobs),'Reading plan changed')
        if replay:
            load(data,jobs)
        cfg=config()
        root=OUT/'repairs'
        if replay:
            original=pair.read(OUT/'frozen.json')
            require(original['manifest']==cfg,'Changed configuration')
            root=Path(stack.enter_context(tempfile.TemporaryDirectory()))
            def ask(path,prompt,seed,limit):
                rec=pair.read(OUT/'repairs'/path.relative_to(root))
                pair.seal(path,rec)
                return u.validate(rec,u.payload('V',prompt,seed,limit))
        else:
            u.open_run(OUT)
            pair.seal(OUT/'manifest.json',cfg)
            ask=u.Endpoint('V',stack).ask

        def one(k):
            path=READINGS/'all'/k/'specs.json'
            deadline=time.monotonic()+900
            while not path.exists():
                require(not replay and time.monotonic()<deadline,'Missing reading '+k)
                time.sleep(1)
            sha=pair.sha(path)
            r=work(root,k,data[k],controls[k],ask)
            r['readings_sha256']=sha
            print(k,r['reason'],r['attempts'],[e['statuses'] for e in r['history']],flush=True)
            if replay:
                require(r==original['tasks'][k] and r['files']==u.fingerprint(OUT/'repairs'/k),
                        'Non-reproducible trajectory '+k)
            return r

        with ThreadPoolExecutor(22) as pool:
            tasks=dict(zip(jobs,pool.map(one,jobs),strict=True))
        manifest=load(data,jobs)
        require(all(v['readings_sha256']==manifest[k]['files']['specs.json'] for k,v in tasks.items()),
                'A reading changed after a repair started')
        require(config()==cfg and controls==base.verify(data),
                'Changed evidence')
        selected={k:v['pool'][v['native']] for k,v in controls.items()}
        selected.update({k:v['selected'] for k,v in tasks.items()})
        result=dict(manifest=cfg,tasks=tasks,selected=selected,readings=pair.sha(READINGS/'sealed.json'))
        if replay:
            require(result==original,'Different choices')
            print('Replayed',len(tasks),'trajectories')
        else:
            u.open_run(OUT)
            pair.seal(OUT/'frozen.json',result)
            print('Frozen',len(selected),'choices including',len(tasks),'rechecks')


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument('--replay',action='store_true')
    run(parser.parse_args().replay)
