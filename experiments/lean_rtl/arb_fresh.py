"""Two isolated extensions of guarded arbitration. Never read evaluator files or grades."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import os
from pathlib import Path
import tempfile

import arb_decide as guard
import arb_policy as policy
import arb_replay as archive
from arb_replay import base, pair, parent, prior, require, select
from arb_stress import two_blocks

OUT = base.ROOT/'runs/arb_fresh'
PUBLIC = base.ROOT/'results/arb_fresh'
CONTROL = '02deae6892ec76faa7c5248169e274b805654648d54b8297f5bce0023da25fd3'
N = 5
LIMIT = 8192
SEED = 2450
u = parent.previous.u


def route(status, gate, law, retained):
    if not retained or gate!='proved' or law=='conflict':
        return 'keep'
    if status=='counterexample':
        return 'generate'
    if status in ('unsupported','invalid','unknown','bounded','unreplayed'):
        return 'promote'
    return 'keep'


def snapshot():
    return dict(control=CONTROL, parent=prior.pinned(), history=archive.SOURCES,
                scripts=base.versions(['arb_fresh.py','arb_decide.py','arb_policy.py','arb_replay.py',
                                       'arb_stress.py','proof_priority.py','specfirst_equiv.py']),
                model=list(pair.MODELS['V']), attempts=N, params=u.payload('V','',SEED,LIMIT))


def inputs():
    require(pair.sha(archive.PUBLIC/'exploratory.json')==CONTROL,'Wrong parent')
    decisions = guard.build()
    require(decisions==pair.read(archive.PUBLIC/'exploratory.json'),'Corrupt parent')
    digest,data,ctrl,rows = parent.validated()
    require(digest==prior.FROZEN and len(rows)==297 and rows.keys()==decisions['selections'].keys(),
            'Parent inputs changed')
    return data,ctrl,rows,decisions['selections'],archive.sources()


def message(item, code, events, n, reason, spec):
    sig = select.signature(item)
    text = select.loop.request(item,code,events,n%3,reason)
    if n:
        ports = ', '.join(f'{p}[{w}]' for p,w in sig.outputs)
        layout = f'Outputs from high to low (name[width]): {ports}.'
        if isinstance(spec,dict):
            layout += f" The high {spec['bits']} bits above the outputs carry the next state."
        text += f"""
The two generated mathematical readings agree on this function. Use it as a diagnostic
and check it against the original requirement. {layout}
BitVec.extractLsb' start width x extracts width bits from x starting at bit start.
{select.old.loop.definition(sig,spec)}
Last check: {reason}. Derive an equivalent implementation using plain fixed-width signals.
"""
    if n>=3:
        text += 'Use a different decomposition from earlier attempts. Keep only the required state.\n'
    require(len(text.encode())<=24000,'Repair exceeds context budget')
    return text


def step_checks(item,key,ctrl,partner,original,code,w,entry):
    short = archive.reachable(item,original,code,w)
    wide = two_blocks(item,original,code,w)
    entry['prefix'] = len(short)
    stress = dict(edges=len(wide))
    for rows,record in [(short,entry),(wide,stress)]:
        if rows:
            record.update(archive.votes(key,ctrl,partner,dict(w,rows=rows)))
    return stress


def confirmed(item, code, w, spec):
    return select.old.reproduce(item,code,dict(w,spec=w['rtl']),spec)


def acceptable(t, entry):
    return (entry['status']=='proved' and bool(entry['replays']) and all(entry['replays'])
            and guard.admit(t,entry,entry.get('stress'),'guarded_step'))


def repair(folder, key, item, ctrl, pool, evidence, origin, spec, ask):
    original = pool[evidence['baseline']][2]
    partner = select.old.partners.partner(key,item,ctrl)
    w = origin['witness']
    require(confirmed(item,original,w,spec), 'Original discrepancy is not reproducible')
    witnesses = [w]
    events = [select.loop.event(origin,partner,0)]
    history = []
    current, reason = original,'counterexample'
    seen = set(pool)
    for n in range(N):
        prompt = message(item,current,events,n,reason,spec)
        response = folder/f'v{n+1}.json'
        text = ask(response,prompt,SEED+n,LIMIT)
        rec = pair.read(response)
        code = base.compat.normalize(pair.prompts.extract_verilog(text),
                                     pair.sim.rtlflow.interface(item['header'])['top'])
        d = base.digest(code)
        h = dict(digest=d,tokens=rec['tokens'],finish=rec['finish'],accepted=False)
        history.append(h)
        if not code or d in seen or rec['finish']=='length':
            reason = 'length' if rec['finish']=='length' else ('repeat' if code else 'invalid')
            h['status'] = reason
            continue
        seen.add(d)
        result = select.verify_candidate(folder/f'check{n+1}',key,item,code,spec,n+1)
        require(result['digest']==d,'Changed proposed design')
        reason = result['status']
        h.update(status=reason,method=result['method'])
        if reason=='counterexample':
            found = result['witness']
            require(confirmed(item,code,found,spec),'Unconfirmed repair diagnostic')
            witnesses.append(found)
            events.append(select.loop.event(result,partner,n+1))
            current = code
        elif reason=='proved':
            replays = [select.old.reproduce(item,code,x,spec) for x in witnesses]
            h.update(replays=replays,replayed=all(replays),certificate=result['certificate'],
                     source='fresh',votes=[],prefix=None)
            if all(replays) and evidence['witness']=='step':
                h['stress'] = step_checks(item,key,ctrl,partner,original,code,w,h)
            if acceptable(evidence,h):
                h['accepted'] = True
                break
            reason = 'missing corroboration for supplied state' if all(replays) else 'replay failed'
    return history


def one(folder,k,item,ctrl,row,decision,archives,evidence,ask):
    start = decision['guarded_step']
    origin = next((h for h in row['history'] if h['digest']==row['baseline']),{})
    status = origin.get('status','unchecked')
    action = route(status,row['gate'],row['law'],start=='original')
    output = dict(control=start,status=status,action=action,promotion=[],attempts=[])
    if action=='keep':
        return output
    pool = archive.programs(k,item,ctrl,archives)
    if action=='promote':
        # In this frozen cohort every historical extra belongs to a different task.
        require(all(p[0]=='pool' for p in pool.values()), 'Unexamined historical design')
        options = prior.alternatives(row)
        if options:
            require(prior.recheck(k,item,row,ctrl,origin,options)=='none','Unexpected witness')
            output['promotion'] = [dict(slot=h['index'],digest=h['digest'],method=h['method'],
                                        certificate=h['certificate']) for h in options]
        return output
    t = evidence[k]
    require(t['law']==row['law'] and row['baseline']==t['baseline'] and
            set(pool)=={t['baseline'],*(h['digest'] for h in t['candidates'])},
            'Evidence is for a different candidate pool')
    spec = pair.read(parent.evidence.ROOT/'checks'/(k+'.json'))['models'][0]
    require(prior.recheck(k,item,row,ctrl,origin,prior.alternatives(row))==t['witness'],
            'Changed witness')
    output['attempts'] = repair(folder,k,item,ctrl,pool,t,origin,spec,ask)
    return output


def select_at(row, promote=True, budget=N):
    if promote and row['promotion']:
        return row['promotion'][0]['digest']
    return next((h['digest'] for h in row['attempts'][:budget] if h['accepted']),row['control'])


def run(replay,workers):
    cfg = snapshot()
    data,ctrl,rows,decisions,archives = inputs()
    evidence,_ = policy.validated()
    with ExitStack() as stack:
        if replay:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            def ask(path,prompt,seed,limit):
                record = pair.read(OUT/'work'/path.relative_to(root))
                text = u.validate(record,u.payload('V',prompt,seed,limit))
                path.parent.mkdir(parents=True,exist_ok=True)
                pair.seal(path,record)
                return text
        else:
            require(not (OUT/'evaluation').exists(),'Generation already closed')
            root = OUT/'work'
            pair.seal(OUT/'config.json',cfg)
            ask = u.Endpoint('V',stack).ask
        require(pair.read(OUT/'config.json')==cfg,'Changed protocol')
        def job(key):
            result = one(root/key,key,data[key],ctrl[key],rows[key],decisions[key],archives,evidence,ask)
            if result['attempts']:
                print(key,len(result['attempts']),[h['status'] for h in result['attempts']],
                      'accepted',select_at(result)!='original',flush=True)
            return result
        ordered = sorted(rows,key=lambda k:(k not in evidence,k))
        with ThreadPoolExecutor(workers) as pool:
            futures = {pool.submit(job,k):k for k in ordered}
            results = {futures[f]:f.result() for f in as_completed(futures)}
        tasks = {k:results[k] for k in sorted(results)}
        files = base.fingerprint(root)
        require(files==base.fingerprint(OUT/'work') and snapshot()==cfg, 'Reproduction failed')
        require({str(p.relative_to(root)) for p in root.rglob('v*.json')}==
                {f'{k}/v{i+1}.json' for k,r in tasks.items() for i in range(len(r['attempts']))},
                'Unexpected model responses')
        frozen = dict(config=cfg,tasks=tasks,files=files)
        if replay:
            require(pair.read(OUT/'frozen.json')==frozen,'Frozen decisions changed')
            pair.seal(OUT/'audit.json',dict(frozen=pair.sha(OUT/'frozen.json')))
            record = dict(config=cfg,tasks=tasks,audit=pair.read(OUT/'audit.json'))
            PUBLIC.mkdir(exist_ok=True,parents=True)
            pair.seal(PUBLIC/'choices.json',record)
        else:
            pair.seal(OUT/'frozen.json',frozen)
        print('Replayed' if replay else 'Frozen',len(tasks),'tasks,',
              sum(len(r['attempts']) for r in tasks.values()),'calls')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replay',action='store_true')
    parser.add_argument('--workers',type=int,default=12)
    args = parser.parse_args()
    os.umask(0o077)
    OUT.mkdir(parents=True,exist_ok=True)
    with parent.readings.locked(True):
        run(args.replay,args.workers)
