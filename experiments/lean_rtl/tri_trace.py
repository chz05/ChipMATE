"""Attempt 5. Use a Python disagreement for repair, never as an equivalence proof."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import fcntl
import json
import os
from itertools import combinations

import tri_agent as agent
from tri_agent import OUT, ROOT, Endpoint, check, compat, dual, fingerprint, open_run, pair, proof, require, rtl, tri_vp

HOLDOUT = 4242


def valid(signal, trace):
    rows, error = trace
    return (error is None and rows is not None and len(rows) == len(signal.rows)-signal.offset
            and all(tri_vp._known(row, signal.outputs) for row in rows))


def divergence(pool, j):
    """A pair must agree as whole trajectories, with every output present."""
    if not pool._ran(pool.vs[j]):
        return None
    for a,b in combinations(range(3), 2):
        ref = pool.ps[a]
        if not valid(pool.signal, ref) or ref != pool.ps[b]:
            continue
        for i,(expected,actual) in enumerate(zip(ref[0], pool.vs[j][0], strict=True)):
            if actual != expected:
                return (a,b), i
    return None


def matches(signal, trace, refs, indices):
    return valid(signal, trace) and all(refs[i] == trace for i in indices)


def revise(folder, role, key, item, record, pool, agents, log):
    sig = check.interface(item)
    j = record['index']
    require(pool.record()==record['control'], 'Control simulation differed during trace repair')
    example = divergence(pool, j)
    if example is None:
        return None
    pair_ids, i = example
    offset = pool.signal.offset
    signal = tri_vp.sim.stimuli(item['header'], HOLDOUT)
    refs = [tri_vp._python(ref, signal) for ref in pool.refs]
    witness = dict(inputs=pool.signal.rows[max(0,i+offset-3):i+offset+1],
                   row=i, rtl=pool.vs[j][0][i], predicted=pool.ps[pair_ids[0]][0][i])
    feedback = ('Two independent Python predictions agree for a full trace and conflict with '
                'the RTL. The last input below has this disagreement. Prior inputs give only '
                'recent context. These predictions can be wrong. Re-read the original request, '
                'correct the general behavior and never hardcode the example. ' + json.dumps(witness))
    previous = pool.codes[j]
    spec = (OUT/'initial'/role/key/'Spec.lean').read_text() if record['typed'] else None
    seen = {previous}
    for n in range(agent.LIMIT):
        root = folder/str(n)
        reply = agents['V'].ask(root/'v.json', dual.v_request(item, sig, previous, feedback), 601+n)
        code = compat.normalize(pair.prompts.extract_verilog(reply), 'TopModule')
        row = dict(status='duplicate', pair=list(pair_ids), first_difference=i)
        log.append(row)
        if not code or code in seen:
            feedback += '\nUse another implementation.'
            continue
        seen.add(code)
        previous = code
        _, trace = pool.evaluate(code)
        if not matches(pool.signal, trace, pool.ps, pair_ids):
            row.update(status='trace_mismatch')
            continue
        second = tri_vp.sim.verilog(code, signal)
        if not matches(signal, second, refs, pair_ids):
            row.update(status='holdout_mismatch')
            continue
        result = dict(status='no_spec')
        route = None
        if spec:
            imported = rtl.translate(root, sig, code)
            result = dict(status=imported['status'])
            if result['status']=='imported':
                route = imported['route']
                _, circuit = proof.candidate(root, imported)
                result = proof.theorem(root, sig, code, circuit, spec, agents['L'].ask, 611+n)
        row.update(status=result['status'])
        if result['status'] != 'counterexample':
            return agent.snapshot(folder, 'trace', code, result, 'python_repair', root, route)
    return None


def decide(role, key, item, record, agents):
    folder = OUT/'traces'/role/key
    folder.mkdir(parents=True, exist_ok=True)
    before = record['choices']['import']
    log = []
    choice = None
    if (before['status'] not in ('proved', 'counterexample')
            and record['control']['support'][record['index']] < 2):
        choice = revise(folder, role, key, item, record, agent.control(key, item), agents, log)
    if not choice:
        choice = dict(before, action='retain')
        if before['design']:
            src = OUT/'decisions'/role/key/'import.sv'
            require(pair.sha(src) == before['design'], 'Wrong parent design')
            check.put(folder/'trace.sv', src.read_text())
    return dict(choice=choice, attempts=log, files=fingerprint(folder))


def config(role):
    return dict(decisions=pair.sha(OUT/'decisions'/role/'sealed.json'), role=role,
                script=pair.sha(ROOT/'tri_trace.py'), holdout=HOLDOUT)


def parent(role, data):
    root = OUT/'decisions'/role
    records = proof.stage(root, agent.config(role), data.keys())
    for k, r in records.items():
        require(fingerprint(root/k) == r['files'], 'Decision changed')
    return records


def run(role):
    data = dual.inputs()
    root = OUT/'traces'/role
    root.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        lock = stack.enter_context((root/'lock').open('a'))
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        open_run(OUT)
        agent.inputs(role, data)
        records = parent(role, data)
        cfg = config(role)
        pair.seal(root/'manifest.json', cfg)
        agents = {'V':Endpoint('V', stack), 'L':Endpoint(role, stack)}
        pool = stack.enter_context(ThreadPoolExecutor(18))
        jobs = {pool.submit(decide, role, k, item, records[k], agents):k for k,item in data.items()}
        results = {}
        for n, f in enumerate(as_completed(jobs), 1):
            results[jobs[f]] = f.result()
            if n%30 == 0 or n==len(data):
                print(role, n, 'decisions', sum(len(r['attempts']) for r in results.values()), 'proposals')
        open_run(OUT)
        require(cfg == config(role), 'Trace configuration changed')
        pair.seal(root/'sealed.json',dict(manifest=pair.sha(root/'manifest.json'),
                                         tasks={k:results[k] for k in sorted(data)}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('role', choices=agent.ROLES)
    os.umask(0o077)
    run(parser.parse_args().role)
