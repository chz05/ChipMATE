"""Exploratory arbitration after a stronger reachability check, with no scoring imports."""
import json
import sys

from arb_policy import ROOT, PUBLIC, require, sha, supported, validated

MODES = ('wider_search','reset_or_comb','guarded_step')


def admit(t, c, stress, mode):
    require(mode in MODES)
    if not supported(t,c,'uniform'):
        return False
    if t['witness']!='step':
        return True
    if mode=='reset_or_comb':
        return False
    observations = []
    if c['prefix']:
        observations.append(c['votes'])
    if stress['edges']:
        observations.append(stress['votes'])
    if not observations:
        return False
    # An existential prefix does not disambiguate the meaning of a state update.
    if mode=='wider_search' or t['law']=='proved' or t['covered']:
        return True
    return all(votes.count('spec')>=2 for votes in observations)


def decide(t, checks, mode):
    candidates = [c for c in t['candidates'] if admit(t,c,checks.get(c['digest']),mode)]
    if not candidates:
        return 'original'
    return max(candidates,key=lambda c:(c['source']=='pool',
                                        c['after'] if c['after'] is not None else -1))['digest']


def build():
    tasks, old = validated()
    stress = json.loads((PUBLIC/'stress.json').read_bytes())
    require(stress['script']==sha(ROOT/'arb_stress.py') and stress['freeze']==sha(PUBLIC/'freeze.json'))
    index = {(r['task'],r['digest']):r for r in stress['checks']}
    required = {(k,c['digest']) for k,t in tasks.items() if t['witness']=='step'
                for c in t['candidates'] if c['status']=='proved' and c['replayed']}
    require(index.keys()==required and len(index)==len(stress['checks']))
    decisions = {}
    for k in old:
        if k in tasks:
            by_id = {d:v for (task,d),v in index.items() if task==k}
            decisions[k] = {m:decide(tasks[k],by_id,m) for m in MODES}
        else:
            decisions[k] = dict.fromkeys(MODES,'original')
    return dict(script=sha(ROOT/'arb_decide.py'),stress=sha(PUBLIC/'stress.json'),
                selections=decisions)


if __name__=='__main__':
    path = PUBLIC/'exploratory.json'
    obj = build()
    if sys.argv[1:]==['--write']:
        with path.open('x') as f:
            json.dump(obj,f,indent=2)
            f.write('\n')
    require(json.loads(path.read_bytes())==obj)
    print('Verified exploratory decisions on',len(obj['selections']),'tasks')
