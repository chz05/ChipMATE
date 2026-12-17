"""Independent properties derived only from the public question and port list.

Complete laws can arbitrate a disagreement. A reset observation or a one-hot
restriction is a necessary condition only. A failing tactic never certifies
a violation. Every positive or negative certificate goes through check_lean.
"""
from pathlib import Path
import re
import subprocess
from textwrap import dedent

import dual_checks as check
import enhanced_witness
import examples_proof as machines
import loop_laws
import loop_tables
import loop_transitions
from select_import import signature


_AMBIGUOUS = re.compile(
    r"don['’]?t[ -]*care|do not care|never occur|unreachable|unspecified|"
    r"undefined|one[ -]hot (?:state|input|encoding|code)", re.I)
_SKIP = (KeyError, TypeError, ValueError, OverflowError, IndexError, StopIteration, subprocess.TimeoutExpired)


def _constant(token, width):
    token = token.strip().lower().replace('_', '')
    literal = re.fullmatch(r"([0-9]{1,4})'([bdho])([a-f0-9]{1,256})", token)
    if literal and int(literal[1]) == width:
        value = int(literal[3], dict(b=2, d=10, h=16, o=8)[literal[2]])
    elif re.fullmatch(r'0x[0-9a-f]{1,256}', token):
        value = int(token, 16)
    elif token in ('0', '1'):
        value = int(token)
    else:
        return None
    return value if value.bit_length() <= width else None


def _mapping(item, sig):
    """Single bus, exact literals, distinct labels and an explicit default row."""
    if sig.clock or len(sig.inputs) != 1 or not sig.outputs:
        return
    # A port-width default does not qualify the behavior in a mapping table.
    question = re.sub(r'(?i)\ball\s+input\s+and\s+output\s+ports\s+are\s+'
                      r'(?:one|1)\s+bit\s+unless\s+(?:otherwise\s+)?specified\.',
                      '', item['question'])
    if re.search(r'active[ -]low|wildcard|inverse|inverted|priority encoder|'
                 r'not assert|deassert|except|unless', question, re.I):
        return
    name, width = sig.inputs[0]
    if width > 256 or (width > 1 and not re.search(
            rf'\[\s*{width-1}\s*:\s*0\s*\]\s*{name}\b', item['header'])):
        return
    lines = [s.strip() for s in question.splitlines() if s.strip()]
    pos = [i for i, s in enumerate(lines) if '|' in s]
    if not 3 <= len(pos) <= 66 or pos != list(range(pos[0], pos[-1]+1)):
        return
    rows = [[t.strip() for t in lines[i].strip('|').split('|')] for i in pos]
    if any(len(row) != 2 for row in rows):
        return
    (label, target), *entries = rows
    if not re.fullmatch(rf'{name}(?:\[\s*{width-1}\s*:\s*0\s*\])?', label, re.I):
        return
    bits = sum(w for _, w in sig.outputs)
    numeric = len(sig.outputs) == 1 and target.lower() == sig.outputs[0][0].lower()
    if numeric and bits > 1 and not re.search(
            rf'\[\s*{bits-1}\s*:\s*0\s*\]\s*{sig.outputs[0][0]}\b', item['header']):
        return
    flags = {k.lower(): 1 << (len(sig.outputs)-1-i) for i, (k, _) in enumerate(sig.outputs)}
    if not numeric and (len(flags) != len(sig.outputs) or any(w != 1 for _, w in sig.outputs)
                        or not re.search(r'\b(?:asserts?|one[ -]hot|activate[sd]?)\b', question, re.I)):
        return
    mapping = {}
    default = None
    for address, value in entries:
        if numeric:
            packed = _constant(value, bits)
        elif value.lower() in ('none', 'no outputs', 'all off'):
            packed = 0
        else:
            # Accept a single explicitly named flag. Reject multiple names,
            # disjunctions, negations and any unstated flag.
            words = value.lower().split()
            if not words or len(words) > 2 or (len(words) == 2 and (
                    words[1] in flags or words[1] not in target.lower().split())):
                return
            packed = flags.get(words[0])
        if packed is None:
            return
        if address.lower() in ('default', 'otherwise', 'anything else', 'all other values'):
            if default is not None:
                return
            default = packed
            continue
        key = _constant(address, width)
        if key is None or key in mapping:
            return
        mapping[key] = packed
    if default is None or not mapping:
        return
    body = f'{default}#{bits}'
    for key in sorted(mapping, reverse=True):
        body = f'if p_{name} = {key}#{width} then {mapping[key]}#{bits} else {body}'
    return body


def derive(item):
    """Return a complete public equation only when it covers the entire domain."""
    try:
        sig = signature(item)
        text = ' '.join(item['question'].split())
        if _AMBIGUOUS.search(text):
            return None
        rules = []
        table = loop_tables.derive(item, sig)
        if table:
            rules.append(('table', table[0]))
        mapping = _mapping(item, sig)
        if mapping:
            rules.append(('mapping', mapping))
        # Exclude minterm minimization with unreachable inputs.
        for fn in (loop_laws.taps, loop_laws.neighbors):
            result = fn(text, sig)
            if result:
                rules.append((fn.__name__, result[0]))
        if len(rules) == 1:
            kind, body = rules[0]
            return kind, check.lean._definition('spec', sig.inputs, sig.outputs, body)
    except _SKIP:
        pass
    return None


def _reset(item, sig):
    """Require an unambiguous polarity and an explicit value for the outputs."""
    text = ' '.join(item['question'].lower().split())
    if not sig.clock or re.search(r'falling edge|negedge|both edges|unless|except', text):
        return
    pins = [p for p, w in sig.inputs[:-1] if w == 1 and
            re.fullmatch(r'a?(?:rst|reset)(?:_?[nlb])?', p, re.I)]
    if len(pins) != 1:
        return
    levels = set(re.findall(r'active[ -](low|high)', text))
    if len(levels) != 1:
        return
    polarity = levels.pop()
    adjacent = (rf'active[ -]{polarity} (?:a?synchronous )?reset\b|'
                rf'\breset(?: signal)?(?: is|,)? (?:an? )?(?:a?synchronous )?active[ -]{polarity}\b|'
                rf'\b{pins[0].lower()}\b(?: is)?(?: an?)? active[ -]{polarity}\b')
    if not re.search(adjacent, text):
        return
    targets = ['all (?:the )?outputs', 'all output signals']
    if len(sig.outputs) == 1:
        targets.extend(['the output', 'output', re.escape(sig.outputs[0][0].lower())])
    names = '(?:'+'|'.join(targets)+')'
    # Restrict this extraction to unconditional reset statements.
    signal = rf'(?:reset(?: signal)?|{pins[0].lower()})'
    pattern = (rf"\b{signal} (?:must |should |shall )?(?:resets?|clears?) {names} to (?:0|zero)(?=[.,;]|$)|"
               rf"\b{names} (?:is|are|must be|shall be) (?:set |reset )?(?:to )?(?:0|zero) "
               rf"(?:on reset|when {signal} is asserted)(?=[.,;]|$)|"
               rf"\b(?:during|on|upon) reset,? {names} (?:is|are|must be|shall be) "
               rf"(?:0|zero)(?=[.,;]|$)")
    if not re.search(pattern, text):
        return
    return pins[0], int(polarity == 'high')


def _safe_definition(sig, spec):
    if isinstance(spec, str):
        body = re.sub(r'\blocal_([a-zA-Z_]\w*)', r'\1', dedent(spec.split(':=', 1)[1]))
        emitted = check.lean._definition('spec', sig.inputs, sig.outputs, body)
        if emitted != spec:
            raise ValueError('Unexpected specification syntax')
        return sig, emitted
    if not sig.clock or not machines._valid_reset(sig.inputs[:-1], spec['reset']):
        raise ValueError('Missing state convention')
    width = check.lean._width(sig.inputs[:-1], sig.outputs)
    source = machines._definition('spec', sig.inputs[:-1], width, spec)
    return check.Interface(sig.inputs[:-1]+[('state', spec['bits'])], sig.outputs, sig.clock), source


def _certify(dest, kind, sig, definitions, claim, complete=False):
    # The only model-supplied terms have passed the restricted emitter.
    def save(source, status):
        dest.mkdir(parents=True, exist_ok=True)
        check.put(dest/'Properties.lean', source)
        return dict(kind=kind, status=status)

    params = {n:'p_'+n for n, _ in sig.inputs}
    prefix = check.lean._PRE + definitions + '\ntheorem verified : '
    tactic = ('  intros\n' if params else '') + '  unfold spec'
    if 'def law ' in definitions:
        tactic += ' law'
    footer = '\n#print axioms verified\n'
    source = prefix + check.quantify(sig) + claim(params) + ' := by\n' + tactic + '\n  bv_decide' + footer
    ok, log = check.check_lean(source)
    if ok:
        return save(source, 'proved' if complete else 'partial')
    # A missing solver assignment, timeout or unsupported tactic is inconclusive.
    # Independently kernel-check the negation at any proposed counterexample.
    proposal = enhanced_witness._assignment(sig, log)
    if proposal is not None:
        values = {n:f'{proposal[n]}#{w}' for n,w in sig.inputs}
        witness = prefix + '¬ (' + claim(values) + ') := by decide +kernel' + footer
        if check.check_lean(witness)[0]:
            return save(witness, 'conflict')
    return dict(kind=kind, status='unknown')


def assess(dest, item, spec):
    """Check a public law on spec alone. Only a total law can grant 'proved'."""
    kind = 'none'
    try:
        public = signature(item)
        sig, definition = _safe_definition(public, spec)
        dest = Path(dest)
        rule = derive(item)
        if rule and isinstance(spec, str):
            kind, law = rule
            definitions = definition + law.replace('def spec ', 'def law ', 1)

            def equality(p):
                args = ''.join(' '+p[n] for n, _ in sig.inputs)
                return f'spec{args} = law{args}'

            return _certify(dest, kind, sig, definitions, equality, complete=True)

        # One-hot diagrams describe legal states only. Even a complete diagram
        # need not constrain an all-zero or multi-hot state.
        trans = loop_transitions.derive(item, public) if not public.clock else None
        if trans and isinstance(spec, str):
            kind = 'onehot'
            bus, width = next((n,w) for n,w in sig.inputs if w > 1)
            law = check.lean._definition('law', sig.inputs, sig.outputs, trans[0])

            def legal(p):
                args = ''.join(' '+p[n] for n, _ in sig.inputs)
                x = p[bus]
                guard = f'{x} ≠ 0#{width} ∧ ({x} &&& ({x} - 1#{width})) = 0#{width}'
                return f'({guard}) → spec{args} = law{args}'

            return _certify(dest, kind, sig, definition+law, legal)

        reset = _reset(item, public)
        if reset:
            kind = 'reset_zero'
            pin, level = reset
            width = sum(w for _,w in sig.outputs)

            def cleared(p):
                args = ''.join(' '+(f'{level}#1' if n == pin else p[n]) for n,_ in sig.inputs)
                return f"BitVec.extractLsb' 0 {width} (spec{args}) = 0#{width}"

            return _certify(dest, kind, sig, definition, cleared)
        return dict(kind='none', status='absent')
    except _SKIP:
        return dict(kind=kind, status='unknown')
