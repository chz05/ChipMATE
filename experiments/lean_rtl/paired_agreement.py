"""Rerank saved candidate pairs by joint output agreement on each input.

This is an offline diagnostic. It never changes the feedback, original
selections or benchmark scores. New feedback could change the candidate pool.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import chipmate_v_lean as experiment
import legacy_inputs
import paired_agents as pair
from paired_agents import read, sim
from paired_audit import digest, require


def joint_rate(outputs, left, right):
    """Require all ports to match on a row. An undefined value never matches."""
    matches = sum(all(a[n] is not None and a[n]==b[n] for n,_ in outputs)
                  for a,b in zip(left,right,strict=True))
    return 1-(len(left)-matches)/len(left)


def choose(turns):
    best = max(turns,key=lambda x:x[0])
    if best[0]>0:
        return best
    return next((x for x in reversed(turns) if x[2]),(-1.,None,''))


def compare(root, key, header, record, alternatives=None):
    # These cases cannot change the final choice. A perfect match is perfect
    # under either metric, and an all-zero trajectory keeps the same fallback.
    if len(sim.stimuli(header,pair.SEED,2).outputs)==1:
        return 'single_output'
    if record['best']==1:
        return 'perfect'
    if record['best']<=0:
        return 'all_zero'

    original, joint = [], []
    for t,turn in enumerate(record['history']):
        folder = root/'lean'/key/f'turn_{t}'
        vdir = folder if t else root/'first'/key
        sig = sim.stimuli(header,pair.SEED+t)
        scores, codes = [], []
        for i in range(pair.PAIRS):
            vr = read(vdir/f'v{i}.json')['content']
            rr = read(folder/f'r{i}.json')['content']
            code = sim.prepare_dut(pair.prompts.extract_verilog(vr),sig.top)
            ref = pair.lean_reference.extract(rr)
            codes.append(code)
            cached = read(folder/str(i)/'check.json')
            check = cached['outcome']
            require(cached['verilog']==digest(code) and cached['reference']==digest(ref)
                    and check['match_rate']==turn['rates'][i], 'Changed record at '+key)
            if not check['match_rate']:
                scores.append(0.)
                continue
            v = sim.verilog(code,sig)
            r = pair.reference('lean',ref,sig)
            require(not v[1] and not r[1] and sim.compare(sig,v,r)==check,
                    'Cannot reproduce the original simulation at '+key)
            scores.append(joint_rate(sig.outputs,v[0],r[0]))
        for choices, rates in ((original,turn['rates']),(joint,scores)):
            i, score = pair.rank([dict(match_rate=a) for a in rates])
            choices.append((score,[t,i],codes[i]))
    score, selected, code = choose(original)
    require((score,selected,digest(code))==(record['best'],record['selected'],record['design']),
            'Original selection mismatch at '+key)
    alternative = choose(joint)[2]
    if code==alternative:
        return 'unchanged'
    if alternatives is not None:
        alternatives[key] = alternative
    return 'changed'


def run(root, alternatives=None):
    if root==pair.BASE:
        data,_ = legacy_inputs.load()
    elif root==experiment.OUT:
        data = pair.public()
        require((root/'audit.json').is_file(), 'Missing frozen audit')
        experiment.verify(root,data,experiment.config(data))
    else:
        raise ValueError('Unknown study')
    frozen = read(root/'lean/frozen.json')['tasks']
    keys = sorted(frozen)
    with ThreadPoolExecutor(10) as workers:
        rows = list(workers.map(lambda k:compare(root,k,data[k]['header'],frozen[k],alternatives),keys))
    return dict(counts=dict(Counter(rows)),
                changed=[k for k,v in zip(keys,rows,strict=True) if v=='changed'])


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('study',choices=('qwen','chipmate'))
    args = parser.parse_args()
    print(run(pair.BASE if args.study=='qwen' else experiment.OUT))
