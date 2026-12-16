"""Bounded checks of a validated Sparkle body against numeric traces."""
import json
import os
from pathlib import Path
import re
import subprocess
import textwrap

import rtlflow as rtl


def _number(x, width):
    if type(x) is not int or x < 0 or x.bit_length() > width:
        raise ValueError('Expected an unsigned value fitting the port')
    return str(x)


def _source(body, io, cases):
    ports = io['inputs']
    width = sum(p.width for p in io['outputs'])
    inputs, targets = [], []
    for case in cases:
        rows, values = case['inputs'], case['expected']
        if not rows or len(rows) != len(values):
            raise ValueError('Trace length mismatch')
        vectors = []
        for row in rows:
            words = [_number(x, p.width) for x, p in zip(row, ports, strict=True)]
            vectors.append('#[' + ','.join(words) + ']')
        inputs.append('#[' + ','.join(vectors) + ']')
        targets.append('[' + ','.join('none' if x is None else 'some ' + _number(x, width)
                                      for x in values) + ']')
    args = ' '.join(f'(Signal.fromStream fun t => BitVec.ofNat {p.width} rows[t]![{i}]!)'
                    for i, p in enumerate(ports))
    return rtl.SPARKLE_PRELUDE + '\n' + io['signature'] + '\n' + textwrap.indent(body, '  ') + f'''

def probe (rows : Array (Array Nat)) : List Nat :=
  let output := leanCircuit (dom := defaultDomain) {args}
  (Signal.sample output rows.size).map (fun bits => bits.toNat)

def checkTraces (inputs : List (Array (Array Nat))) (expected : List (List (Option Nat))) : IO Unit := do
  let actual := inputs.map probe
  let ok := actual.length == expected.length && (actual.zip expected).all fun (ys, targets) =>
    ys.length == targets.length && (ys.zip targets).all fun (y, target) =>
      target.isNone || target == some y
  IO.println ("TRACE=" ++ toString actual)
  IO.println ("PASS=" ++ toString ok)

#eval checkTraces [{','.join(inputs)}] [{','.join(targets)}]
'''


def check(body: str, io: dict, cases: list, folder: Path) -> dict:
    """Require body_from output. Cycle zero observes the initial register values."""
    def unknown(reason):
        return dict(status='unknown', actual=[], reason=reason)

    source = _source(body, io, cases)
    if not any(x is not None for case in cases for x in case['expected']):
        return unknown('No asserted outputs')
    folder = folder.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'Properties.lean').write_text(source)
    lean, paths = rtl.toolchain('sparkle')
    # Signal.loop uses native memoization barriers. Load the pinned modules in dependency order.
    lib = Path(os.environ.get('SPARKLE', rtl.ROOT / 'sparkle')).resolve() / '.lake/build/lib/lean'
    modules = ('Data_BitPack', 'IR_Type', 'Core_Domain', 'Core_Signal')
    libs = [lib / f'sparkle_Sparkle_{name}.so' for name in modules]
    if not all(p.is_file() for p in libs):
        raise RuntimeError('Build the Sparkle Core.Signal shared libraries first')
    cmd = ['prlimit', '--cpu=45', '--as=17179869184', '--fsize=16777216', '--core=0', '--',
           lean, '-j2', *(f'--load-dynlib={p}' for p in libs), 'Properties.lean']
    env = dict(paths, HOME=str(folder), TMPDIR=str(folder), PATH='/usr/bin:/bin',
               LEAN_NUM_THREADS='2', LANG='C.UTF-8')
    log = folder / 'properties.log'
    try:
        with log.open('wb') as out:
            proc = subprocess.run(cmd, cwd=folder, env=env, stdout=out,
                                  stderr=subprocess.STDOUT, timeout=60)
    except subprocess.TimeoutExpired:
        return unknown('Lean simulation timed out')
    text = log.read_text(errors='replace')
    if re.search(r'no space left|out of memory|cannot allocate|failed to create thread|'
                 r'no such file|unknown module|undefined symbol|could not find native|'
                 r'cannot open shared object|missing data file|object file .* does not exist', text, re.I):
        raise RuntimeError(f'Lean simulation infrastructure error, inspect {log}')
    if proc.returncode or 'PANIC' in text:
        return unknown(f'Lean simulation error (exit {proc.returncode})')
    traces = re.findall(r'^TRACE=(.+)$', text, re.M)
    verdicts = re.findall(r'^PASS=(true|false)$', text, re.M)
    if len(traces) != 1 or len(verdicts) != 1:
        raise RuntimeError(f'Incomplete Lean simulation output in {log}')
    actual = json.loads(traces[0])
    if [len(trace) for trace in actual] != [len(c['inputs']) for c in cases]:
        raise RuntimeError('Incomplete Lean trace')
    ok = all(x is None or x == y for case, trace in zip(cases, actual)
             for x, y in zip(case['expected'], trace))
    if ok != (verdicts[0] == 'true'):
        raise RuntimeError('Lean and Python disagree on trace verdict')
    return dict(status='pass' if ok else 'fail', actual=actual,
                reason='' if ok else 'Packed output mismatch')
