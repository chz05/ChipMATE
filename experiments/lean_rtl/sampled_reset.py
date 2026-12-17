"""Additional evidence for visible registers with a public asynchronous reset.

The trace theorem compares sampled rising edges. The assertion event is
checked separately. No continuous-time behavior or release timing is inferred.
This module has no access to benchmark scores and never selects a design.
"""
from pathlib import Path
import re
import subprocess
import tempfile
from textwrap import dedent, indent

import dual_checks as check
import examples_import
import examples_proof as proof
import examples_replay
import proof_kernel as lean
import select_import
import select_reset


def _lift(sig, spec, width):
    prefix = f'def spec{check.binders(sig)} : BitVec {width} :=\n'
    if not isinstance(spec, str) or not spec.startswith(prefix):
        raise check.Invalid('Wrong specification interface')
    # select_spec stores _definition's canonical result. Round-trip generated
    # local names before ever including the original bytes in a Lean file.
    body = dedent(spec[len(prefix):]).strip('\n')
    raw = re.sub(r'\blocal_(?=[A-Za-z_])', '', body)
    if lean._definition('spec', sig.inputs, sig.outputs, raw) != spec:
        raise check.Invalid('Noncanonical specification')
    update = re.sub(r'\bp_previous\b', 'p_state', body)
    packed = 'let sampledNext := (\n' + indent(update, '  ') + '\n)\nsampledNext ++ sampledNext'
    return dict(bits=width, body=packed, visible=True)


def _bridge(sig, circuit, spec, lifted, reset, value):
    """Tie the wrapper to the exact original spec and prove the reset values."""
    inputs, width = sig.inputs[:-1], lifted['bits']
    defs = (lean._PRE + spec + proof._definition('wrapped', inputs, width, lifted)
            + proof._definition('imported', inputs, width, circuit))
    args = check.arguments(sig)
    asserted = ''.join(f' {reset[1]}#1' if n == reset[0] else f' p_{n}' for n, _ in sig.inputs)
    return defs + f"""
theorem verified{check.binders(sig)} :
    wrapped{args} = (spec{args} ++ spec{args}) ∧
    BitVec.extractLsb' 0 {width} (imported{args}) =
      BitVec.extractLsb' {width} {width} (imported{args}) ∧
    spec{asserted} = {value}#{width} ∧
    imported{asserted} = ({value}#{width} ++ {value}#{width}) := by
  refine ⟨rfl, ?_, ?_, ?_⟩
  · unfold imported
    bv_decide
  · unfold spec
    bv_decide
  · unfold imported
    bv_decide
#print axioms verified
"""


def _run(work, item, code, spec):
    sig = select_import.signature(item)
    law = select_reset.async_law(item)
    if not sig.clock or not law or set(law['outputs']) != set(dict(sig.outputs)):
        return dict(status='unsupported', reason='incomplete_public_async_reset')
    width = lean._width(sig.inputs, sig.outputs)
    reset = [law['reset'], law['active']]
    value = check.packed(sig, law['outputs'])
    circuit = examples_import.translate(item, code)
    if (not circuit['visible'] or circuit['bits'] != width
            or circuit['reset'] != [*reset, value]):
        return dict(status='unsupported', reason='state_or_reset_mismatch')
    lifted = _lift(sig, spec, width)
    bridge = _bridge(sig, circuit, spec, lifted, reset, value)
    if not check.check_lean(bridge)[0]:
        return dict(status='unknown', reason='unverified_wrapper_or_reset')
    if select_reset.certify(work/'assertion', item, code, law) != 'proved':
        return dict(status='unknown', reason='unverified_async_assertion')
    check.put(work/'VisibleReset.lean', bridge)
    trace = examples_replay.replay(work, item, code, circuit, lifted, reset)
    if trace['status'] != 'matched':
        return trace
    result = proof.prove(work, sig.inputs[:-1], sig.outputs, circuit, lifted, reset)
    return dict(result, steps=trace['steps'])


def verify(folder, item, code, spec):
    """Check a proposed circuit in a fresh directory. No candidate may switch here."""
    with tempfile.TemporaryDirectory() as scratch:
        work = Path(scratch)
        try:
            result = _run(work, item, code, spec)
        except (ValueError, KeyError, TypeError, IndexError, OverflowError):
            result = dict(status='unsupported', reason='unsupported_rtl_or_specification')
        except subprocess.TimeoutExpired:
            result = dict(status='unknown', reason='timeout')
        if result['status'] in ('proved', 'bounded', 'counterexample'):
            for path in sorted(work.rglob('*')):
                if path.is_file():
                    target = Path(folder)/path.relative_to(work)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    check.put(target, path.read_text())
        return dict(result, diagnostic_only=True, scope='sampled_and_async_assertion')
