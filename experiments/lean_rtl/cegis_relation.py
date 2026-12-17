"""Prove sampled output equality from reset with a candidate state-bit relation.

The relation is only a conjecture. Acceptance requires the Lean reset, transition
and arbitrary-length trace proof, independent of any traces used to propose it.
"""
import re
from textwrap import dedent

import dual_checks as check
import examples_proof as proof


def _generated(text, name, args, outputs, bits):
    # Re-render the restricted expression, removing one layer of generated
    # binder prefixes before doing so. Retain the original definitions verbatim.
    body = dedent(text.split(':=', 1)[1])
    body = re.sub(r'\blocal_([a-zA-Z_]\w*)', r'\1', body)
    model = dict(bits=bits, body=body, visible=False)
    return text == proof._definition(name, args, outputs, model)


def _source(sig, circuit, spec, cb, sb, reset, pairs, states=None):
    ins = sig.inputs[:-1]
    width = check.lean._width(ins, sig.outputs)
    if (not sig.clock or not proof._valid_reset(ins, reset) or len(ins) > 128
            or not all(type(b) is int and 1 <= b <= 8192-width for b in (cb, sb))
            or not all(type(i) is int and type(j) is int and 0 <= i < cb and 0 <= j < sb
                       for i,j in pairs)
            or not _generated(circuit, 'circuit', ins, width, cb)
            or not _generated(spec, 'spec', ins, width, sb)):
        return None
    relation = ' ∧\n  '.join(
        f"BitVec.extractLsb' {i} 1 c = BitVec.extractLsb' {j} 1 s"
        for i,j in pairs) or 'True'
    if states is not None:
        # A disjunction of concrete state pairs is still only a conjecture.
        if not 0 < len(states) <= 64 or any(
                type(x) is not int or type(y) is not int or x < 0 or y < 0 or
                x.bit_length()>cb or y.bit_length()>sb for x,y in states):
            return None
        relation = ' ∨\n  '.join(f'(c = {x}#{cb} ∧ s = {y}#{sb})' for x,y in states)
    stimulus = ' × '.join([f'BitVec {w}' for _,w in ins] + ['Unit'])
    binders = ''.join(f' (x{i} : BitVec {w})' for i,(_,w) in enumerate(ins))
    initial = ''.join(f' (x{i} : BitVec {w})' for i,(n,w) in enumerate(ins) if n != reset[0])
    names = [f'x{i}' for i in range(len(ins))]
    first = [x if n != reset[0] else f'{reset[1]}#1' for x,(n,_) in zip(names,ins)]
    args = ' '.join(names)
    first_args = ' '.join(first)
    first_row = '(' + ', '.join(first + ['()']) + ')'
    projected = ' '.join('t' + '.2' * i + '.1' for i in range(len(ins)))

    def observe(name, fn, bits):
        return f"""
def {name} (q : BitVec {bits}) : List Stimulus → List (BitVec {width})
  | [] => []
  | t :: xs =>
    let y := {fn} {projected} q
    BitVec.extractLsb' 0 {width} y :: {name} (BitVec.extractLsb' {width} {bits} y) xs
"""

    return (check.lean._PRE + circuit + spec + f'\nabbrev Stimulus := {stimulus}\n'
            + observe('observeC','circuit',cb) + observe('observeS','spec',sb) + f"""
def R (c : BitVec {cb}) (s : BitVec {sb}) : Prop :=
  {relation}

def agrees (a : BitVec {cb+width}) (b : BitVec {sb+width}) : Prop :=
  BitVec.extractLsb' 0 {width} a = BitVec.extractLsb' 0 {width} b ∧
  R (BitVec.extractLsb' {width} {cb} a) (BitVec.extractLsb' {width} {sb} b)

theorem verified (c₀ : BitVec {cb}) (s₀ : BitVec {sb}){initial} (xs : List Stimulus) :
    observeC c₀ ({first_row} :: xs) = observeS s₀ ({first_row} :: xs) := by
  have init : agrees (circuit {first_args} c₀) (spec {first_args} s₀) := by
    unfold agrees R circuit spec
    bv_decide
  have step : ∀ (c : BitVec {cb}) (s : BitVec {sb}){binders},
      R c s → agrees (circuit {args} c) (spec {args} s) := by
    intro c s {args} h
    unfold agrees R circuit spec
    unfold R at h
    bv_decide
  have all : ∀ (ys : List Stimulus) (c : BitVec {cb}) (s : BitVec {sb}),
      R c s → observeC c ys = observeS s ys := by
    intro ys
    induction ys with
    | nil => intros; rfl
    | cons t rest ih =>
      intro c s h
      obtain ⟨ho, hn⟩ := step c s {projected} h
      simp only [observeC, observeS, ho, ih _ _ hn]
  obtain ⟨ho, hn⟩ := init
  simp only [observeC, observeS, ho, all xs _ _ hn]
#print axioms verified
""")


def prove(sig, circuit, spec, cb, sb, reset, pairs, *, states=None):
    """Return a checked certificate or None. Pairs index both states from bit zero."""
    try:
        source = _source(sig, circuit, spec, cb, sb, reset, list(pairs), states)
    except (ValueError, IndexError, TypeError, AttributeError):
        return None
    return source if source and check.check_lean(source)[0] else None
