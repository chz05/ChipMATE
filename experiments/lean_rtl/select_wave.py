"""Finite public waveform obligations for a single rising-edge, visible register bank."""
from pathlib import Path
import re
import subprocess

import dual_agent as dual
import dual_checks as check
import tri_import


def _require(value):
    if not value:
        raise ValueError('Unsupported waveform')


def _steps(item,sig):
    """Skip only the unknown prefix. Read D inputs immediately before each edge."""
    q = item['question']
    _require(sig.clock and not re.search(r'asynchronous|falling edge|negative edge|negedge',q,re.I))
    _require(not any(check.sim.rtlflow.CLOCK.fullmatch(n) for n,_ in sig.inputs[:-1]))
    lines = [s.split() for s in q.splitlines()]
    headers = [i for i,r in enumerate(lines) if r and r[0].lower()=='time' and sig.clock in r]
    _require(len(headers)==1)
    names = lines[headers[0]][1:]
    widths = dict(sig.inputs[:-1]+sig.outputs+[(sig.clock,1)])
    _require(len(names)==len(widths) and set(names)==set(widths))
    indices = [i for i,r in enumerate(lines) if r and re.fullmatch(r'\d+ns',r[0])]
    _require(2<=len(indices)<=100 and indices==list(range(headers[0]+1,indices[-1]+1)))
    start = None
    prev_time = -1
    steps = []
    for i in indices:
        tick = int(lines[i][0][:-2])
        _require(tick>prev_time)
        prev_time = tick
        rec = dict(zip(names,lines[i][1:],strict=True))
        _require(rec[sig.clock] in ('0','1'))
        _require(all(v.lower()=='x' or (re.fullmatch('[0-9]',v) and int(v).bit_length()<=widths[n])
                     for n,v in rec.items()))
        if any(v.lower()=='x' for v in rec.values()):
            _require(start is None and any(rec[n].lower()=='x' for n,_ in sig.outputs))
            continue
        row = {n:int(v) for n,v in rec.items()}
        if start is not None:
            y = check.packed(sig,row)
            old = check.packed(sig,start)
            if start[sig.clock]==0 and row[sig.clock]==1:
                inputs = {n:start[n] for n,_ in sig.inputs[:-1]}
                steps.append((dict(inputs, previous=old),y))
            else:
                _require(y==old)
        start = row
    _require(steps and any(y!=r['previous'] for r,y in steps))
    # Ambiguity due to hidden state or sampling phase invalidates the property.
    observed = {}
    for r,y in steps:
        _require(observed.setdefault(tuple(r.values()),y)==y)
    return steps


def certify(folder,item,code):
    """Prove every displayed step, or prove a mismatch and replay it on native RTL."""
    if not re.search(r'\btime\s+\w+[^\n]*\n\s*\d+ns\b',item.get('question',''),re.I):
        return 'unknown'
    try:
        sig = check.interface(item)
        steps = _steps(item,sig)
        folder=Path(folder)
        record=tri_import.translate(folder,sig,code)
        _require(record['status']=='imported' and record['route'].endswith('_step'))
        circuit=(folder/'Circuit.lean').read_text()
        rows=[r for r,_ in steps]
        native,err=check.simulate(sig,code,rows)
        _require(not err and native==check.values(sig,circuit.split(':=',1)[1].strip(),rows))
        expected=[y for _,y in steps]
        passed=[check.packed(sig,r) for r in native]==expected
        width=sum(w for _,w in sig.outputs)
        terms=['circuit'+''.join(f' {r[n]}#{w}' for n,w in sig.inputs) for r in rows]
        values=[f'{y}#{width}' for y in expected]
        relation='=' if passed else '≠'
        source=(check.lean._PRE+circuit+'\ntheorem verified :\n  ['+',\n   '.join(terms)+
                f'] {relation} ['+', '.join(values)+'] := by\n  decide +kernel\n#print axioms verified\n')
        ok,_=check.check_lean(source)
        _require(ok)
        check.put(folder/'Proof.lean',source)
        return 'proved' if passed else 'refuted'
    except (TypeError,ValueError,KeyError,subprocess.TimeoutExpired):
        return 'unknown'
