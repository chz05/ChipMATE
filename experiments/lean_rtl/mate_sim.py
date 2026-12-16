"""Shared ChipMATE stimulus and execution adapter for the two reference languages."""
from dataclasses import dataclass
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import isolated
import rtlflow

sys.path.insert(0, str(rtlflow.ROOT.parents[1]))
from chipmate import cross_verify as cv

NUM_TESTS = 1000
SAFE_TASKS = {'signed','unsigned','clog2','bits','size','high','low','left','right',
              'countones','countbits','onehot','onehot0','isunknown','rtoi','itor',
              'ceil','floor','sqrt','pow','ln','log2','dimensions','increment'}


def prepare_dut(code, top):
    """Allow ordinary RTL only. Exclude file access, testbench control and dependencies."""
    if not code or len(code)>64000:
        return ''
    # Keep line boundaries and strip comments before locating module declarations.
    clean = re.sub(r'//[^\n]*|/\*[\s\S]*?\*/', ' ', code).strip()
    clean = re.sub(r'(?m)^\s*`(?:timescale\s+\d+\s*\w+\s*/\s*\d+\s*\w+|default_nettype\s+(?:wire|none))\s*$', '', clean).strip()
    if (not clean.isascii() or '`' in clean or '\\' in clean or '\x00' in clean or
            re.search(r'\b(?:import|export|bind|program|config|RefModule|stim_tb)\b',clean) or
            re.search(r'\$(?!\w)',clean) or set(re.findall(r'\$(\w+)',clean))-SAFE_TASKS):
        return ''
    modules = re.findall(r'\bmodule\s+(\w+)', clean)
    if not modules:
        return ''
    return clean if top in modules else cv.normalize_module_name(clean, top)


@dataclass
class Signals:
    top: str
    inputs: list
    outputs: list
    rows: list
    offset: int
    tb: str


def stimuli(header, seed, count=NUM_TESTS):
    io = rtlflow.interface(header)
    if any(p.array or p.kind not in ('in','out') for p in io['inputs']+io['outputs']):
        raise ValueError('Unsupported interface')
    inputs = [(p.name,p.width) for p in io['inputs']]
    outputs = [(p.name,p.width) for p in io['outputs']]
    clk = io['clock']
    resets = [(n,w,cv.is_active_low(n)) for n,w in inputs if cv.is_reset(n)]
    vectors = cv.gen_stimuli(inputs,count,seed)
    active = {n:int(not low) for n,_,low in resets}
    inactive = {n:1-x for n,x in active.items()}
    zero = dict.fromkeys((k for k,_ in inputs),0)
    warm = [(zero | active) for _ in range(3)]+[zero | inactive] if clk else []
    rows = warm + [inactive | vec for vec in vectors]
    if any(set(row)!=zero.keys() for row in rows):
        raise ValueError('Incomplete input vector')
    # ChipMATE's generator hardcodes the input name clk. Temporarily mask an
    # output of that name so it can coexist with a differently named input.
    alias = 'mate_output_clk_'
    if alias in dict(inputs+outputs):
        raise ValueError('Reserved harness alias')
    wires = [(alias if n=='clk' else n,w) for n,w in outputs]
    bench = cv.build_stim_testbench(inputs+([('clk',1)] if clk else []),
                                    wires,vectors,bool(clk),resets)
    if clk:
        bench = re.sub(r'\bclk\b',clk.name,bench)
    bench = bench.replace(alias,'clk').replace('TopModule dut (',io['top']+' dut (')
    return Signals(io['top'],inputs,outputs,rows,len(warm),bench)


def diagnostic(proc):
    text = proc.stderr.decode(errors='replace') or proc.stdout.decode(errors='replace')
    if re.search('no space left|cannot allocate memory|opening temporary file|disk quota exceeded|'
                 'resource temporarily unavailable|error while loading shared libraries',text,re.I):
        raise OSError(text[:200])
    return text[-1400:].strip() or f'Process exited with code {proc.returncode}'


def verilog(code, signals):
    if not code:
        return None,'Expected a complete standalone RTL module without testbench commands.'
    try:
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp)
            (work/'dut.sv').write_text(code)
            (work/'tb.sv').write_text(signals.tb)
            for cmd in (['iverilog','-g2012','-s','stim_tb','-o','dut.vvp','dut.sv','tb.sv'],
                        ['vvp','-n','dut.vvp']):
                proc=isolated.run(cmd,cwd=work,timeout=30)
                if proc.returncode:
                    return None,diagnostic(proc)
            rows=[]
            for line in proc.stdout.decode(errors='replace').splitlines():
                if not line.startswith(f'TEST_{len(rows)} '):
                    continue
                fields=dict(v.split('=',1) for v in line.split()[1:] if '=' in v)
                rows.append({name:int(v) if (v:=fields.get(name,'' )).isdigit() else None
                             for name,_ in signals.outputs})
            if len(rows)!=len(signals.rows)-signals.offset:
                return None,'Incomplete RTL output on the generated inputs.'
            return rows,None
    except subprocess.TimeoutExpired:
        return None,'Verilog timed out.'


PY_DRIVER = """import json, sys
rows, names, offset = json.load(sys.stdin)
env = {}
exec(open('ref.py').read(),env)
model = env['TopModule']()
for i, row in enumerate(rows):
    y = model.eval(row)
    if i >= offset:
        if not isinstance(y,dict):
            raise ValueError('eval must return a dictionary')
        print('RESULT',json.dumps({n: int(y[n]) if y.get(n) is not None else None for n in names}))
"""


def python(code, signals):
    if not code:
        return None,'No Python class was extracted.'
    try:
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp)
            (work/'ref.py').write_text(code)
            (work/'driver.py').write_text(PY_DRIVER)
            data=json.dumps([signals.rows,[n for n,_ in signals.outputs],signals.offset]).encode()
            proc=isolated.run(['python3','-I','-B','driver.py'],cwd=work,timeout=30,input=data)
            if proc.returncode:
                return None, diagnostic(proc)
            rows=[json.loads(x[7:]) for x in proc.stdout.splitlines() if x.startswith(b'RESULT ')]
            if (len(rows)!=len(signals.rows)-signals.offset or
                    any(not isinstance(row,dict) or not all(type(v) is int or v is None
                                                           for v in row.values()) for row in rows)):
                return None,'Malformed Python output'
            return rows,None
    except subprocess.TimeoutExpired:
        return None,'Python timed out.'
    except (ValueError,RecursionError):
        return None,'Invalid Python output.'


def compare(signals, sim_v, sim_r):
    vs, sv_error = sim_v
    rs, py_error = sim_r
    result=dict(match_rate=0.,sv_error=sv_error,py_error=py_error,mismatches=[],
                num_tests=len(signals.rows)-signals.offset)
    if sv_error or py_error:
        return result
    assert len(vs)==len(rs)==result['num_tests']
    total=len(vs)*len(signals.outputs)
    misses=0
    for i,(a,b) in enumerate(zip(vs,rs)):
        for name,_ in signals.outputs:
            x,y=a.get(name),b.get(name)
            if x is not None and x==y:
                continue
            misses+=1
            if len(result['mismatches'])<5:
                result['mismatches'].append(dict(test=i,signal=name,verilog=x,python=y,
                                                inputs=signals.rows[i+signals.offset]))
    result.update(total_checks=total,mismatched=misses,match_rate=1-misses/total)
    return result
