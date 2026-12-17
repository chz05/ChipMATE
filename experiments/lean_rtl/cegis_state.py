"""Check a new native sequential design against an unchanged explicit Lean model.

All claims concern sampled rising edges with stable inputs and an asserted reset
on the first edge. A replayed trace can refute equality, never establish it.
"""
import subprocess

import dual_checks as check
import examples_import as importer
import examples_temporal as temporal
from examples_temporal import proof, replay
import select_import
import tri_vp
import upgrade_machine


_REJECT = (ValueError, KeyError, TypeError, IndexError, OverflowError, RecursionError,
           subprocess.TimeoutExpired)


def _import(item, code):
    try:
        return importer.translate(item, code), 'original'
    except check.Invalid:
        return upgrade_machine.translate(item, code), 'guarded'


def check_state(folder, key, item, code, model):
    """The original RTL, new implementations and refutations use one reset convention."""
    folder.mkdir(parents=True, exist_ok=True)
    try:
        sig = select_import.signature(item)
        args, outputs = sig.inputs[:-1], sig.outputs
        reset = model['reset']
        if not sig.clock or not proof._valid_reset(args, reset):
            return dict(status='unsupported', reason='reset_required')
        circuit, route = _import(item, code)
        width = sum(w for _, w in outputs)
        for name, machine in [('Spec', model), ('Circuit', circuit)]:
            definition = proof._definition(name.lower(), args, width, machine)
            check.put(folder / f'{name}.lean', definition)
            if not proof.initialized(folder / name.lower(), args, outputs, machine, reset):
                return dict(status='unknown', reason=name.lower() + '_initialization')
        trace = replay.replay(folder, item, code, circuit, model, reset)
        if trace['status'] == 'counterexample':
            # replay already re-runs the native prefix and certifies the
            # disagreement in Lean, universally over both initial states.
            return dict(trace, route=route)
        if trace['status'] != 'matched':
            return dict(status='unreplayed', route=route)
        result = proof.prove(folder, args, outputs, circuit, model, reset, temporal.HORIZON)
        # In particular, leave the short reset-start theorem labelled bounded.
        return dict(result, route=route)
    except subprocess.TimeoutExpired:
        return dict(status='unknown', reason='timeout')
    except _REJECT:
        return dict(status='unsupported')


def holds(item, code, witness, reset=None):
    """Replay a previous counterexample on native RTL without forcing internal state."""
    try:
        sig = select_import.signature(item)
        top = replay.sim.rtlflow.interface(item['header'])['top']
        rows, expected = witness['rows'], witness['spec']
        args = sig.inputs[:-1]
        if (not sig.clock or not code or replay.sim.prepare_dut(code, top) != code.strip()
                or not rows or not all(tri_vp._known(row, args) for row in rows)
                or not tri_vp._known(expected, sig.outputs)):
            return False
        circuit, _ = _import(item, code)
        # An asynchronous assertion must be observed on the actual reset port.
        if circuit['reset'] is not None:
            pin = list(circuit['reset'][:2])
            if reset is not None and list(reset) != pin:
                return False
            reset = pin
        if reset is None:
            # Legacy trace witnesses contain only the input rows. For a strictly
            # synchronous circuit, changing a binary input before driving row 0
            # has no effect before the first edge. Never inject a register value.
            reset = next(([n, rows[0][n]] for n, w in args if w == 1), None)
        if not proof._valid_reset(args, reset) or rows[0][reset[0]] != reset[1]:
            return False
        observed = replay._native(top, sig, code, [rows], reset, circuit)
        width = sum(w for _, w in sig.outputs)
        return (observed[-1] & ((1 << width) - 1)) == check.packed(sig, expected)
    except _REJECT:
        return False
