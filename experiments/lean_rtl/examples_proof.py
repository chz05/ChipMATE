"""Lean certificates for synchronous transducers with explicit state.

For every rising edge both machines consume the same inputs. Their transition
returns the next state in the high bits and the observed post-edge outputs in
the low bits. A full proof is conditional on a common initial packed state.
A bounded proof requires a reset on the first edge, quantifies the two initial
states independently and includes that first output in the comparison.

Only the generated Lean functions are compared here. Translation fidelity,
asynchronous events between edges and witness replay are separate obligations.
"""
from hashlib import sha256
from pathlib import Path

import dual_checks as check
import proof_kernel as lean


def _definition(name, inputs, width, machine):
    bits = machine['bits']
    if type(bits) is not int or not 1 <= bits <= 8192 - width:
        raise ValueError('Unsupported state width')
    if not isinstance(machine['body'], str):
        raise ValueError('Expected a restricted Lean expression')
    if not isinstance(machine['visible'], bool) or (machine['visible'] and bits != width):
        raise ValueError('Invalid visible state layout')
    # Only this call inserts model-written text. The kernel checks the restricted
    # expression language and renames user bindings before rendering the source.
    packed = 'packed_result'
    while packed in dict(inputs):
        packed += '_'
    return lean._definition(name, inputs + [('state', bits)], [(packed, bits + width)],
                            machine['body'])


def _unbounded(inputs, bits, width):
    stimulus = ' × '.join([f'BitVec {n}' for _, n in inputs] + ['Unit'])
    machine = ' → '.join([f'BitVec {n}' for _, n in inputs] +
                         [f'BitVec {bits}', f'BitVec {bits + width}'])
    arguments = ''.join(' x' + '.2' * i + '.1' for i in range(len(inputs)))
    variables = ''.join(f' arg{i}' for i in range(len(inputs)))
    return f"""
abbrev Stimulus := {stimulus}
abbrev Machine := {machine}

def observe (f : Machine) : BitVec {bits} → List Stimulus → List (BitVec {width})
  | _, [] => []
  | q, x :: xs =>
    let y := f{arguments} q
    (BitVec.extractLsb' 0 {width} y) :: observe f (BitVec.extractLsb' {width} {bits} y) xs

theorem verified (q : BitVec {bits}) (xs : List Stimulus) :
    circuit = spec ∧ observe circuit q xs = observe spec q xs := by
  have eq : circuit = spec := by
    funext{variables} old
    unfold circuit spec
    bv_decide
  exact ⟨eq, by rw [eq]⟩
#print axioms verified
"""


def _bounded(inputs, width, c_bits, s_bits, reset, horizon):
    # Only the first reset value is fixed. All other inputs, including reset
    # on later edges, are shared symbolic variables at the corresponding edge.
    binders, names, steps = [], [], []
    for t in range(horizon):
        params = []
        for i, (port, w) in enumerate(inputs):
            if t == 0 and port == reset[0]:
                params.append(f'{reset[1]}#1')
            else:
                symbol = f'x{t}_{i}'
                binders.append(f' ({symbol} : BitVec {w})')
                names.append(' ' + symbol)
                params.append(symbol)
        steps.append(' '.join(params))
    binders = ''.join(binders)
    names = ''.join(names)
    source = ''
    for name, bits in [('circuit', c_bits), ('spec', s_bits)]:
        source += f'\ndef trace_{name} (q : BitVec {bits}){binders} : BitVec {horizon * width} :=\n'
        state = 'q'
        outputs = []
        for t, args in enumerate(steps):
            source += f'  let y{t} := {name} {args} {state}\n'
            state = f"(BitVec.extractLsb' {width} {bits} y{t})"
            outputs.append(f"(BitVec.extractLsb' 0 {width} y{t})")
        source += '  ' + ' ++ '.join(outputs) + '\n'
    return source + f"""
theorem verified (initC : BitVec {c_bits}) (initS : BitVec {s_bits}){binders} :
    trace_circuit initC{names} = trace_spec initS{names} := by
  unfold trace_circuit trace_spec circuit spec
  bv_decide
#print axioms verified
"""


def _certify(folder, source, status, **fields):
    ok, _ = check.check_lean(source)
    if ok:
        check.put(folder / 'Proof.lean', source)
        return dict(status=status, proof=sha256(source.encode()).hexdigest(), **fields)
    return None


def _valid_reset(inputs, reset):
    return (isinstance(reset, (tuple, list)) and len(reset) == 2
            and isinstance(reset[0], str) and dict(inputs).get(reset[0]) == 1
            and type(reset[1]) is int and reset[1] in (0, 1))


def initialized(folder, inputs, outputs, transducer, reset):
    """Check that an asserted reset makes the packed transition state-independent.

    The other input values can affect this result, but are shared across both
    applications. This checks a sampled edge only and assumes no reset value
    for either the state or the output.
    """
    inputs, outputs = list(inputs), list(outputs)
    try:
        width = lean._width(inputs, outputs)
        if len(inputs) > 128 or not _valid_reset(inputs, reset):
            return False
        definition = _definition('stepFn', inputs, width, transducer)
    except (TypeError, KeyError, ValueError):
        return False
    bits = transducer['bits']
    binders = ''.join(f' (arg{i} : BitVec {w})' for i, (name, w) in enumerate(inputs)
                      if name != reset[0])
    arguments = ''.join(f' {reset[1]}#1' if name == reset[0] else f' arg{i}'
                        for i, (name, _) in enumerate(inputs))
    source = lean._PRE + definition + f"""
theorem verified (q r : BitVec {bits}){binders} :
    stepFn{arguments} q = stepFn{arguments} r := by
  unfold stepFn
  bv_decide
#print axioms verified
"""
    if not check.check_lean(source)[0]:
        return False
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    check.put(folder / 'Initialized.lean', source)
    return True


def prove(folder, inputs, outputs, circuit, spec, reset, horizon=4):
    """Return proved, bounded or unknown. Failure to prove is never a refutation.

    Inputs exclude the clock. Reset is either None or [name, asserted_bit].
    Every machine supplies bits, body (RHS only) and visible. Requires a
    distinct directory for each pair of machines and proof settings.
    """
    inputs, outputs = list(inputs), list(outputs)
    try:
        width = lean._width(inputs, outputs)
        if len(inputs) > 128:
            raise ValueError('Too many input ports')
        if type(horizon) is not int or not 1 <= horizon <= 8:
            raise ValueError('Unsupported horizon')
        if reset is not None and not _valid_reset(inputs, reset):
            raise ValueError('Expected one binary reset input')
        imp = _definition('circuit', inputs, width, circuit)
        req = _definition('spec', inputs, width, spec)
    except (ValueError, TypeError, KeyError):
        return dict(status='unknown', reason='unsupported_interface_or_body')

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    check.put(folder / 'Circuit.lean', imp)
    check.put(folder / 'Spec.lean', req)
    prefix = lean._PRE + imp + req
    c_bits, s_bits = circuit['bits'], spec['bits']
    if c_bits == s_bits:
        result = _certify(folder, prefix + _unbounded(inputs, c_bits, width), 'proved')
        if result:
            return result
    if reset is None:
        return dict(status='unknown', reason='no_reset_for_trace')
    # Cap the expanded query without shortening the requested trace.
    symbolic = c_bits + s_bits + horizon * sum(w for _, w in inputs) - 1
    if symbolic > 4096 or horizon * width > 4096 or horizon * len(prefix) > 160000:
        return dict(status='unknown', reason='trace_budget')
    trace = _bounded(inputs, width, c_bits, s_bits, reset, horizon)
    return (_certify(folder, prefix + trace, 'bounded', horizon=horizon)
            or dict(status='unknown', reason='no_certificate'))
