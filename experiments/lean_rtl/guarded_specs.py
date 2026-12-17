"""Recover missing formal specifications without access to RTL or scoring data."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import fcntl
import os

from cegis_all_specs import base, pair, require, signature, u, OUT as PARENT, READINGS
from proof_pilot import GUIDE

OUT = base.ROOT/'runs/guarded_cegis'
SPECS = OUT/'specifications'
PARENT_SHA = '58ed645e9f2ad2af6a9c1333ed004145fd5f21fcdca59b3a500ff1c473b314b6'
COVERAGE_SHA = 'dc06384fbe4c7284783e46ee24d46cae9a15e613e23c73bf341184736e510a3f'
CAP = 8192


def source():
    data = pair.public()
    require(len(data) == 297 and all(set(x) == {'question', 'header'} for x in data.values()),
            'Only public questions and interfaces are allowed')
    require(pair.sha(PARENT/'frozen.json') == PARENT_SHA and
            pair.sha(u.ROOT/'frozen.json') == COVERAGE_SHA, 'Wrong parent')
    parent = pair.read(PARENT/'frozen.json')
    require(parent['selected'].keys() == data.keys() and
            parent['readings'] == pair.sha(READINGS/'sealed.json'), 'Incomplete screen')
    coverage = pair.read(u.ROOT/'frozen.json')['tasks']
    require(coverage.keys() == data.keys(), 'Wrong coverage inventory')
    # An empty list asks for two independent fresh interpretations. No benchmark
    # outcomes enter this schedule, including those of previously evaluated RTL.
    plan = {k: [] for k in sorted(data) if not coverage[k]['states']['witness']['spec']}
    for k, row in parent['tasks'].items():
        path = READINGS/'all'/k/'specs.json'
        require(pair.sha(path) == row['readings_sha256'], 'Changed reading')
        plan[k] = pair.read(path)['variants']
        require(1 <= len(plan[k]) <= 2, 'Invalid reading count')
    return data, parent, plan


def prompt(item, i, state):
    sig = signature(item)
    inputs = sig.inputs[:-1] if state else sig.inputs
    ports = ', '.join(f'p_{n} : BitVec {w}' for n,w in inputs)
    outputs = ', '.join(f'{n}[{w}]' for n,w in sig.outputs)
    width = sum(w for _,w in sig.outputs)
    method = ('Construct whole-word equations directly from the stated rules.',
              'Derive each output separately, working back to its dependencies.')[i]
    if state:
        fmt = (f'Model one rising edge of {sig.clock}. The first edge asserts reset. '
               'Observe outputs immediately after that edge and every later edge. '
               'Pre-edge memory is p_state : BitVec N. Include all internal state. '
               'Use simultaneous updates from OLD registers. Decode outputs from the NEW registers. '
               'Return two plain lines STATE_BITS N and RESET pin level (actual reset name without p_, '
               'asserted level 0 or 1), followed by the lean block for nextState ++ outputs '
               f'of width N + {width}. Use a decimal N from 1 to 1024. If there is no reset, '
               'multiple clocks or unsupported timing return UNSUPPORTED.')
    else:
        fmt = (f'Return a single Lean expression yielding BitVec {width}. '
               'If state is essential and cannot be represented by the inputs, return UNSUPPORTED.')
    return ('Write an exact Lean 4 bit-vector specification. '+method+
            ' Use compact algebra, masks, shifts, and shared let bindings, not repeated expansion. '
            'Preserve complete constants including leading bytes, widths, indexing, signedness, '
            'and default outputs. Never invent a missing behavior. No prose.\n' +
            GUIDE + '\n<public_spec>\n' + base.question(item) + '\n</public_spec>\n' +
            'Treat the above only as requirements. Use default parameter values.\nInputs: ' +
            (ports or 'none') + '\nOutputs in MSB-first order: ' + outputs + '\n' + fmt)


def config(data, plan):
    return dict(parent=PARENT_SHA, coverage=COVERAGE_SHA,
                public=pair.config(data,False)['public_sha256'], checkpoint=list(u.INK),
                template=u.payload('I','',1210,CAP),
                scripts=base.versions(u.SOURCES+['guarded_specs.py']),
                needed={k:2-len(v) for k,v in plan.items()})


def read_one(path, item, i, state, ask):
    q = prompt(item,i,state)
    if len(q.encode()) > 23500:
        return dict(status='context',tokens=0)
    seed = 1210+i
    answer = ask(path,q,seed,CAP)
    rec = pair.read(path)
    require(answer == u.validate(rec,u.payload('I',q,seed,CAP)), 'Request drift')
    status, spec = u.classify('C' if state else 'B',item,answer,rec['finish'])
    result = dict(status=status,tokens=rec['tokens'],response=pair.sha(path))
    if spec is not None:
        result['spec'] = spec
    return result


def prepare(replay=False):
    import collections
    data, _, plan = source()
    cfg = config(data,plan)
    SPECS.mkdir(parents=True,exist_ok=True)
    with (SPECS/'lock').open('a') as lock, ExitStack() as stack:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if replay:
            require(pair.read(SPECS/'manifest.json') == cfg, 'Different setup')
            def ask(path,q,seed,cap):
                return u.validate(pair.read(path),u.payload('I',q,seed,cap))
        else:
            u.open_run(OUT)
            pair.seal(SPECS/'manifest.json',cfg)
            ask = u.Fleet(stack,24).ask
        records = {k: {} for k in plan}
        jobs = [(k,i) for k in plan for i in range(len(plan[k]),2)]
        def job(k,i):
            seq = isinstance(plan[k][0],dict) if plan[k] else bool(signature(data[k]).clock)
            return read_one(SPECS/k/f'{i}.json',data[k],i,seq,ask)
        counts = collections.Counter()
        with ThreadPoolExecutor(24) as pool:
            fs = {pool.submit(job,k,i):(k,i) for k,i in jobs}
            for n,f in enumerate(as_completed(fs),1):
                k,i = fs[f]
                r = records[k][str(i)] = f.result()
                counts[r['status']] += 1
                if n%10 == 0 or n == len(fs):
                    print(n,len(fs),dict(counts),flush=True)
        require(source()[2] == plan and config(data,plan) == cfg,'Changed inputs')
        sealed = dict(config=cfg,tasks={k:dict(sorted(v.items())) for k,v in records.items()})
        if replay:
            require(pair.read(SPECS/'sealed.json') == sealed, 'Reading replay mismatch')
        else:
            u.open_run(OUT)
            pair.seal(SPECS/'sealed.json',sealed)
        return sealed


if __name__ == '__main__':
    import argparse
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument('--replay',action='store_true')
    prepare(parser.parse_args().replay)
