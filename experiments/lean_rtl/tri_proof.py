"""Universal checks of frozen independent specifications against imported RTL."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path

import tri_import as rtl
from tri_inputs import (Endpoint, OUT, ROOT, check, dual, fingerprint, open_run, pair,
                        require, stage_config)


def stage(root, config, keys):
    path = root / 'manifest.json'
    record = pair.read(root/'sealed.json')
    require(pair.read(path) == config and record['manifest'] == pair.sha(path)
            and record['tasks'].keys() == keys, 'Mismatched stage: '+root.name)
    return record['tasks']


def prepared(role, data):
    root = OUT/'initial'/role
    rows = stage(root, stage_config(role), data.keys())
    for key, row in rows.items():
        require(row['files'] == fingerprint(root/key), 'Edited first response: '+key)
    return rows


def candidate(root, record):
    require(record['status'] == 'imported' and pair.sha(root/'Design.sv') == record['design']
            and pair.sha(root/'Circuit.lean') == record['circuit'], 'Changed RTL import')
    return (root/'Design.sv').read_text(), (root/'Circuit.lean').read_text()


def theorem(root, sig, code, circuit, spec, ask, seed):
    """Agent controls only the tactic. The statement and both functions are fixed."""
    root.mkdir(parents=True, exist_ok=True)
    check.put(root/'Design.sv', code)
    check.put(root/'Circuit.lean', circuit)
    check.put(root/'Spec.lean', spec)
    prompt = dual.proof_request(sig, circuit, spec)
    attempts = []
    if len(prompt.encode()) < 24000:
        attempts.append(('agent', ask(root/'tactic.json', prompt, seed, 1024)))
    # Lean still checks every automated tactic and the exact same statement.
    attempts.append(('solver', ('intros\n' if sig.inputs else '')+'unfold circuit spec\nbv_decide'))
    if check.bits(sig) <= 8:
        attempts.append(('kernel', 'decide +kernel'))
    rows = check.domain(sig)
    try:
        cy, sy = [check.values(sig, d.split(':=', 1)[1].strip(), rows) for d in (circuit, spec)]
    except check.Invalid:
        return dict(status='unknown', reason='replay')
    seen = set()
    for method, proof in attempts:
        try:
            tactic = check.tactic(sig, proof)
        except check.Invalid:
            continue
        if tactic in seen:
            continue
        seen.add(tactic)
        dest = root/method
        dest.mkdir(exist_ok=True)
        check.put(dest/'Design.sv', code)
        try:
            witness = check.prove(dest, sig, circuit, spec, proof, cy, sy)
        except check.Invalid as exc:
            check.put(dest/'diagnostic.txt', str(exc)[:1024])
            continue
        if witness is not None:
            return dict(status='counterexample', method=method, witness=witness)
        check.put(root/'Proof.lean', (dest/'Proof.lean').read_text())
        return dict(status='proved', method=method, proof=pair.sha(root/'Proof.lean'))
    return dict(status='unknown', reason='no_certificate')


def verify_bundle(root, sig, code, spec, record, reimport=False):
    """A certificate is valid only for these exact bytes and the unrestricted goal."""
    require(record['status'] == 'proved' and (root/'Design.sv').read_text() == code
            and (root/'Spec.lean').read_text() == spec and pair.sha(root/'Proof.lean') == record['proof'],
            'Certificate identity changed')
    circuit = (root/'Circuit.lean').read_text()
    source = (root/'Proof.lean').read_text()
    prefix = check.lean._PRE + circuit + spec + '\n' + check.goal(sig) + '\n'
    suffix = '\n#print axioms verified\n'
    require(source.startswith(prefix) and source.endswith(suffix), 'Edited theorem or functions')
    body = source[len(prefix):-len(suffix)]
    require(check.tactic(sig, body) == body, 'Unexpected proof tactic')
    if reimport:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            _, actual, _, _ = check.translate(Path(tmp), sig, code, dual.routes(sig))
            require(circuit == actual, 'Import replay differs')
    passed, _ = check.check_lean(source)
    require(passed, 'Proof replay failed')


def prove_initial(root, key, item, imported, role, initial, api):
    sig = check.interface(item)
    folder = root/key
    folder.mkdir(exist_ok=True)
    spec = None
    if initial['status'] == 'typed':
        path = OUT/'initial'/role/key/'Spec.lean'
        require(pair.sha(path) == initial['spec'], 'Changed formal specification')
        spec = path.read_text()
    results = []
    for j in range(3):
        rec = imported[str(j)]
        if 'alias' in rec:
            results.append(dict(results[rec['alias']], alias=rec['alias']))
        elif rec['status'] != 'imported':
            results.append(dict(status=rec['status']))
        elif not spec:
            results.append(dict(status='no_spec'))
        else:
            code, circuit = candidate(OUT/'imports'/key/str(j), rec)
            result = theorem(folder/str(j), sig, code, circuit, spec, api.ask, 141+j)
            results.append(result)
    return dict(candidates=results, files=fingerprint(folder))


def config(role):
    return dict(role=role, scripts={n:pair.sha(ROOT/n) for n in ('tri_proof.py','tri_inputs.py')},
                imports=pair.sha(OUT/'imports/sealed.json'),
                inputs=pair.sha(OUT/'initial'/role/'sealed.json'), limit=1024)


def main(role):
    os.umask(0o077)
    data = dual.inputs()
    imported = stage(OUT/'imports', rtl.config(data), data.keys())
    initial = prepared(role, data)
    root = OUT/'proofs'/role
    root.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        lock = stack.enter_context((root/'lock').open('a'))
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        open_run(OUT)
        cfg = config(role)
        pair.seal(root/'manifest.json', cfg)
        api = Endpoint(role, stack)
        pool = stack.enter_context(ThreadPoolExecutor(28))
        jobs = {pool.submit(prove_initial, root, k, item, imported[k], role, initial[k], api):k
                for k, item in data.items()}
        results = {}
        for n, future in enumerate(as_completed(jobs), 1):
            results[jobs[future]] = future.result()
            if n % 20 == 0 or n == len(data):
                print(role, n, 'tasks,', sum(any(t['status']=='proved' for t in r['candidates'])
                                             for r in results.values()), 'with proof', flush=True)
        require(cfg == config(role), 'Proof configuration changed')
        open_run(OUT)
        pair.seal(root/'sealed.json', dict(manifest=pair.sha(root/'manifest.json'),
                                          tasks={k:results[k] for k in sorted(data)}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('role', choices=['G', 'I'])
    main(parser.parse_args().role)
