"""Turn explicitly encoded combinational Moore tables into Lean obligations.

Derive one Boolean sum of products per requested bit from incoming edges.
If a question only constrains one-hot inputs, the OR of all active sources
is a total extension. It is not implied by the one-hot assumption alone.
"""
import re


_NAME = r'[A-Za-z_][A-Za-z_0-9]*'


class _Unsupported(ValueError):
    pass


def _need(ok):
    if not ok:
        raise _Unsupported


def _names(csv):
    fields = [s.strip() for s in csv.split(',')]
    _need(len(fields) == len(set(fields)) and all(re.fullmatch(_NAME, x) for x in fields))
    return fields


def _bits(literal, width):
    m = re.fullmatch(r"(?:(\d+)'[bB])?([01]+)", literal.strip())
    _need(m and (m[1] is None or int(m[1]) == width) and len(m[2]) == width)
    n = int(m[2], 2)
    _need(n.bit_count() == 1)
    return n.bit_length() - 1


def _range(text, bus, width):
    # Both ends of the bit range and the numbered state range are mandatory.
    ranges = re.findall(
        rf'\b{bus}\[(\d+)\] (?:through|though) {bus}\[(\d+)\] correspond to '
        rf'(?:the )?(?:transition to )?(?:next )?states ({_NAME}) (?:through|though) ({_NAME})\b',
        text)
    _need(len(ranges) == 1)
    lo, hi, start, end = ranges[0]
    _need(int(lo) == 0 and int(hi) == width - 1)
    m = re.fullmatch(r'([a-zA-Z_]+)(\d+)', start)
    _need(m and f'{m[1]}{int(m[2])}' == start)
    names = [f'{m[1]}{i+int(m[2])}' for i in range(width)]
    _need(names[-1] == end)
    return names


def _encoding(text, bus, width):
    """Return state name -> explicit bit index. Never use table row order."""
    kinds = re.findall(r'one[- ]hot (?:state )?encoding(?: is used)? *:|state assignment\b'
                       rf'|\b{bus}\[\d+\] (?:through|though) {bus}\[\d+\]', text, re.I)
    _need(len(kinds) == 1)
    if '[' in kinds[0]:
        return {n:i for i, n in enumerate(_range(text, bus, width))}

    names, bits = [], []
    tail = text.split(kinds[0], 1)[1].strip()
    if kinds[0].lower().startswith('state assignment'):
        m = re.match(rf'{bus}\[(\d+):0\] *= *([01]+ *\({_NAME}\)(?: *, *[01]+ *\({_NAME}\))*)'
                     r'(?=\.|$| [A-Z-])', tail)
        _need(m and int(m[1]) == width - 1)
        for value, label in re.findall(rf'([01]+) *\(({_NAME})\)', m[2]):
            names.append(label)
            bits.append(_bits(value, width))
    elif tail.startswith('('):
        m = re.match(r"\(([^()]+)\) *= *\(([^()]+)\)(?=\.|$| [A-Z-])", tail)
        _need(m)
        names = _names(m[1])
        values = [s.strip() for s in m[2].split(',')]
        if '...' in values:
            # A declared sequence of consecutive one-hot powers, with explicit
            # first two and last values, fixes the direction across one gap.
            gap = values.index('...')
            _need(values.count('...') == 1 and 2 <= gap < len(values)-1 and len(values) <= width)
            first = _bits(values[0], width)
            _need(first in (0, width-1))
            bits = list(range(width))[::(1 if first == 0 else -1)]
            values[gap:gap+1] = [None] * (width - len(values) + 1)
            _need(all(v is None or _bits(v, width) == i for v, i in zip(values, bits)))
        else:
            bits = [_bits(v, width) for v in values]
    else:
        for pair in tail.split('.', 1)[0].split(','):
            m = re.fullmatch(rf" *({_NAME}) *= *(\d+'[bB][01]+) *", pair)
            _need(m)
            names.append(m[1])
            bits.append(_bits(m[2], width))
    _need(len(names) == len(bits) == len(set(names)) == width and set(bits) == set(range(width)))
    return dict(zip(names, bits, strict=True))


def _rows(question, controls):
    """Parse all transitions and retain Moore values for consistency checks."""
    if '|' in question:
        _need('-->' not in question)
        table = [s.strip() for s in question.splitlines() if '|' in s]
        m = re.fullmatch(rf'State *\| *Next state ({_NAME})=([01]), *Next state \1=([01]) *\| *Output', table[0])
        _need(m and m[2] != m[3])
        for row in table[1:]:
            r = re.fullmatch(rf'({_NAME}) *\| *({_NAME}), *({_NAME}) *\| *([01])', row)
            _need(r)
            for i in (2, 3):
                yield r[1], r[4], m[1], int(m[i]), r[i]
    else:
        for line in question.splitlines():
            if '-->' not in line:
                continue
            if re.fullmatch(r'\s*state\s+\(output\)\s+--input-->\s+subsequent state\s*', line, re.I):
                continue
            m = re.fullmatch(rf'\s*({_NAME})\s*\(([^()]*)\)\s*--(.*?)-->\s*({_NAME})\s*', line)
            _need(m)
            src, out, guard, dst = m.groups()
            if guard.strip() == '(always go to next cycle)':
                yield src, out, None, None, dst
            else:
                g = re.fullmatch(rf' *(?:({_NAME}) *= *)?([01]) *', guard)
                _need(g and (g[1] or len(controls) == 1))
                yield src, out, g[1] or next(iter(controls)), int(g[2]), dst


def _targets(text, sig, bus, indices):
    """Map each requested next-state output to states in MSB-first order."""
    width = len(indices)
    outputs = dict(sig.outputs)
    targets = {}
    wide = [name for name, w in sig.outputs if w != 1]
    if wide:
        _need(wide == ['next_state'] and outputs[wide[0]] == width)
        names = sorted(indices, key=indices.get)
        if re.search(r'\bnext_state\[\d+\] (?:though|through)', text):
            _need(names == _range(text, wide[0], width))
        targets[wide[0]] = names[::-1]
    for out, index in re.findall(rf'output signal ({_NAME}) should be the input of state flip-flop {bus}\[(\d+)\]', text):
        _need(out in outputs and out not in targets and int(index) < width)
        targets[out] = [sorted(indices,key=indices.get)[int(index)]]
    for out, name in re.findall(rf'- ({_NAME}) -- Assert when next-state is ({_NAME}) state\b', text):
        _need(out in outputs and out not in targets and name in indices)
        targets[out] = [name]
    _need(targets)
    return targets


def _moore(text, values, labels):
    if all(re.fullmatch(r'[01](?: *, *[01])*', s) for s in values.values()):
        lengths = {len(s.split(',')) for s in values.values()}
        _need(len(lengths) == 1)
        if not labels:
            return {}
        order = labels
        if len(labels) > 1:
            names = re.findall(r'outputs are given as "?\(([^()]+)\)', text)
            _need(len(names) == 1)
            order = _names(names[0])
        _need(set(order) == set(labels) and lengths == {len(order)})
        return {out:[src for src, bits in values.items() if bits.split(',')[i].strip() == '1']
                for i,out in enumerate(order)}
    _need(re.search(r'(?i)assume outputs are (?:0|zero)\b', text))
    active = {name:[] for name in labels}
    for src, assignments in values.items():
        seen = set()
        for term in assignments.split(',') if assignments else []:
            m = re.fullmatch(rf' *({_NAME}) *= *([01]) *', term)
            _need(m and m[1] in active and m[1] not in seen)
            if m[2] == '1':
                active[m[1]].append(src)
            seen.add(m[1])
    _need(all(active.values()))
    return active


def _derive(question, sig):
    _need(not sig.clock and sig.outputs and re.search(r'\bone[- ]hot\b', question, re.I))
    ports = sig.inputs + sig.outputs
    _need(len(dict(ports)) == len(ports) and all(re.fullmatch(_NAME,k) and w >= 1 for k,w in ports))
    buses = [(k,w) for k,w in sig.inputs if w > 1]
    _need(len(buses) == 1)
    bus,width = buses[0]
    controls = {k for k,w in sig.inputs if w == 1}
    text = ' '.join(question.split())
    indices = _encoding(text, bus, width)
    targets = _targets(text, sig, bus, indices)
    transitions = {src: {} for src in indices}
    incoming = {src: [] for src in indices}
    values = {}
    for src, out, var, bit, dst in _rows(question, controls):
        _need(src in indices and dst in indices and (var is None or var in controls))
        _need(values.setdefault(src, out) == out and bit not in transitions[src])
        transitions[src][bit] = var
        incoming[dst].append((src,var,bit))
    _need(all(set(t) in ({None},{0,1}) and len(set(t.values())) == 1 for t in transitions.values()))
    _need({x for t in transitions.values() for x in t.values() if x} == controls)
    labels = [o for o,w in sig.outputs if o not in targets]
    # A missing per-bit mapping must never be silently interpreted as a
    # scalar Moore output when the diagram has unnamed numeric labels.
    if labels and not any(w > 1 for _,w in sig.outputs):
        _need(not any(s and s[0].isdigit() for s in values.values()))
    moore = _moore(text, values, labels)

    def disjunction(terms):
        expr, human = [], []
        for src,var,bit in terms:
            atom = f"(BitVec.extractLsb' {indices[src]} 1 p_{bus})"
            note = f'{bus}[{indices[src]}]'
            if var:
                literal = f'p_{var}' if bit else f'(p_{var} ^^^ 1#1)'
                atom = f'({atom} &&& {literal})'
                note = f"({note} & {'' if bit else '!'}{var})"
            expr.append(atom)
            human.append(note)
        return '(' + (' ||| '.join(expr) or '0#1') + ')', ' | '.join(human) or '0'

    bits, obligations = [], []
    for name,w in sig.outputs:
        groups = ([incoming[s] for s in targets[name]] if name in targets
                  else [[(s,None,None) for s in moore[name]]])
        _need(len(groups) == w)
        for i,terms in enumerate(groups):
            expr, note = disjunction(terms)
            bits.append(expr)
            port = name if w == 1 else f'{name}[{w-1-i}]'
            obligations.append(f'{port} = {note}')
    guidance = ('Derive each bit independently. OR every incoming product, including when multiple '
                'state bits are high. Use zero when no product is active. & means AND, | OR, ! NOT. '
                + '; '.join(obligations))
    return ' ++ '.join(bits), guidance


def derive(item, sig):
    """Return a packed BitVec body and guidance or abstain on unsupported input."""
    try:
        return _derive(item['question'], sig)
    except (ValueError, KeyError, TypeError):
        return None
