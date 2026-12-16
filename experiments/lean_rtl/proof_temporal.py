"""Two-cycle output equivalence for isolated Lean BitVec transition functions.

Both machines start with zero hidden state, see the same fixed warmup and then
two symbolic data cycles with resets inactive. Only the two visible output
words enter the theorem. No claim is made about RTL or later cycles.
"""
from pathlib import Path
import re
import subprocess
import tempfile

import isolated
import mate_sim as sim
import proof_kernel as kernel

STATE_BITS = 1024
HORIZON = 2


def _definition(name, sig, body):
    width = kernel._width(sig.inputs, sig.outputs)
    if any(n == 'state' for n, _ in sig.inputs):
        raise ValueError('Input port conflicts with reserved p_state')
    args = [('state', STATE_BITS), *sig.inputs]
    params = ''.join(f' (p_{n} : BitVec {w})' for n, w in args)
    return (f'def {name}{params} : BitVec {STATE_BITS + width} :=\n'
            + kernel._body(args, body) + '\n')


def _validate(sig, rows):
    for row in rows:
        if (set(row) != dict(sig.inputs).keys() or
                any(type(row[k]) is not int or row[k] < 0 or row[k].bit_length() > w
                    for k, w in sig.inputs)):
            raise ValueError('Input row does not match declared ports')


def evaluate(sig, body, rows):
    """Start with state zero, applying one transition per row including any warmup."""
    try:
        source = kernel._PRE + _definition('implementation', sig, body)
    except ValueError as e:
        return None, str(e)
    _validate(sig, rows)
    width = kernel._width(sig.inputs, sig.outputs)
    args = ''.join(f' (BitVec.ofNat {w} row[{i}]!)' for i, (_, w) in enumerate(sig.inputs))
    source += f"""
def main : IO Unit := do
  let fin ← IO.getStdin
  let mut state := 0#{STATE_BITS}
  repeat
    let line ← fin.getLine
    if line.isEmpty then break
    let row := (line.trimAscii.toString.splitOn " ").filterMap String.toNat?
    let y := implementation state{args}
    state := BitVec.extractLsb' {width} {STATE_BITS} y
    IO.println ("RESULT " ++ toString (BitVec.extractLsb' 0 {width} y).toNat)
"""
    data = ''.join(' '.join(str(row[n]) for n, _ in sig.inputs) + '\n' for row in rows)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path/'Eval.lean').write_text(source)
        try:
            proc = isolated.run([kernel._binary(), '-s65536', '--run', 'Eval.lean'],
                                cwd=path, timeout=25, input=data.encode())
        except subprocess.TimeoutExpired:
            return None, 'Lean evaluation timed out'
    log = proc.stdout.decode(errors='replace')
    if proc.returncode or proc.stderr:
        detail = kernel._diagnostic(log + proc.stderr.decode(errors='replace'))
        if re.search(r'failed to create thread|no space left|cannot allocate memory|error while loading',
                     detail, re.I):
            raise RuntimeError(detail)
        return None, detail or 'Lean evaluation failed'
    outputs = []
    for line in log.splitlines():
        if not re.fullmatch(r'RESULT [0-9]+', line):
            return None, kernel._diagnostic(line) or 'Unexpected Lean output'
        value = int(line[7:])
        row = {}
        for name, w in reversed(sig.outputs):
            row[name] = value & ((1 << w) - 1)
            value >>= w
        outputs.append(row)
    if len(outputs) != len(rows):
        return None, 'Missing Lean output'
    return outputs, None


def _source(sig, body, spec):
    start = (kernel._PRE + _definition('implementation', sig, body)
             + _definition('specification', sig, spec))
    if sig.offset != 4 or len(sig.rows) <= sig.offset:
        raise ValueError('Expected a four-cycle warmup and at least one data cycle')
    _validate(sig, sig.rows[:sig.offset + 1])
    width = kernel._width(sig.inputs, sig.outputs)
    args = [' '.join(f'{row[k]}#{w}' for k, w in sig.inputs)
            for row in sig.rows[:sig.offset]]
    variables = {}
    for t in range(HORIZON):
        names = []
        for i, (k, w) in enumerate(sig.inputs):
            if sim.cv.is_reset(k):
                value = sig.rows[sig.offset][k]
                if (value not in (0,1) or sig.rows[3][k]!=value or
                        any(row[k]!=1-value for row in sig.rows[:3]) or
                        any(row[k]!=value for row in sig.rows[sig.offset:])):
                    raise ValueError('Expected deasserted reset during data cycles')
                names.append(f'{value}#{w}')
            else:
                symbol = f'x{t}_{i}'
                variables[symbol] = (t, k, w)
                names.append(symbol)
        args.append(' '.join(names))
    params = ''.join(f' ({name} : BitVec {w})' for name, (_, _, w) in variables.items())
    names = ''.join(' ' + name for name in variables)
    for fn in ('implementation', 'specification'):
        start += f'def trace_{fn}{params} : BitVec {HORIZON * width} :=\n'
        state = f'0#{STATE_BITS}'
        observations = []
        for i, arg in enumerate(args):
            start += f'  let y{i} := {fn} {state} {arg}\n'
            state = f"(BitVec.extractLsb' {width} {STATE_BITS} y{i})"
            if i >= sig.offset:
                observations.append(f"(BitVec.extractLsb' 0 {width} y{i})")
        start += '  ' + ' ++ '.join(observations) + '\n'
    return start + f"""
theorem verified{params} : trace_implementation{names} = trace_specification{names} := by
  unfold trace_implementation trace_specification implementation specification
  bv_decide
#print axioms verified
""", variables


def _unknown(text):
    return dict(status='unknown', rows=None, detail=kernel._diagnostic(text))


def prove(sig, body, spec):
    """Compare both observable data cycles for all assignments to the non-reset inputs."""
    try:
        source, symbols = _source(sig, body, spec)
    except ValueError as e:
        return _unknown(str(e))
    try:
        rc, text = kernel._check(source)
    except subprocess.TimeoutExpired:
        return _unknown('Lean proof timed out')
    if rc == 0 and kernel._trusted(text):
        return dict(status='proved', rows=None, detail='Lean bv_decide on two data cycles')
    if 'The prover found a counterexample' not in text:
        return _unknown(text or 'Lean proof failed')
    # An unmentioned input is immaterial to the solver. Try zero and insist on
    # concrete disagreement after executing each machine from its own initial state.
    rows = [{k: sig.rows[sig.offset][k] if sim.cv.is_reset(k) else 0
             for k, _ in sig.inputs} for _ in range(HORIZON)]
    for name, val, width in re.findall(r'(?m)^\s*(x\d+_\d+)\s*=\s*(\d+)#(\d+)\s*$', text):
        if name not in symbols:
            return _unknown('Unknown counterexample variable')
        t, k, w = symbols[name]
        if str(w) != width or len(val) > 2600 or int(val).bit_length() > w:
            return _unknown('Invalid counterexample value')
        rows[t][k] = int(val)
    trace = sig.rows[:sig.offset] + rows
    a, err = evaluate(sig, body, trace)
    if err:
        return _unknown(err)
    b, err = evaluate(sig, spec, trace)
    if err:
        return _unknown(err)
    for i in range(HORIZON):
        if a[sig.offset + i] != b[sig.offset + i]:
            return dict(status='counterexample', rows=rows, detail=f'First difference at data cycle {i+1}')
    return _unknown('Solver result did not reproduce an observable disagreement')
