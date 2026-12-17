"""Blind selection, counterexample attribution and repair for VerilogEval V2."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import fcntl
import json
import os

import tri_import as rtl
import tri_proof as proof
import tri_vp
from tri_inputs import (OUT, ROOT, ROLES as MODELS, Endpoint, check, check_v, compat, dual, fingerprint, initial_v,
                        open_run, pair, parse_spec, payload, question, require, spec_prompt, validate)

ROLES = ('G', 'I')
POLICIES = ('select', 'repair', 'import')
LIMIT = 2


def control(key, item):
    folder = OUT/'initial'/'P'/key
    prompt = pair.prompts.build_p_prompt(question(item), 0, [], '')
    texts = [validate(pair.read(folder/f'p{j}.json'), payload('P', prompt, 51+j)) for j in range(3)]
    return tri_vp.pool(item, initial_v(key, item), texts)


def select(pool, proofs):
    if proofs[pool.pick]['status'] == 'proved':
        return pool.pick
    eligible = [j for j, r in enumerate(proofs)
                if r['status'] == 'proved' and pool.support(pool.vs[j]) >= 2]
    return max(eligible, key=pool.scores.__getitem__, default=pool.pick)


def attribute(sig, witness, votes, replies):
    fault = dual.decide(sig, witness, replies)
    if fault == 'RTL' and votes.count('spec') >= 2:
        return 'RTL'
    if fault == 'SPEC' and votes.count('rtl') >= 2:
        return 'SPEC'
    return 'AMBIGUOUS'


def accepted(status, score, support, old):
    return status == 'proved' and support >= 2 and score >= old


def snapshot(folder, name, code, result, action, bundle=None, route=None, revised=False):
    if code:
        check.put(folder/(name+'.sv'), code)
    status = result['status']
    record = dict(status=status, action=action,
                  design=pair.sha(folder/(name+'.sv')) if code else None)
    if status == 'proved':
        require(bundle is not None and route and code, 'Unbound proof')
        record.update(method=result['method'], route=route, proof=result['proof'],
                      bundle=str(bundle.relative_to(OUT)), revised=revised)
    return record


def revise_spec(folder, item, sig, code, circuit, route, spec, witness, pool, j, ask, log):
    """A new specification never changes the design or silently overwrites the independent one."""
    expected = witness['rtl']
    hint = ('Check your equation against the original text. Independent derivations predict '
            + json.dumps(expected) + ' for ' + json.dumps(witness['inputs'])
            + '. Correct the general rule only if warranted. Otherwise answer UNSUPPORTED.')
    for n in range(LIMIT):
        root = folder/'spec_revision'/str(n)
        answer = ask(root/'rewrite.json', spec_prompt(item, sig, spec, hint), 321+n)
        row = dict(kind='spec', status='untyped')
        log.append(row)
        if 'UNSUPPORTED' in answer:
            row['status'] = 'abstain'
            break
        try:
            revised = parse_spec(sig, answer)
            y = check.values(sig, revised.split(':=', 1)[1].strip(), [witness['inputs']])
        except check.Invalid:
            continue
        if y != [expected]:
            row['status'] = 'wrong_witness'
            continue
        result = proof.theorem(root, sig, code, circuit, revised, ask, 331+n)
        row.update(status=result['status'], support=pool.support(pool.vs[j]))
        if row['status'] == 'proved' and row['support'] >= 2:
            return snapshot(folder, 'repair', code, result, 'new_spec', root, route, True)
    return None


def propose(folder, name, item, sig, original, spec, feedback, pool, j, agents, log):
    """A different RTL must prove the same frozen spec and keep two full Python matches."""
    old = pool.scores[j]
    seen = {original}
    previous = original
    seed = 401 if name == 'repair' else 501
    for n in range(LIMIT):
        root = folder/name/str(n)
        prompt = dual.v_request(item, sig, previous, feedback)
        raw = agents['V'].ask(root/'v.json', prompt, seed+n)
        code = compat.normalize(pair.prompts.extract_verilog(raw), 'TopModule')
        row = dict(kind=name, status='duplicate')
        log.append(row)
        if code in seen:
            feedback += '\nGive a different implementation of the complete original requirement.'
            continue
        seen.add(code)
        previous = code or previous
        imported = rtl.translate(root, sig, code)
        row.update(status=imported['status'])
        if row['status'] != 'imported':
            feedback += '\n' + diagnostic(root, imported)
            continue
        _, circuit = proof.candidate(root, imported)
        result = proof.theorem(root, sig, code, circuit, spec, agents['L'].ask, seed+10+n)
        score, v = pool.evaluate(code)
        support = pool.support(v)
        row.update(status=result['status'], score=score, support=support)
        if accepted(row['status'], score, support, old):
            return snapshot(folder, name, code, result, 'new_rtl', root, imported['route'])
        feedback += ('\nThe last revision did not meet both checks. Preserve all outputs, '
                     'widths and timing described by the public requirement.')
    return None


def diagnostic(root, imported):
    if imported['status'] == 'missing':
        return 'No usable module. Return a complete single TopModule.'
    path = root/'diagnostic.txt'
    require(pair.sha(path) == imported['diagnostic'], 'Import diagnostic changed')
    # No other agent code or machine-local paths in the implementation prompt.
    import re
    return re.sub(r'/(?:[^\s/]+/)+[^\s]*', '<path>', path.read_text())[:650]


def decide(role, key, item, agents, initial, imports, candidates):
    folder = OUT/'decisions'/role/key
    folder.mkdir(parents=True, exist_ok=True)
    pool = control(key, item)
    sig = check.interface(item)
    spec = (OUT/'initial'/role/key/'Spec.lean').read_text() if initial['status']=='typed' else None
    j = select(pool, candidates)
    code = pool.codes[j]
    ref = candidates[j]
    src = str(ref.get('alias', j))
    bundle = OUT/'proofs'/role/key/src
    imp = imports[str(j)]
    imp_root = OUT/'imports'/key/src
    if imp['status'] == 'imported':
        native, circuit = proof.candidate(imp_root, imp)
        require(native == code, 'Wrong import for selection')
    choice = 'rerank' if j != pool.pick else 'control'
    selected = snapshot(folder, 'select', code, ref, choice, bundle, imp.get('route'))
    log = []
    votes, fault = [], 'none'
    repaired = None
    if ref['status'] == 'counterexample':
        witness = ref['witness']
        votes = pool.votes(sig, witness)
        prompt = dual.judge_prompt(item, sig, witness)
        replies = {k:api.ask(folder/(k+'_judge.json'), prompt, 301, 1024)
                   for k, api in agents.items()}
        fault = attribute(sig, witness, votes, replies)
        if fault == 'RTL':
            feedback = ('The following disagreement was reproduced on your RTL. Independent '
                        'readings of the text and Python support the spec value. Fix the rule, '
                        'not just this case. ' + json.dumps(witness))
            repaired = propose(folder, 'repair', item, sig, code, spec, feedback, pool, j, agents, log)
        elif fault == 'SPEC':
            repaired = revise_spec(folder, item, sig, code, circuit, imp['route'], spec,
                                   witness, pool, j, agents['L'].ask, log)
    if not repaired:
        repaired = dict(selected, action='retain')
        if code:
            check.put(folder/'repair.sv', code)
    extended = None
    if spec and repaired['status'] in ('missing', 'untranslated'):
        feedback = ('An import limitation is not evidence of a functional bug. Re-express the '
                    'full requirement in portable RTL. Keep all required state and timing. '
                    'If needed use named intermediate wires. ' + diagnostic(imp_root, imp))
        extended = propose(folder, 'import', item, sig, code, spec, feedback, pool, j, agents, log)
    if not extended:
        extended = dict(repaired, action='retain')
        if repaired['design']:
            check.put(folder/'import.sv', (folder/'repair.sv').read_text())
    record = dict(control=pool.record(), index=j, typed=spec is not None, votes=votes,
                  attribution=fault, attempts=log, choices={'select':selected, 'repair':repaired,
                                                           'import':extended})
    pair.seal(folder/'decision.json', record)
    return dict(record, files=fingerprint(folder))


def config(role):
    scripts = ('tri_agent.py', 'tri_inputs.py', 'tri_vp.py', 'tri_import.py', 'tri_proof.py')
    return dict(role=role, attempts=LIMIT, scripts={s:pair.sha(ROOT/s) for s in scripts},
                checkpoints={role:list(MODELS[role]),
                             'P':list(pair.MODELS['P']), 'V':list(pair.MODELS['V'])},
                deps={k:pair.sha(OUT/k/'sealed.json') for k in ('imports','initial/P','initial/'+role,
                                                                'proofs/'+role)})


def inputs(role, data):
    check_v(data)
    proof.prepared('P', data)
    initial = proof.prepared(role, data)
    imported = proof.stage(OUT/'imports', rtl.config(data), data.keys())
    root = OUT/'proofs'/role
    proofs = proof.stage(root, proof.config(role), data.keys())
    for k, r in proofs.items():
        require(r['files'] == fingerprint(root/k), 'Changed proof files')
    return initial, imported, proofs


def run(role):
    data = dual.inputs()
    root = OUT/'decisions'/role
    root.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        lock = stack.enter_context((root/'lock').open('a'))
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        open_run(OUT)
        initial, imported, proofs = inputs(role, data)
        cfg = config(role)
        pair.seal(root/'manifest.json', cfg)
        agents = {'V':Endpoint('V', stack), 'L':Endpoint(role, stack)}
        pool = stack.enter_context(ThreadPoolExecutor(22))
        jobs = {pool.submit(decide, role, k, item, agents, initial[k], imported[k],
                            proofs[k]['candidates']):k for k,item in data.items()}
        results = {}
        for n, f in enumerate(as_completed(jobs), 1):
            results[jobs[f]] = f.result()
            if n%20 == 0 or n==len(data):
                print(role, n, 'decisions', sum(len(r['attempts']) for r in results.values()), 'proposals')
        open_run(OUT)
        require(cfg == config(role), 'Decision configuration changed')
        pair.seal(root/'sealed.json',dict(manifest=pair.sha(root/'manifest.json'),
                                         tasks={k:results[k] for k in sorted(data)}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('role', choices=ROLES)
    os.umask(0o077)
    run(parser.parse_args().role)
