"""Recheck frozen V+P and historical repair candidates. No grades or inference."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import os
import tempfile

import proof_priority as prior
from proof_priority import base, pair, parent, require, select

OUT = base.ROOT / 'runs/arb_replay'
PUBLIC = base.ROOT / 'results/arb_replay'
SOURCES = {
    'cegis': 'ac7b17a249349281c4e24d53b78bd49b5ff84f33f9902ff9c0d61b3a0a4930d5',
    'cegis_all': '58ed645e9f2ad2af6a9c1333ed004145fd5f21fcdca59b3a500ff1c473b314b6',
    'guarded_final': 'e0d706adf721dd44599760f96e8578e581cf829ba544b143be070185c4dba06c',
    'specfirst': parent.PRIOR,
}


def sources():
    archives = {}
    for name, expected in SOURCES.items():
        path = OUT.parent/name/'frozen.json'
        require(pair.sha(path) == expected, 'Unexpected repair archive')
        archives[name] = pair.read(path)['tasks']
    return archives


def programs(key, item, ctrl, archives):
    """Deduplicate within a task. Read only native designs bound to frozen inventories."""
    codes = base.pool_codes(key, item, ctrl['turns'])
    require(list(map(base.digest, codes)) == ctrl['pool'], 'Changed baseline pool')
    pool = {}
    for i, code in enumerate(codes):
        if code:
            pool.setdefault(base.digest(code), ('pool', str(i), code))
    for source, tasks in archives.items():
        if key not in tasks:
            continue
        for filename, digest in sorted(tasks[key]['files'].items()):
            if len(Path(filename).parts) != 2 or not filename.endswith('/Native.sv') or digest in pool:
                continue
            f = OUT.parent/source/'repairs'/key/filename
            code = f.read_text()
            require(pair.sha(f)==digest, 'Changed historical design')
            if not code:
                continue
            require(base.digest(code)==digest, 'Changed historical encoding')
            pool[digest] = (source, f.parent.name, code)
    return pool


def trace(sig, item, code, rows):
    """Free-running RTL with external inputs only. Read back each rising edge."""
    pins = sig.inputs[:-1]
    decl = [f"reg {sig.clock};"] + [f"reg [{w-1}:0] {n};" for n,w in pins]
    decl += [f"wire [{w-1}:0] {n};" for n,w in sig.outputs]
    names = [sig.clock] + [n for n,_ in pins + sig.outputs]
    top = pair.sim.rtlflow.interface(item['header'])['top']
    tb = ['module stim_tb;', *decl, f'{top} dut (' + ','.join(f'.{n}({n})' for n in names) +
          ');', 'initial begin']
    fmt = ' '.join(n+'=%0d' for n,_ in sig.outputs)
    values = ','.join(n for n,_ in sig.outputs)
    for i, row in enumerate(rows):
        tb.append(f'{sig.clock}=0; #1;')
        tb.extend(f"{n}={w}'d{row[n]};" for n,w in pins)
        tb.append(f'#1; {sig.clock}=1; #1; $display("TEST_{i} {fmt}",{values});')
    tb.append('$finish; end endmodule')
    out, err = pair.sim.verilog(pair.sim.prepare_dut(code,top),
                                pair.sim.Signals(top,pins,sig.outputs,rows,0,'\n'.join(tb)))
    return [] if err else out


def reachable(item, original, candidate, w):
    """Search for a common input prefix reaching the injected output state.

    A miss is inconclusive. Require defined native outputs on both relevant edges,
    including the exact observed and expected values on the distinguishing edge.
    """
    sig = select.signature(item)
    inputs = sig.inputs[:-1]
    goal = w['inputs']['previous']
    last = {n:w['inputs'][n] for n,_ in inputs}
    rows = []
    for default in (0, 1, -1, goal):
        row = {n:default % (1<<b) for n,b in inputs}
        rows.extend([row, last])
        for n,b in inputs:
            for v in (0, 1, goal):
                rows.extend([row | {n:v % (1<<b)}, last])
    a, b = [trace(sig,item,code,rows) for code in (original,candidate)]
    def ready(outputs):
        return all(type(x) is int for x in outputs.values()) and select.check.packed(sig,outputs)==goal
    for i in range(1, min(len(a),len(b)), 2):
        if ready(a[i-1]) and ready(b[i-1]) and a[i]==w['rtl'] and b[i]==w['spec']:
            return rows[:i+1]
    return []


def votes(key, ctrl, partner, w):
    """Probe all original Python programs from the winning round, once per source."""
    turn = ctrl['native']//pair.PAIRS
    root = base.CONTROL/'python'/key/f'turn_{turn}'
    distinct = {}
    def classify(output):
        if output is None:
            return 'abstain'
        return 'spec' if output==w['spec'] else 'rtl' if output==w['rtl'] else 'other'
    for j in range(pair.PAIRS):
        raw = pair.read(root/f'r{j}.json')['content']
        ref = pair.prompts.extract_python(raw)
        if not ref:
            continue
        digest = base.digest(ref)
        require(pair.read(root/str(j)/'check.json')['reference']==digest, 'Changed reference')
        if digest not in distinct:
            distinct[digest] = classify(replace(partner,reference=ref).observe(w))
    return dict(partner=classify(partner.observe(w)), votes=list(distinct.values()))


def inspect(key, item, ctrl, row, archives):
    original = next((h for h in row['history'] if h['digest']==row['baseline']), {})
    if original.get('status')!='counterexample':
        return None
    require(row['gate']=='proved', 'No agreed specification')
    evidence = pair.read(parent.evidence.ROOT/'checks'/(key+'.json'))
    spec = evidence['models'][0]
    kind = prior.recheck(key,item,row,ctrl,original,prior.alternatives(row))
    w = original['witness']
    pool = programs(key,item,ctrl,archives)
    native = pool[row['baseline']][2]
    partner = select.old.partners.partner(key,item,ctrl)
    voted = votes(key,ctrl,partner,w)
    entries = []
    for d,(source,slot,code) in pool.items():
        if d==row['baseline']:
            continue
        if source=='pool':
            h = next(e for e in row['history'] if e['digest']==d)
        else:
            with tempfile.TemporaryDirectory() as tmp:
                h = select.verify_candidate(Path(tmp)/'test',key,item,code,spec,len(entries))
        e = dict(source=source, slot=slot, digest=d, status=h['status'])
        entries.append(e)
        if h['status']!='proved':
            continue
        replay = select.old.reproduce(item,code,w,spec)
        e.update(replayed=replay, certificate=h['certificate'], method=h['method'],
                 after=partner.agreement(code), prefix=None, **voted)
        if kind=='step' and replay:
            prefix = reachable(item,native,code,w)
            e.update(prefix=len(prefix))
            if prefix:
                e.update(votes(key,ctrl,partner,dict(w, rows=prefix)))
    return dict(witness=kind, law=row['law'], before=partner.original, baseline=row['baseline'],
                inherited=row['previous'], candidates=entries, **voted,
                covered=select.disputed(evidence['independent'],spec,w))


def config():
    return dict(**prior.pinned(), archives=SOURCES, study=pair.sha(Path(__file__)),
                control=pair.sha(base.CONTROL/'sealed.json'))


def run(replay,workers):
    cfg = config()
    archives = sources()
    digest,data,ctrl,rows = parent.validated()
    require(digest==prior.FROZEN and len(rows)==297,'Changed tasks')
    def one(k):
        try:
            result = inspect(k,data[k],ctrl[k],rows[k],archives)
        except Exception:
            print('Verification failed',k,flush=True)
            raise
        if result:
            print('Checked',k,len(result['candidates']),flush=True)
        return result
    with ThreadPoolExecutor(workers) as pool:
        results = {k:r for k,r in zip(sorted(rows),pool.map(one,sorted(rows)),strict=True) if r}
    obj = dict(config=cfg,tasks=results)
    require(config()==cfg and sources()==archives, 'Source drift')
    if replay:
        require(pair.read(OUT/'evidence.json')==obj,'Evidence changed on replay')
        pair.seal(OUT/'audited.json',dict(evidence=pair.sha(OUT/'evidence.json')))
    else:
        pair.seal(OUT/'evidence.json',obj)
    print('Verified',len(results),'refutations,',sum(len(t['candidates']) for t in results.values()),
          'distinct alternatives')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replay',action='store_true')
    parser.add_argument('--workers',type=int,default=16)
    args = parser.parse_args()
    os.umask(0o077)
    OUT.mkdir(parents=True,exist_ok=True)
    with parent.readings.locked(True):
        run(args.replay,args.workers)
