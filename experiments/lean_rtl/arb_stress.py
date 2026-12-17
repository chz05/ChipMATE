"""Post-selection stress test for counterexamples with a supplied previous output."""
from itertools import product
from pathlib import Path
import os
import sys

from arb_replay import pair, base, parent, select, trace, votes, sources, programs, PUBLIC, OUT
from arb_policy import require, sha, validated


def two_blocks(item, old, new, w):
    """Try two constant input blocks on small visible-state circuits from a fresh start.

    This diagnostic never concludes unreachability. No name, task ID, or outcome
    participates in the search. Check the resulting trace again in two fresh runs.
    """
    sig = select.signature(item)
    pins = sig.inputs[:-1]
    width = sig.inputs[-1][1]
    if width>4 or sum(b for _,b in pins)>4:
        return []
    vectors = [dict(zip([n for n,_ in pins],values,strict=True))
               for values in product(*(range(1<<b) for _,b in pins))]
    goal = w['inputs']['previous']
    probe = {n:w['inputs'][n] for n,_ in pins}
    def ready(value):
        return all(type(x) is int for x in value.values()) and select.check.packed(sig,value)==goal
    for start, advance in product(vectors,repeat=2):
        rows = [start]*width + [advance]*(1<<width)
        a,b = [trace(sig,item,c,rows) for c in (old,new)]
        for i,(x,y) in enumerate(zip(a,b)):
            if not ready(x) or not ready(y):
                continue
            test = rows[:i+1]+[probe]
            original, alternate = [trace(sig,item,c,test) for c in (old,new)]
            if (original and alternate and ready(original[-2]) and ready(alternate[-2])
                    and original[-1]==w['rtl'] and alternate[-1]==w['spec']):
                return test
    return []


def run():
    tasks,_ = validated()
    rows = pair.read(parent.OUT/'frozen.json')['tasks']
    require(pair.sha(parent.OUT/'frozen.json')==pair.read(OUT/'evidence.json')['config']['parent'])
    data,_,_ = parent.readings.inputs()
    controls = base.verify(data)
    archives = sources()
    checks = []
    for key,t in tasks.items():
        if t['witness']!='step':
            continue
        w = next(h['witness'] for h in rows[key]['history'] if h['digest']==t['baseline'])
        item = data[key]
        pool = programs(key,item,controls[key],archives)
        for c in t['candidates']:
            if c['status']!='proved' or not c['replayed']:
                continue
            prefix = two_blocks(item,pool[t['baseline']][2],pool[c['digest']][2],w)
            result = {}
            if prefix:
                partner = select.old.partners.partner(key,item,controls[key])
                result = votes(key,controls[key],partner,dict(w,rows=prefix))
            checks.append(dict(task=key,digest=c['digest'],edges=len(prefix),**result))
    report = dict(script=sha(Path(__file__)),freeze=sha(PUBLIC/'freeze.json'),checks=checks)
    if sys.argv[1:]==['--write']:
        pair.seal(PUBLIC/'stress.json', report)
    require(report==pair.read(PUBLIC/'stress.json'),'Changed stress results')
    print('Replayed',len(checks),'single-step candidate checks')


if __name__=='__main__':
    os.umask(0o077)
    with parent.readings.locked(True):
        run()
