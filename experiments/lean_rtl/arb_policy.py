"""Deterministic arbitration on evidence, with no imports from grading or inference."""
import csv
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT/'results/arb_replay'
PARENT = ROOT/'results/proof_priority'
POLICIES = ('pool','published','extend','uniform','reachable','corroborated','nondecreasing',
            'paired','majority','unanimous_veto','pool_reachable',
            'extend_reachable','extend_corroborated','extend_plural','plural')
CHOICES = 'c91ad3abf8272cd448597b58b2b4f7d936183d7cd14942ef2840c6218fd1c996'


def require(value, message='Invalid record'):
    if not value:
        raise ValueError(message)


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def supported(t, c, policy):
    """Every new pick must clear all formal gates, including the reference-free replay."""
    if (t['law']=='conflict' or t['witness'] not in ('comb','trace','step')
            or c['status']!='proved' or c['method'] not in ('direct','induction')
            or not c['certificate'] or c['replayed'] is not True):
        return False
    if policy in ('pool','published','pool_reachable') and c['source']!='pool':
        return False
    votes = c['votes']
    majority = votes.count('spec')>=2
    concrete = t['witness']!='step' or bool(c['prefix'])
    if policy in ('reachable','pool_reachable'):
        return concrete
    if policy=='plural':
        return concrete and (t['law']=='proved' or t['covered'] or 'spec' in votes)
    if policy=='corroborated':
        return concrete and (t['law']=='proved' or t['covered'] or majority)
    if policy=='nondecreasing':
        return t['before'] is not None and c['after'] is not None and c['after']>=t['before']
    if policy=='paired':
        return c['partner']=='spec'
    if policy=='majority':
        return majority
    if policy=='unanimous_veto':
        return not (len(votes)>=2 and all(v=='rtl' for v in votes))
    return True


def choose(t, policy):
    require(policy in POLICIES)
    # Incremental runs can act only where the published system kept the baseline.
    if policy.startswith('extend_'):
        previous = choose(t,'published')
        if previous!=t['baseline']:
            return previous
        policy = policy.removeprefix('extend_')
    if policy in ('published','extend') and t['inherited']!=t['baseline']:
        return t['inherited']
    eligible = [c for c in t['candidates'] if supported(t,c,policy)]
    if not eligible:
        return t['baseline']
    # Preserve the order of the earlier pool. Only consult repairs if it has no proof.
    return max(eligible,key=lambda c:(c['source']=='pool', c['after'] if c['after'] is not None else -1))['digest']


def decisions(evidence):
    require(sha(PARENT/'choices.csv')==CHOICES)
    with (PARENT/'choices.csv').open() as f:
        previous = list(csv.DictReader(f))
    keys = {r['task'] for r in previous}
    require(len(keys)==len(previous)==297 and set(evidence['tasks'])<=keys)
    chosen = {}
    for r in previous:
        key = r['task']
        t = evidence['tasks'].get(key)
        if t is None:
            require(r['original_status']!='counterexample' and r['witness_pick']==r['native'])
            chosen[key] = dict.fromkeys(POLICIES, 'original')
            continue
        require(r['original_status']=='counterexample')
        slots = {c['digest']: c['slot'] for c in t['candidates'] if c['source']=='pool'}
        require(len({c['digest'] for c in t['candidates']} | {t['baseline']})==len(t['candidates'])+1)
        require(t['inherited'] in {t['baseline'],*(c['digest'] for c in t['candidates'])})
        slots[t['baseline']] = r['native']
        require(slots[choose(t,'pool')]==r['witness_pick'], 'Changed original pool result')
        chosen[key] = {}
        for p in POLICIES:
            d = choose(t,p)
            chosen[key][p] = 'original' if d==t['baseline'] else d
    return chosen


def protocol(evidence):
    return dict(choices=CHOICES, verifier=sha(ROOT/'arb_replay.py'), selector=sha(Path(__file__)),
                evidence=sha(evidence), tasks=297, policies=list(POLICIES))


def freeze():
    import arb_replay as replay
    from arb_replay import pair, OUT
    path = OUT/'evidence.json'
    e = pair.read(path)
    require(e['config']==replay.config() and pair.read(OUT/'audited.json')==dict(evidence=sha(path)))
    parent = pair.read(replay.parent.OUT/'frozen.json')['tasks']
    require(len(parent)==297 and all(k in e['tasks'] or t['previous']==t['baseline']
                                    for k,t in parent.items()))
    selected = decisions(e)
    require(set(selected)==set(parent))
    record = dict(config=protocol(path), selections=selected)
    pair.seal(OUT/'freeze.json',record)
    # Public evidence contains only hashes, slot labels, reason codes and aggregate rates.
    for name in ('evidence.json','freeze.json'):
        file = PUBLIC/name
        if not file.exists():
            with file.open('xb') as f:
                f.write((OUT/name).read_bytes())
        require(sha(file)==sha(OUT/name))
    print('Frozen decisions vs V+P', {p:sum(r[p]!='original' for r in selected.values()) for p in POLICIES})


def validated():
    path = PUBLIC/'evidence.json'
    record = json.loads((PUBLIC/'freeze.json').read_bytes())
    evidence = json.loads(path.read_bytes())
    require(record==dict(config=protocol(path),selections=decisions(evidence)))
    return evidence['tasks'],record['selections']


if __name__=='__main__':
    freeze()
