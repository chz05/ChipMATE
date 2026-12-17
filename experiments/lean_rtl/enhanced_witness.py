"""Recover concrete Lean 4.36 solver assignments and independently verify them."""
from pathlib import Path
import re
import subprocess

import dual_checks as check
import proof_kernel
import select_verify


_HEADER = 'The prover found a counterexample, consider the following assignment:'
_PORT = re.compile(r'p_([A-Za-z_][A-Za-z0-9_]*)✝?\s*=\s*([0-9]{1,2500})#([0-9]{1,4})')


def _assignment(sig, log):
    """Accept one contiguous block of decimal BitVec values from bv_decide."""
    if not isinstance(log, str) or log.count(_HEADER) != 1:
        return None
    before, _, after = log.partition(_HEADER)
    if not re.fullmatch(r'(?:Proof\.lean:[0-9]+:[0-9]+: error: )?', before.rsplit('\n', 1)[-1]):
        return None
    lines = after.splitlines()
    if not lines or lines[0].strip():
        return None
    widths = dict(sig.inputs)
    assigned = {}
    if re.fullmatch(r"'verified' depends on axioms: \[[^\]]*\]", lines[-1]):
        lines.pop()
    for line in lines[1:]:
        match = _PORT.fullmatch(line.strip())
        if not match:
            return None
        name, value, width = match.groups()
        value, width = int(value), int(width)
        if name in assigned or widths.get(name) != width or value.bit_length() > width:
            return None
        assigned[name] = value
    if not assigned:
        return None
    # bv_decide can omit irrelevant inputs. A zero completion is merely a
    # proposed test point until both Lean functions and native RTL are replayed.
    return {name: assigned.get(name, 0) for name in widths}


def recover(folder, sig, code, circuit, spec, log):
    """Return a checked counterexample for the supplied frozen artifacts or None.

    The caller supplies the original, validated circuit/spec definitions and
    the corresponding TopModule. No Lean source is ever taken from the log.
    """
    row = _assignment(sig, log)
    if row is None:
        return None
    try:
        width = proof_kernel._width(sig.inputs, sig.outputs)
        outputs = {}
        for name, definition in [('circuit', circuit), ('spec', spec)]:
            prefix = f'def {name}{check.binders(sig)} : BitVec {width} :='
            if not isinstance(definition, str) or not definition.startswith(prefix):
                return None
            outputs[name] = check.values(sig, definition[len(prefix):], [row])[0]
        if outputs['circuit'] == outputs['spec']:
            return None
        witness = dict(inputs=row, rtl=outputs['circuit'], spec=outputs['spec'])
        source = select_verify.confirmed(sig, code, spec, witness)
    except (ValueError, subprocess.TimeoutExpired):
        return None
    if not source:
        return None
    path = Path(folder)
    path.mkdir(parents=True, exist_ok=True)
    check.put(path/'Refutation.lean', source)
    return witness
