"""Audit the private evidence and freeze every policy before collecting any grades."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import fcntl
import os

import tri_agent as agent
import tri_trace as trace
import tri_sequence
from tri_agent import OUT, ROOT, check, dual, fingerprint, open_run, pair, proof, require, tri_vp
from tri_inputs import payload, validate

NAMES = ('first','vp') + tuple(role.lower()+'_'+stage for role in agent.ROLES
                                for stage in (*agent.POLICIES, 'trace'))


def records(role, data):
    initial, _, proofs = agent.inputs(role, data)
    decisions = trace.parent(role, data)
    folder = OUT/'traces'/role
    extra = proof.stage(folder, trace.config(role), data.keys())
    for k,r in extra.items():
        require(r['files'] == fingerprint(folder/k), 'Changed trace repair')
    return {k:(initial[k],proofs[k]['candidates'],decisions[k],extra[k]) for k in data}


def identity():
    return dict(arms=list(NAMES), tools={n:pair.sha(ROOT/n) for n in
                ('tri_freeze.py','tri_score.py','dual_score.py','tri_trace.py','tri_sequence.py')},
                stages={s+'/'+r:pair.sha(OUT/s/r/'sealed.json')
                        for s in ('initial','proofs','decisions','traces') for r in agent.ROLES},
                python=pair.sha(OUT/'initial/P/sealed.json'), imports=pair.sha(OUT/'imports/sealed.json'))


def verify_trace(item, pool, j, code, log):
    consensus = trace.divergence(pool, j)
    require(consensus is not None, 'No trace disagreement')
    indices, i = consensus
    require(log[-1]['pair'] == list(indices) and log[-1]['first_difference'] == i,
            'Wrong Python witness')
    _, test = pool.evaluate(code)
    require(trace.matches(pool.signal, test, pool.ps, indices), 'Failed trace replay')
    fresh = tri_vp.sim.stimuli(item['header'], trace.HOLDOUT)
    refs = [tri_vp._python(ref, fresh) for ref in pool.refs]
    require(trace.matches(fresh, tri_vp.sim.verilog(code, fresh), refs, indices),
            'Failed held-out replay')


def verify_attribution(folder, item, sig, pool, ref, rec):
    if ref['status'] != 'counterexample':
        require(rec['attribution']=='none' and not rec['votes'], 'No witness for attribution')
        return
    witness = ref['witness']
    prompt = dual.judge_prompt(item, sig, witness)
    replies = {k:validate(pair.read(folder/(k+'_judge.json')), payload(r, prompt, 301, 1024))
               for k,r in (('V','V'),('L',folder.parent.name))}
    votes = pool.votes(sig, witness)
    require(rec['votes']==votes and agent.attribute(sig, witness, votes, replies)==rec['attribution'],
            'Attribution replay failed')


def verify_role(key, item, pool, role, records):
    initial, candidates, rec, extra = records
    sig = check.interface(item)
    folder = OUT/'decisions'/role/key
    trace_dir = OUT/'traces'/role/key
    spec = OUT/'initial'/role/key/'Spec.lean'
    j = agent.select(pool, candidates)
    require(pool.record()==rec['control'] and rec['index']==j and
            rec['typed']==(initial['status']=='typed') and
            (not rec['typed'] or pair.sha(spec)==initial['spec']), 'Initial pool changed')
    verify_attribution(folder, item, sig, pool, candidates[j], rec)
    require(len(rec['attempts'])<=agent.LIMIT and len(extra['attempts'])<=agent.LIMIT,
            'Exceeded repair budget')
    results, replayed = {}, set()
    parent = None
    choices = rec['choices'] | {'trace':extra['choice']}
    for stage in (*agent.POLICIES, 'trace'):
        r = choices[stage]
        path = (trace_dir if stage=='trace' else folder)/(stage+'.sv')
        require((pair.sha(path) if path.exists() else None) == r['design'], 'Submitted RTL changed')
        code = path.read_text() if path.exists() else ''
        action = r['action']
        if stage == 'select':
            require(code == pool.codes[j] and r['status']==candidates[j]['status'], 'Wrong rank')
        elif action == 'retain':
            require(r == dict(parent, action='retain'), 'Failed fallback')
        elif stage == 'trace':
            require(action=='python_repair' and parent['status'] not in ('proved', 'counterexample')
                    and r['status']!='counterexample' and extra['attempts'][-1]['status']==r['status'],
                    'Invalid trace promotion')
            verify_trace(item, pool, j, code, extra['attempts'])
        else:
            if stage=='repair':
                require((action,rec['attribution']) in (('new_spec','SPEC'),('new_rtl','RTL')),
                        'Unattributed repair')
            else:
                require(parent['status'] in ('untranslated','missing') and action=='new_rtl',
                        'Invalid importer repair')
            score, v = pool.evaluate(code)
            require(agent.accepted(r['status'],score,pool.support(v),pool.scores[j])
                    and (action=='new_spec') == (code==pool.codes[j]), 'Invalid revision')
        if r['status']=='proved' and r['bundle'] not in replayed:
            root = OUT/r['bundle']
            require(any(root.resolve().is_relative_to(p.resolve()) for p in
                        (folder, trace_dir, OUT/'proofs'/role/key)), 'Proof belongs to another task')
            if r['revised']:
                require(action=='new_spec' and root.is_relative_to(folder/'spec_revision'),
                        'Untracked specification change')
                definition = (root/'Spec.lean').read_text()
                witness = candidates[j]['witness']
                require(check.values(sig,definition.split(':=',1)[1].strip(),[witness['inputs']])
                        == [witness['rtl']], 'Spec revision failed witness')
            else:
                definition = spec.read_text()
            proof.verify_bundle(root, sig, code, definition, r, reimport=True)
            if sig.clock:
                lifted = tri_sequence.verify(sig, (root/'Proof.lean').read_text())
                dest = OUT/'sequences'/role/key
                dest.mkdir(parents=True, exist_ok=True)
                check.put(dest/(r['proof']+'.lean'), lifted)
            replayed.add(r['bundle'])
        parent = r
        results[role.lower()+'_'+stage] = code
    return results, len(replayed)


def task(key, item, rows, write):
    pool = agent.control(key, item)
    results = dict(first=pool.codes[0], vp=pool.codes[pool.pick])
    count = 0
    for role in rows:
        designs, checked = verify_role(key, item, pool, role, rows[role][key])
        results.update(designs)
        count += checked
    ids = {}
    if write:
        folder = OUT/'submissions'/key
        folder.mkdir(parents=True, exist_ok=True)
        require(tuple(results)==NAMES, 'Missing arm')
        for arm,code in results.items():
            path = folder/(arm+'.sv')
            if code:
                require(tri_vp.sim.prepare_dut(code,'TopModule')==code, 'Unsanitized RTL')
                check.put(path, code)
            else:
                require(not path.exists(), 'Unexpected design')
            ids[arm] = pair.sha(path) if code else None
    return ids, count


def main(mode):
    write = mode=='freeze'
    data = dual.inputs()
    with (OUT/'audit.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        open_run(OUT)
        rows = {r:records(r, data) for r in (agent.ROLES if write else (mode,))}
        if write:
            cfg = identity()
        with ThreadPoolExecutor(18) as pool:
            jobs = {pool.submit(task,k,item,rows,write):k for k,item in data.items()}
            tasks = {}
            checked = 0
            for n,f in enumerate(as_completed(jobs),1):
                tasks[jobs[f]],count = f.result()
                checked += count
                if n%30==0 or n==len(jobs):
                    print(n,'tasks,',checked,'rechecked proof bundles')
        if write:
            open_run(OUT)
            require(identity()==cfg and len(tasks)==156, 'Evidence changed during replay')
            pair.seal(OUT/'manifest.json',dict(cfg,bundles=checked,
                                               sequences=fingerprint(OUT/'sequences')))
            pair.seal(OUT/'frozen.json',dict(manifest_sha256=pair.sha(OUT/'manifest.json'),
                                             tasks={k:tasks[k] for k in sorted(data)}))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=(*agent.ROLES,'freeze'))
    os.umask(0o077)
    main(parser.parse_args().mode)
