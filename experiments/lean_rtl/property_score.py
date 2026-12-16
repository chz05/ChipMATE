"""Offline scoring only. No generation calls. Check frozen inputs before any simulation."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import bench_vev2
import property_audit
import rtlflow as rtl
from property_pilot import read, seal, sha


def verify_calls(root, calls):
    seeds = [c['seed'] for c in calls]
    if len(set(seeds)) != len(seeds):
        raise ValueError('Repeated seed')
    for c in calls:
        path = root / str(c['seed'])
        if sha(path/'prompt.txt') != c['prompt'] or sha(path/'response.json') != c['answer']:
            raise ValueError('Changed model inputs or response')


def choices(root, arm, trace):
    calls = trace['calls']
    verify_calls(root, calls)
    first = verified = None
    seed = 0
    for c in calls:
        if c['seed'] != seed or seed >= 7 or (3 <= seed and first is None):
            raise ValueError('Invalid budget or early stop')
        if c['stage'] != 'rtl':
            if c['stage'] == 'keep':
                if first is None:
                    raise ValueError('KEEP without initial candidate')
                seed = 7
            else:
                seed += 1
            continue
        design = root / str(seed) / 'Design.sv'
        if sha(design) != c['design']:
            raise ValueError('Frozen RTL changed')
        if first is None:
            first = seed
        if arm == 'clean':
            seed = 7
            continue
        status = c['check']
        if status == 'pass':
            verified = seed
        if status not in ('pass', 'fail', 'unknown', 'no_claims'):
            raise ValueError('Unknown property verdict')
        seed = max(seed + 1, 3) if status == 'fail' else 7
    if (seed != 7 and not (seed == 3 and first is None)) or (first, verified) != (trace['first'], trace['verified']):
        raise ValueError('Unexpected termination or selection')
    return first, verified


def score(root: Path, workers: int):
    pilot = read(root/'pilot.json')
    variants = read(root/'variants.json')
    props = read(root/'properties.json')
    contracts = read(root/'contracts.json')
    if (pilot['properties'] != sha(root/'properties.json') or variants['properties'] != pilot['properties']
            or variants['pilot'] != sha(root/'pilot.json') or variants['contracts'] != sha(root/'contracts.json')):
        raise ValueError('Frozen input mismatch')
    arms = {**pilot['arms'], **variants['arms']}
    ids = set(read(root/'manifest.json')['questions'])
    if (set(arms) != {'original', 'clean', 'structured'} or set(props) != ids or set(contracts) != ids
            or any(set(traces) != ids for traces in arms.values())):
        raise ValueError('Incomplete trial')
    for k in ids:
        verify_calls(root/k/'properties', props[k]['calls'])
        verify_calls(root/k/'structure', contracts[k]['calls'])
        for arm, traces in arms.items():
            choices(root/k/arm, arm, traces[k])
    tasks = {t['id']: t for t in bench_vev2.tasks() if t['id'] in ids}
    ios = {k: rtl.interface(t['header']) for k, t in tasks.items()}

    def evaluate(k):
        results = {}
        for arm, traces in arms.items():
            trace = traces[k]
            for field in ('first', 'verified'):
                if arm == 'clean' and field == 'verified':
                    continue
                seed = trace[field]
                if seed is None:
                    results[arm+'_'+field] = 'no_submission'
                    continue
                if field == 'verified' and seed == trace['first']:
                    results[arm+'_verified'] = results[arm+'_first']
                    continue
                code = (root/k/arm/str(seed)/'Design.sv').read_text()
                dest = root/'evaluation'/k/arm/str(seed)
                dest.mkdir(exist_ok=True, parents=True)
                outcome = bench_vev2.score(tasks[k], code, dest)
                if outcome not in ('pass', 'mismatch', 'timeout'):
                    raise RuntimeError(f'Inspect simulation: {k} {arm} {seed} {outcome}')
                results[arm+'_'+field] = outcome
        return results

    def audit(k):
        return property_audit.audit(tasks[k], ios[k], props[k]['cases'], root/'evaluation'/k/'audit')

    keys = sorted(ids)
    with ThreadPoolExecutor(min(10, workers)) as pool:
        results = dict(zip(keys, pool.map(evaluate, keys), strict=True))
        seal(root/'scores.json', results)
        reference = dict(zip(keys, pool.map(audit, keys), strict=True))
        seal(root/'reference_check.json', reference)
    print(json.dumps({name: sum(r[name] == 'pass' for r in results.values()) for name in results[keys[0]]}))
