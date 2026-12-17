"""Import one positive clock edge of native RTL, with explicit register state.

The public inputs are held through the edge. The result is the packed updated
register bank followed by all *post*-edge outputs, including combinational
outputs. A shared asynchronous reset is recorded separately, so a caller can
also model the assertion event. There is no assumed initial value.
"""
import re
import subprocess

from dual_checks import Invalid
from livehd_import import livehd_import as live
import proof_kernel as lean
import rtlflow
from rtlflow import sv
import select_default
import select_import
import select_reset


def _need(ok, message):
    if not ok:
        raise Invalid(message)


def _num(value):
    if type(value) is int:
        return value
    _need(isinstance(value, str) and re.fullmatch('[01]+', value), 'Nonbinary parameter')
    return int(value, 2)


def _prepare(item, code):
    _need(isinstance(code, str) and code.isascii() and 0 < len(code) <= 64000,
          'Expected a standalone module')
    _need(not re.search(r'translate_(?:off|on)|synthesis[ ]+off', code, re.I),
          'Source directives')
    source = re.sub(r'//[^\n]*|/\*[\s\S]*?\*/', ' ', code).strip()
    _need(not re.search(r'["$`\\\x00]|\b(?:initial|final|signed|casex|casez|defparam)\b', source),
          'Unsupported source construct')
    # Accept the same narrow class of decimal parameters as select_default.
    # Keep names and inferred types in the verification copy.
    header, sep, body = source.partition(';')
    _need(sep and '#' not in body, 'Unexpected delay or parameter override')
    if '#' in header:
        public = item['header'].strip()
        header += ';'
        select_default._parse(public)
        top, names, decls = select_default._parse(header)
        params, ports = select_default._evaluate(header)
        _need((params, ports) == select_default._evaluate(public)
              and names == [p[0] for p in params], 'Changed default parameterization')
        local = ''.join(f'\nlocalparam {n} = {v};' for n, v, _ in params)
        # Port ranges must not refer to locals declared after the header.
        concrete = []
        for m, (name, _, msb, vector) in zip(decls, ports, strict=True):
            _need(name == m[4] and vector == bool(m[3]), 'Changed parameterized port')
            span = f'[{msb}:0] ' if vector else ''
            storage = m[2]+' ' if m[2] else ''
            concrete.append(f'{m[1]} {storage}{span}{name}')
        header = f"module {top} (" + ', '.join(concrete) + ');'
        _need((params, ports) == select_default._evaluate(header + local), 'Parameter type changed')
        source = header + local + body

    tree = sv.SyntaxTree.fromText(source)
    _need(tree.root.kind == sv.SyntaxKind.ModuleDeclaration
          and not any(d.isError() for d in tree.diagnostics), 'Expected one valid module')
    assigned = set()

    def visit(node):
        if node.kind == sv.SyntaxKind.NonblockingAssignmentExpression:
            name = str(node.left).strip().split('[', 1)[0].strip()
            if re.fullmatch(rtlflow.IDENT, name):
                assigned.add(name)
        if node.kind == sv.SyntaxKind.Declarator and node.initializer is not None:
            _need(node.parent.kind in (sv.SyntaxKind.ParameterDeclaration, sv.SyntaxKind.NetDeclaration),
                  'Explicit initialization')
        _need(node.kind != sv.SyntaxKind.HierarchyInstantiation, 'Submodule dependency')

    tree.root.visit(visit)
    return source, assigned


def _clocked(module, sig):
    """Cut every FF at Q. Keep clocks out of the data inputs."""
    ports = module['ports']
    inputs = sig.inputs[:-1]
    _need(sig.clock and 'state' not in dict(inputs), 'Missing clock or reserved input')
    _need(not any(rtlflow.CLOCK.fullmatch(k) for k, _ in inputs), 'Multiple clocks')
    _need(all(re.fullmatch(rtlflow.IDENT, k) for k, _ in inputs), 'Invalid input name')
    expected = [(sig.clock, 1), *inputs, *sig.outputs]
    _need(set(ports) == {n for n, _ in expected}, 'Changed port names')
    for name, width in expected:
        port = ports[name]
        _need(port['direction'] == ('output' if name in dict(sig.outputs) else 'input')
              and len(port['bits']) == width and not port.get('signed')
              and not port.get('offset') and not port.get('upto'), 'Changed port type')
    _need(not module.get('memories') and len(module['cells']) <= 512, 'Unlowered memory or large graph')
    _need(not any('init' in n.get('attributes', {}) for n in module['netnames'].values()),
          'Power-on state not supported')
    clock = ports[sig.clock]['bits']
    updates, resets, comb = {}, {}, []
    controls = set()
    allowed = {'$'+op for op in live.ALLOWED} | {
        '$pos', '$neg', '$shr', '$sshr', '$sshl', '$shiftx', '$pmux'
    }
    for cell in module['cells'].values():
        kind = cell['type']
        pins, params = cell['connections'], cell['parameters']
        if kind not in ('$adff', '$dff'):
            _need(kind in allowed, 'Unsupported primitive '+kind)
            _need(not any(_num(v) for k, v in params.items() if k.endswith('_SIGNED')),
                  'Signed operand')
            comb.append(cell)
            continue
        _need(0 < len(pins['Q']) <= 2048, 'Invalid register width')
        _need(pins['CLK'] == clock and _num(params['CLK_POLARITY']) == 1,
              'All registers must share the public rising edge')
        reset = None
        if kind == '$adff':
            names = [n for n, w in inputs if w == 1 and ports[n]['bits'] == pins['ARST']]
            _need(len(names) == 1, 'Derived or ambiguous async reset')
            reset = (names[0], _num(params['ARST_POLARITY']))
            value = _num(params['ARST_VALUE'])
            _need(reset[1] in (0, 1) and 0 <= value < (1 << len(pins['Q'])), 'Invalid reset')
        controls.add(reset)
        for j, (q, d) in enumerate(zip(pins['Q'], pins['D'], strict=True)):
            _need(type(q) is int and q not in updates, 'Ambiguous register')
            updates[q] = d
            if reset:
                resets[q] = value >> j & 1
    _need(len(controls) == 1 and 0 < len(updates) <= 2048, 'Missing bank or mixed reset controls')
    return updates, resets, controls.pop(), comb


def _layout(module, sig, updates, assigned):
    """Prefer output order, then named hidden registers in lexical order."""
    outs = [b for name, _ in reversed(sig.outputs) for b in module['ports'][name]['bits']]
    visible = len(outs) == len(updates) and set(outs) == set(updates)
    named = {}
    for name in sorted(assigned):
        net = module['netnames'].get(name)
        if net and not net.get('hide_name') and not net.get('offset') and not net.get('upto'):
            pins = tuple(net['bits'])
            if pins and set(pins) <= set(updates) and len(pins) == len(set(pins)):
                named[pins] = name
    if visible:
        bank = outs
    else:
        order = [name for name, _ in sig.outputs] + sorted(assigned - set(dict(sig.outputs)))
        index = {v:i for i,v in enumerate(order)}
        bank = [b for pins in sorted(named, key=lambda p:index[named[p]], reverse=True) for b in pins]
        if len(bank) != len(updates) or set(bank) != set(updates):
            bank = sorted(updates)
    fields = []
    start = 0
    while start < len(bank):
        matches = [v for v in named if list(v) == bank[start:start+len(v)]]
        if len(matches) != 1:
            return bank, None, visible
        pins = matches[0]
        fields.append([named[pins], len(pins)])
        start += len(pins)
    return bank, fields[::-1], visible


def _constant(bits):
    _need(bits and all(b in ('0', '1') for b in bits), 'Unknown or high-impedance bits')
    return int(''.join(reversed(bits)), 2)


def _exclusive(selectors, drivers):
    # A parallel case is deterministic when every selector tests the same
    # bus against a different constant. Refuse priority assumptions otherwise.
    tests = []
    for wire in selectors:
        cell = drivers[wire]
        p = cell['connections']
        _need(p['Y'] == [wire] and cell['type'] in ('$logic_not', '$eq'), 'Unproved parallel case')
        value = 0 if cell['type'] == '$logic_not' else _constant(p['B'])
        tests.append((tuple(p['A']), value))
    _need(len(set(t for t, _ in tests)) == 1 and len(set(tests)) == len(tests),
          'Overlapping parallel case')


def _step(sig, module, bank, updates, reset, cells, phase, state, lines):
    """Topologically emit only the cells needed in this phase."""
    drivers = {}
    values = {}

    def connect(bits, expr):
        for j, b in enumerate(bits):
            _need(type(b) is int and b not in values, 'Duplicate net driver')
            values[b] = (len(bits), expr, j)

    for n, _ in sig.inputs[:-1]:
        connect(module['ports'][n]['bits'], 'p_'+n)
    connect(bank, state)
    for cell in cells:
        for b in cell['connections']['Y']:
            _need(type(b) is int and b not in drivers and b not in values, 'Bad combinational wiring')
            drivers[b] = cell
    active = set()

    def wire(bits):
        _need(0 < len(bits) <= 2048, 'Unsupported wire width')
        parts = []
        i = 0
        while i < len(bits):
            b = bits[i]
            j = i + 1
            if type(b) is str:
                while j < len(bits) and type(bits[j]) is str:
                    j += 1
                parts.append((j-i, f'{_constant(bits[i:j])}#{j-i}'))
            else:
                if b not in values:
                    _need(b in drivers, 'Missing driver or clock used as data')
                    lower(drivers[b])
                width, name, low = values[b]
                while j < len(bits) and values.get(bits[j]) == (width, name, low+j-i):
                    j += 1
                text = name if j-i == width else f"(BitVec.extractLsb' {low} {j-i} {name})"
                parts.append((j-i, text))
            i = j
        return live.concatenate(parts[::-1])

    def lower(cell):
        token = id(cell)
        _need(token not in active, 'Combinational cycle')
        active.add(token)
        p = cell['connections']
        w = len(p['Y'])
        op = cell['type'][1:]
        if op == 'pmux':
            _exclusive(p['S'], drivers)
            _need(len(p['B']) == w*len(p['S']), 'Invalid parallel case')
            out = wire(p['A'])
            for i, bit in enumerate(p['S']):
                out = live.emit('mux', w, wire([bit]), out, wire(p['B'][i*w:(i+1)*w]))
        else:
            args = {n:wire(pins) for n,pins in p.items() if n != 'Y'}
            a = args['A']
            if op in ('shr', 'sshr', 'shiftx'):
                b = args['B']
                if op == 'shiftx':
                    _need((1 << b[0])-1+w <= a[0], 'Potential out-of-range indexed part-select')
                out = w, f'(BitVec.zeroExtend {w} ({a[1]} >>> (BitVec.toNat {b[1]})))'
            elif op == 'pos':
                out = live.emit('resize', w, a)
            elif op == 'neg':
                out = live.emit('sub', w, (w, f'0#{w}'), a)
            else:
                out = live.primitive('shl' if op == 'sshl' else op, w, args)
        _need(w == out[0], 'Result width mismatch')
        name = f'v{len(lines)}'
        lines.append(f'let {name} := {out[1]}')
        connect(p['Y'], name)
        active.remove(token)

    if phase == 'update':
        width, text = wire([updates[q] for q in bank])
        if reset:
            name, level, value = reset
            text = f'if p_{name} = {level}#1 then {value}#{width} else {text}'
        return text
    return live.concatenate([wire(module['ports'][name]['bits']) for name, _ in sig.outputs])[1]


def translate(item, code):
    """Return a pure Lean body for (inputs, p_state) ↦ next_state ++ outputs.

    'state' lists depositable native registers MSB first when known. 'reset'
    is [input, active value, packed bank] for a shared asynchronous assertion.
    Synchronous reset logic is part of the update equation itself.
    """
    try:
        sig = select_import.signature(item)
        source, assigned = _prepare(item, code)
        top, _ = rtlflow.ports(item['header'])
        _need(re.fullmatch(rtlflow.IDENT, top), 'Invalid module name')
        module = select_reset._netlist(source, top)
        updates, resets, control, cells = _clocked(module, sig)
        bank, fields, visible = _layout(module, sig, updates, assigned)
        reset = [*control, sum(resets[q] << i for i,q in enumerate(bank))] if control else None
        lines = []
        update = _step(sig, module, bank, updates, reset, cells, 'update', 'p_state', lines)
        lines.append('let updated := '+update)
        outputs = _step(sig, module, bank, updates, reset, cells, 'observe', 'updated', lines)
        body = '\n'.join([*lines, 'updated ++ '+outputs])
        args = sig.inputs[:-1]+[('state', len(bank))]
        lean._definition('circuit', args, [('resultBits', len(bank)+sum(w for _,w in sig.outputs))], body)
        return dict(bits=len(bank), state=fields, visible=visible, reset=reset, body=body, clock=sig.clock)
    except Invalid:
        raise
    except (ValueError, KeyError, TypeError, IndexError, OverflowError, RecursionError,
            subprocess.TimeoutExpired) as exc:
        raise Invalid('Unsupported sequential import: '+str(exc)[:128]) from exc
