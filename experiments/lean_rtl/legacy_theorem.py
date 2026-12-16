"""Direct finite-domain checks on the paired agent's original Nat/List step.

A full domain covers all data bits in one combinational evaluation or two
consecutive cycles after the *fixed* warmup. A bounded domain covers only the
listed words, even if the Lean theorem succeeds. Both use Lean native_decide.
The theorem compares Lean outputs, not RTL, hidden states or natural language.
"""
from pathlib import Path
import re
import subprocess
import tempfile

import isolated
import lean_reference as legacy
import mate_sim as sim
import proof_kernel as kernel
import proof_temporal as temporal

LIMIT_BITS = 10


def _domain(sig):
    kernel._width(sig.inputs, sig.outputs)
    if sig.offset not in (0, 4) or len(sig.rows) <= sig.offset:
        raise ValueError('Expected combinational inputs or a four-cycle warmup')
    temporal._validate(sig, sig.rows[:sig.offset+1])
    fixed = {}
    if sig.offset:
        for name, _ in sig.inputs:
            if not sim.cv.is_reset(name):
                continue
            value = sig.rows[sig.offset][name]
            if (value not in (0, 1) or sig.rows[3][name] != value or
                    any(r[name] != 1-value for r in sig.rows[:3]) or
                    any(r[name] != value for r in sig.rows[sig.offset:])):
                raise ValueError('Inconsistent reset waveform')
            fixed[name] = value
    lanes = []
    widths = []
    bits = 0
    for _ in range(temporal.HORIZON if sig.offset else 1):
        row = {}
        for name, width in sig.inputs:
            if name in fixed:
                row[name] = (None, fixed[name])
            else:
                row[name] = (bits, (1 << width)-1)
                widths.append(width)
                bits += width
        lanes.append(row)
    return bits, lanes, _words(widths)


def _words(widths):
    """Low bits first, port order within each cycle, earlier cycles first.

    Prioritize endpoints, alternating bits, per-port boundaries, then a sweep
    of low, middle and high eight-bit slices. Deduplicate and fill any remaining
    slots with an odd-stride walk, a permutation modulo the word width.
    """
    bits = sum(widths)
    mask = (1 << bits) - 1
    count = 1 << min(bits, LIMIT_BITS)
    if bits == 0:
        return [0]

    def candidates():
        yield 0
        yield mask
        yield 1
        yield mask-1
        yield 1 << (bits-1)
        yield mask >> 1
        yield mask // 3
        yield mask ^ (mask // 3)
        shift = 0
        for width in widths:
            for v in ((1 << width)-1, 1 << (width-1), (1 << (width-1))-1, 1):
                yield v << shift
                yield mask ^ (v << shift)
            shift += width
        span = max(0, bits-8)
        for x in range(1 << min(8, bits)):
            for start in (0, span//2, span):
                yield x << start
        stride = (mask * 0x9e3779b97f4a7c15 >> 64) | 1
        i = 0
        while True:
            yield (i*stride) & mask
            i += 1

    result = {}
    for value in candidates():
        result[value] = None
        if len(result) == count:
            return list(result)


def _case(lanes, word):
    return [{name: mask if offset is None else (word >> offset) & mask
             for name, (offset, mask) in row.items()} for row in lanes]


def domain_rows(sig):
    """Return the exact theorem domain, one list of post-warmup input rows per index."""
    _,lanes,words = _domain(sig)
    return [_case(lanes, w) for w in words]


# Keep the original single definition accepted by lean_reference, disallowing
# extra commands, attributes, custom proofs and compiler control constructs.
_EXTRA = re.compile(
    r'\b(?:by|where|native_decide|decide_cbv|lemma|example|abbrev|deriving|variable|'
    r'variables|universe|universes|end|notation|infix|infixl|infixr|prefix|postfix|'
    r'scoped|local|declare_syntax_cat|syntax_rules|macro_rules|elab_rules|'
    r'initialize|register_option|run_tac|private|protected|public|theorem|'
    r'mutual|termination_by|decreasing_by|implemented_by|extern|builtin_initialize|'
    r'axioms|unsafeCast|cast|panic|unreachable|sorryAx|False|nomatch|set_option|'
    r'verified|legacyTrace|formalTrace|legacyWords|formalStep)\b')


def _old_definition(code, sig):
    if not isinstance(code, str) or len(code) > 40000:
        raise ValueError('Expected a standalone def step')
    combined = legacy._source(code, sig.inputs)
    if combined is None:
        raise ValueError('Expected a standalone def step')
    source = combined.rsplit('\ndef main : IO Unit := do', 1)[0]
    body = source[len(legacy._PRELUDE):].strip()
    if _EXTRA.search(body) or any(line and not line[0].isspace()
                                 for line in body.splitlines()[1:]):
        raise ValueError('Unsupported declaration or unindented body')
    return source


def _source(sig, code, spec, lanes, words):
    size = len(words)
    width = sum(w for _,w in sig.outputs)
    nat_args = legacy._args(sig.inputs)
    formal = (temporal._definition('formalStep', sig, spec) if sig.offset else
              kernel._definition('formalStep', sig.inputs, sig.outputs, spec))
    source = (kernel._PRE + 'set_option maxRecDepth 4096\nset_option maxHeartbeats 4000000\n'
              + _old_definition(code, sig) + '\n#print axioms step\n' + formal
              + 'def legacyWords : Array Nat := #[' + ','.join(map(str,words)) + ']\n')
    rows = [{n: str(row[n]) for n,_ in sig.inputs} for row in sig.rows[:sig.offset]]
    for lane in lanes:
        rows.append({n: str(m) if s is None else f'((word >>> {s}) &&& {m})'
                     for n,(s,m) in lane.items()})
    for old in (True, False):
        name = 'legacyTrace' if old else 'formalTrace'
        source += f'def {name} (idx : Fin {size}) : List (List Nat) :=\n'
        source += '  let word := legacyWords[idx.val]!\n'
        state = '[]' if old else f'0#{temporal.STATE_BITS}'
        visible = []
        for j,row in enumerate(rows):
            if old:
                args = ''.join(f' ({arg} := {row[n]})'
                               for arg,(n,_) in zip(nat_args,sig.inputs))
                source += f'  let y{j} : List Nat × List Nat := step {state}{args}\n'
                state = f'y{j}.1'
                outputs = f'y{j}.2'
            else:
                args = ''.join(f' (BitVec.ofNat {w} {row[n]})' for n,w in sig.inputs)
                prefix = ' '+state if sig.offset else ''
                source += f'  let y{j} := formalStep{prefix}{args}\n'
                state = f"(BitVec.extractLsb' {width} {temporal.STATE_BITS} y{j})"
                values = []
                offset = width
                for _,w in sig.outputs:
                    offset -= w
                    values.append(f"(BitVec.extractLsb' {offset} {w} y{j}).toNat")
                outputs = '['+', '.join(values)+']'
            if j >= sig.offset:
                visible.append(outputs)
        source += '  [' + ', '.join(visible) + ']\n'
    return source + f"""
def firstDifference : Option Nat :=
  (List.range {size}).find? (fun j =>
    let i : Fin {size} := ⟨j % {size}, Nat.mod_lt _ (by decide)⟩
    decide (legacyTrace i ≠ formalTrace i))
#eval IO.println ("WITNESS " ++ toString firstDifference)
theorem verified : ∀ i : Fin {size}, legacyTrace i = formalTrace i := by native_decide
#print axioms verified
"""


def _check(source):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path/'Compare.lean').write_text(source)
        proc = isolated.run([kernel._binary(), '-s65536', 'Compare.lean'], cwd=path, timeout=25)
    log = proc.stdout.decode(errors='replace').strip()
    err = proc.stderr.decode(errors='replace').strip()
    if re.search(r'no space left|cannot allocate memory|failed to create thread|'
                 r'error while loading|disk quota exceeded', log+' '+err, re.I):
        raise RuntimeError('Lean environment failed during finite proof')
    return proc.returncode,log,err


def _axioms(name, line, native=False):
    if line == f"'{name}' does not depend on any axioms":
        return not native
    match = re.fullmatch(rf"'{name}' depends on axioms: \[([^\]]+)\]", line)
    if not match:
        return False
    axioms = {a.strip() for a in match[1].split(',')}
    extra = axioms - {'propext','Classical.choice','Quot.sound'}
    if not native:
        return not extra
    return len(extra) == 1 and bool(re.fullmatch(
        r'verified\._native\.native_decide\.ax_[0-9_]+', next(iter(extra))))


def _replay(sig, code, spec, rows):
    trace = sig.rows[:sig.offset]+rows
    a,ea = legacy.simulate(code, sig.inputs, sig.outputs, trace)
    if sig.offset:
        b,eb = temporal.evaluate(sig,spec,trace)
    else:
        b,eb = kernel.evaluate(sig.inputs,sig.outputs,spec,trace)
    if ea or eb or a is None or b is None:
        return None
    left,right = a[sig.offset:],b[sig.offset:]
    if left == right or len(left)!=len(rows) or len(right)!=len(rows):
        return None
    return left,right


def decide(sig, code, spec, *, sequential=None):
    """Check the supplied reference directly on every index of domain_rows(sig)."""
    bits,lanes,words = _domain(sig)
    size = len(words)
    result = dict(status='unknown',domain='full' if bits<=LIMIT_BITS else 'bounded',
                  bits=bits,size=size,rows=None,reference=None,contract=None,detail='')
    if not isinstance(spec,str) or not spec.strip():
        return dict(result,detail='Missing contract')
    if sequential is not None and bool(sequential)!=bool(sig.offset):
        return dict(result,detail='Inconsistent timing mode')
    try:
        source = _source(sig,code,spec,lanes,words)
        rc,log,err = _check(source)
    except ValueError as exc:
        return dict(result,detail=str(exc))
    except subprocess.TimeoutExpired:
        return dict(result,detail='Proof timed out')
    lines = log.splitlines()
    if err or not lines or not _axioms('step',lines[0]):
        return dict(result,detail=kernel._diagnostic(err or log or 'Missing step check'))
    if (rc==0 and len(lines)==3 and lines[1]=='WITNESS none'
            and _axioms('verified',lines[2],native=True)):
        return dict(result,status='proved',detail='Lean native_decide')
    witness = re.fullmatch(r'WITNESS \(some (\d+)\)', lines[1]) if len(lines)>1 else None
    if (rc!=1 or not witness or 'Tactic `native_decide` evaluated that the proposition' not in log
            or 'is false' not in log or 'warning:' in log or int(witness[1])>=size):
        return dict(result,detail=kernel._diagnostic(log))
    rows = _case(lanes,words[int(witness[1])])
    replay = _replay(sig,code,spec,rows)
    if replay is None:
        return dict(result,detail='Counterexample did not reproduce')
    left,right = replay
    return dict(result,status='counterexample',rows=rows,reference=left,contract=right,
                detail='Concrete disagreement reproduced')
