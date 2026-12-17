"""A mandatory Lean agreement check before exposing either specification to RTL.

The existing proof generators call the left function 'circuit' and the right
function 'spec'. Here these are readings A and B, both from the public task.
The executable probes can suggest a relation or a witness but never grant
approval. Only a checked theorem about the two readings can do that.
"""
from pathlib import Path
import re
import subprocess
from textwrap import dedent

import cegis_diagnose
import cegis_relation
import dual_checks as check
import enhanced_witness
import examples_proof as machines
import examples_replay as replay
import select_import


def _save(dest, source, witness=None):
    if witness is None:
        check.put(dest / 'Agreement.lean', source)
        return dict(status='proved')
    check.put(dest / 'Conflict.lean', source)
    return dict(status='conflict', witness=witness)


def _visible(dest, sig, a, b):
    # Round-trip both definitions through the restricted expression emitter.
    bodies = []
    for src in (a, b):
        body = re.sub(r'\blocal_([a-zA-Z_]\w*)', r'\1', dedent(src.split(':=', 1)[1]))
        if check.lean._definition('spec', sig.inputs, sig.outputs, body) != src:
            return dict(status='unknown')
        bodies.append(body)
    prefix = check.lean._PRE + a.replace('def spec ', 'def circuit ', 1) + b + '\n'
    intro = '  intros\n' if sig.inputs else ''
    tactic = '  rfl' if a == b else '  unfold circuit spec\n  bv_decide'
    source = prefix + check.goal(sig) + '\n' + intro + tactic + '\n#print axioms verified\n'
    ok, log = check.check_lean(source)
    if ok:
        return _save(dest, source)
    # A failed tactic alone has no evidentiary value. Check the proposed
    # assignment against each function and certify both packed values.
    proposal = enhanced_witness._assignment(sig, log)
    rows = [proposal] if proposal is not None else check.domain(sig)
    left, right = (check.values(sig, body, rows) for body in bodies)
    width = sum(w for _, w in sig.outputs)
    for row, x, y in zip(rows, left, right, strict=True):
        x, y = check.packed(sig, x), check.packed(sig, y)
        if x == y:
            continue
        args = ''.join(f' {row[n]}#{w}' for n, w in sig.inputs)
        source = prefix + f"""
theorem verified : circuit{args} = {x}#{width} ∧ spec{args} = {y}#{width} ∧
    {x}#{width} ≠ {y}#{width} := by decide +kernel
#print axioms verified
"""
        if check.check_lean(source)[0]:
            return _save(dest, source, dict(inputs=row, A=x, B=y))
        break
    return dict(status='unknown')


def _traces(inputs, reset):
    """Fixed probes include uninterrupted streams, pauses and repeated bursts."""
    pin, level = reset
    traces = replay._traces(inputs, reset)
    for period in (1, 2, 4, 8, 10, 16):
        for polarity in (0, 1):
            trace = []
            for t in range(33):
                high = polarity ^ int(t % period == 0)
                row = {n: ((1 << width) - 1 if high else 0) for n, width in inputs}
                row[pin] = level if t == 0 else 1 - level
                trace.append(row)
            traces.append(trace)
    return traces


def _state(dest, sig, a, b):
    args = sig.inputs[:-1]
    reset = a.get('reset')
    if not sig.clock or not machines._valid_reset(args, reset) or reset != b.get('reset'):
        return dict(status='reset_conflict')
    width = check.lean._width(args, sig.outputs)
    left = machines._definition('circuit', args, width, a)
    right = machines._definition('spec', args, width, b)
    cb, sb = a['bits'], b['bits']
    # Identity of the two full states is the cheapest candidate invariant.
    # The initialization subgoal quantifies over independent starting states.
    if cb == sb:
        identity = cegis_relation._source(sig, left, right, cb, sb, reset, [])
        if identity and identity.count('\n  True\n') == 1:
            source = identity.replace('\n  True\n', '\n  c = s\n')
            if check.check_lean(source)[0]:
                return _save(dest, source)

    prefix = check.lean._PRE + left + right
    traces = _traces(args, reset)
    values = replay._execute(prefix, sig, cb, sb, traces)
    it = iter(values)
    mask = (1 << width) - 1
    for trace in traces:
        for i in range(len(trace)):
            x, y = next(it)
            if (x ^ y) & mask:
                rows = trace[:i+1]
                source = replay._refutation(prefix, sig, cb, sb, rows, x & mask,
                                            y & mask, arbitrary=True)
                return _save(dest, source, dict(rows=rows, A=x & mask, B=y & mask))

    # Different internal state encodings are allowed. Establish deterministic
    # initialization before trying weaker state correspondence predicates.
    for label, model in [('A', a), ('B', b)]:
        if not machines.initialized(dest / label, args, sig.outputs, model, reset):
            return dict(status='unknown')
    if cb * sb <= 65536:
        for pairs in cegis_diagnose.relations(values, width, cb, sb):
            source = cegis_relation.prove(sig, left, right, cb, sb, reset, pairs)
            if source:
                return _save(dest, source)
    states = sorted({(x >> width, y >> width) for x, y in values})
    if len(states) <= 64:
        source = cegis_relation.prove(sig, left, right, cb, sb, reset, [], states=states)
        if source:
            return _save(dest, source)
    return dict(status='unknown')


def check_pair(dest: Path, item: dict, models: list) -> dict:
    """Prove equivalence or certify an actual conflict, never guess on timeout."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    if len(models) != 2 or any(m is None for m in models):
        return dict(status='missing')
    try:
        sig = select_import.signature(item)
        if all(isinstance(m, str) for m in models):
            return _visible(dest, sig, *models)
        if all(isinstance(m, dict) for m in models):
            return _state(dest, sig, *models)
    except (ValueError, TypeError, KeyError, IndexError, OverflowError, subprocess.TimeoutExpired):
        return dict(status='unknown')
    return dict(status='unknown')
