"""A conservative extra route from native RTL to one Lean BitVec function.

Reuse the LiveHD process frontend and expression backend. The only graph
rewrites are local bit-vector identities with explicit guards. This module
never chooses between designs, opens a task archive or invokes a model.
"""
from dataclasses import replace
from functools import lru_cache
from itertools import count
from hashlib import sha256
import re
import subprocess

import dual_checks as check
from examples_import import _exclusive, _need, _num, _step
from livehd_import import livehd_import as live
from rtlflow import sv


def _clean(code):
    _need(isinstance(code, str) and 0 < len(code) <= 64000 and code.isascii(),
          'Expected ASCII RTL')
    # Reject escaped identifiers, preprocessor text and strings before
    # removing comments. Never ignore a tool directive as documentation.
    _need(not re.search(r'["\x60\\\x00\r]|\b(?:translate_(?:on|off)|full_case|'
                        r'parallel_case|synthesis\s+(?:on|off))\b', code, re.I),
          'Unsupported directive or escaped source')
    source = re.sub(r'//[^\n]*|/\*[\s\S]*?\*/', ' ', code).strip()
    _need(not re.search(r'\b(?:casex|casez|defparam|unique0?|priority)\b|'
                        r'\(\*(?!\s*\))|\b(?:tran|bufif|notif|cmos|nmos|pmos)\d*\b', source),
          'Unsupported attribute, wildcard, priority or switch semantics')
    return source


def verification_copy(item, code):
    """Extend the original top-name adapter only for ordinary comments."""
    import select_verify

    source = _clean(code)
    copy = select_verify.verification_copy(item, source)
    if source != code.strip():
        stimulus = check.sim.stimuli(item['header'], select_verify.pair.SEED)
        observed, err = check.sim.verilog(code, stimulus)
        _need(not err and check.sim.verilog(source, stimulus) == (observed, None),
              'Source changed during comment removal')
    return copy


def _source(code, sig):
    source = _clean(code)
    _need(check.rtl('```verilog\n' + source + '\n```').strip() == source,
          'Normalization changed the submitted RTL')
    tree = sv.SyntaxTree.fromText(source)
    _need(tree.root.kind == sv.SyntaxKind.ModuleDeclaration
          and not any(d.isError() for d in tree.diagnostics), 'Expected a standalone module')

    def guard(node):
        if node.kind == sv.SyntaxKind.Declarator and node.initializer is not None:
            _need(node.parent.kind in (sv.SyntaxKind.NetDeclaration, sv.SyntaxKind.ParameterDeclaration),
                  'Explicit power-on value')
        _need(node.kind != sv.SyntaxKind.HierarchyInstantiation, 'Submodule dependency')

    tree.root.visit(guard)
    # Incomplete sensitivity lists can disagree with the process graph.
    events = re.sub(r'@\s*(?:\*|\(\s*\*\s*\))', '', source)
    if sig.clock:
        events = re.sub(r'@\s*\(\s*posedge\s+' + re.escape(sig.clock) + r'\s*\)', '', events)
    _need('@' not in events, 'Unsupported event control')
    return source


def _parallel(p, drivers):
    """A case decoder may have an unreachable X default after process lowering."""
    w = len(p['Y'])
    _need(len(p['A']) == w and len(p['B']) == w * len(p['S']), 'Bad pmux shape')
    selects, data = [], []
    for i, bit in enumerate(p['S']):
        driver = drivers[bit]
        # Yosys groups multiple labels for the same arm with reduce_or.
        labels = driver['connections']['A'] if driver['type'] == '$reduce_or' else [bit]
        _need(0 < len(labels) <= 256 - len(selects), 'Excessive case labels')
        selects.extend(labels)
        data.extend(p['B'][i*w:(i+1)*w] * len(labels))
    _exclusive(selects, drivers)
    # The selectors compare the same word to distinct constants. Require
    # exact widths as well, even for apparently redundant case labels.
    for s in selects:
        pins = drivers[s]['connections']
        n = len(pins['A'])
        _need(0 < n <= 2048 and ('B' not in pins or len(pins['B']) == n),
              'Mismatched case width')
    pins = dict(p, S=selects, B=data)
    if 'x' in p['A']:
        _need(len(selects) == 1 << n, 'Uncovered case with unknown default')
        # Exactly one arm is selected for every binary control word.
        pins['A'] = data[:w]
    return pins


def _index_bound(drivers):
    """Conservative unsigned bounds, including zero-extended scaled offsets."""
    @lru_cache(maxsize=4096)
    def upper(bits):
        _need(0 < len(bits) <= 2048, 'Bad selector width')
        # Independent bit bounds are safe on concatenations and bus slices.
        limit = sum(1 << i for i, b in enumerate(bits) if b != '0')
        cell = drivers.get(bits[0])
        if not cell or bits != tuple(cell['connections']['Y']):
            return limit
        p = cell['connections']
        if any(_num(v) for k, v in cell['parameters'].items() if k.endswith('_SIGNED')):
            return limit
        kind = cell['type']
        if kind not in ('$pos', '$mul', '$add', '$and', '$mux', '$shl'):
            return limit
        a = upper(tuple(p['A']))
        if kind == '$pos':
            return min(limit, a)
        b = upper(tuple(p['B']))
        if kind == '$mul':
            val = a*b
        elif kind == '$add':
            val = a+b
        elif kind == '$and':
            val = min(a, b)
        elif kind == '$mux':
            val = max(a, b)
        else:
            val = a << min(b, len(bits))
        return min(limit, val)
    return upper


def _signed_operands(p, kind, out, fresh):
    """Sign-extend both sides before reusing unsigned LiveHD primitives."""
    relational = kind in ('$lt', '$le', '$gt', '$ge')
    if relational or kind in ('$eq', '$ne'):
        width = max(len(p['A']), len(p['B']))
    else:
        _need(kind in ('$add', '$sub', '$mul', '$and', '$or', '$xor'),
              'Unsupported signed operator')
        width = len(p['Y'])
    _need(0 < width <= 256, 'Unsupported signed width')
    q = dict(p)
    for name in ('A', 'B'):
        bus = p[name]
        _need(bus and all(type(b) is int or b in ('0','1') for b in bus),
              'Invalid signed argument')
        bits = bus[:width] + [bus[-1]] * max(0, width-len(bus))
        if relational:
            # Flipping both sign bits maps signed order to unsigned order.
            msb = next(fresh)
            out.append(dict(type='$not', connections=dict(A=[bits[-1]], Y=[msb])))
            bits[-1] = msb
        q[name] = bits
    return q


def _combinational(cells):
    """Lower a strict subset, retaining the original graph's wire numbers."""
    _need(len(cells) <= 512, 'Large process graph')
    allowed = {'$'+op for op in live.ALLOWED} | {
        '$shr', '$sshr', '$sshl', '$shiftx', '$pmux', '$pos', '$neg'}
    drivers = {}
    for cell in cells:
        _need(cell['type'] in allowed, 'Unsupported primitive ' + cell['type'])
        _need(all(type(b) is not int or b >= 0 for bus in cell['connections'].values()
                  for b in bus), 'Unexpected wire ID')
        for wire in cell['connections']['Y']:
            _need(type(wire) is int and wire not in drivers, 'Multiple drivers')
            drivers[wire] = cell
    upper = _index_bound(drivers)
    # JSON net identifiers are nonnegative. Reserve negative IDs locally.
    fresh = count(-1, -1)
    out = []
    for cell in cells:
        p, kind = cell['connections'], cell['type']
        signed = {k for k, v in cell['parameters'].items() if k.endswith('_SIGNED') and _num(v)}
        if kind == '$shiftx':
            # Out-of-range Verilog indices yield X, while Lean shifts insert
            # zeros. Convert only when every slice is statically in bounds.
            bound = upper(tuple(p['B']))
            _need('B_SIGNED' not in signed or bound < 1 << (len(p['B'])-1),
                  'Possibly negative index')
            _need(bound+len(p['Y']) <= len(p['A']), 'Possibly out-of-range slice')
            kind = '$shr'
        elif signed:
            _need(signed == {'A_SIGNED', 'B_SIGNED'}, 'Unsupported mixed signed operation')
            p = _signed_operands(p, kind, out, fresh)
        if kind == '$pmux':
            p = _parallel(p, drivers)
        _need(all(type(b) is int or b in ('0', '1') for bus in p.values() for b in bus),
              'Unknown or high-impedance connection')
        out.append(dict(cell, type=kind, connections=p))
    return out


def _model(sig, source):
    net = live.frontend(source, step=bool(sig.clock))
    _need(not net.get('memories') and not any(
        'init' in n.get('attributes', {}) for n in net['netnames'].values()),
        'Memory or initialized state')
    ports = net['ports']
    inputs = sig.inputs[:-1] if sig.clock else sig.inputs
    expected = [*inputs, *sig.outputs] + ([(sig.clock, 1)] if sig.clock else [])
    _need(set(ports) == {name for name, _ in expected} and len(ports) == len(expected)
          and sig.outputs, 'Changed port names')
    for name, width in expected:
        port = ports[name]
        _need(port['direction'] == ('output' if name in dict(sig.outputs) else 'input')
              and len(port['bits']) == width and 0 < width <= 2048
              and not port.get('upto') and not port.get('offset'),
              'Changed port declaration')
    if sig.clock:
        _need(sig.inputs[-1] == ('previous', sum(w for _, w in sig.outputs)),
              'Incorrect visible state')
        net = live.next_state(net)
    cells = _combinational(list(net['cells'].values()))
    # next_state has already cut every Q bit. In observation mode _step
    # expects a final private state argument, so supply an empty state.
    view = replace(sig, inputs=[*sig.inputs, ('', 0)])
    lines = []
    output = _step(view, net, [], {}, None, cells, 'observe', None, lines)
    # Parentheses keep all lets at the same indentation even when the
    # proof runner strips leading whitespace from the extracted RHS.
    body = '(\n  ' + '\n  '.join([*lines, output]) + ')'
    width = sum(w for _, w in sig.outputs)
    return f'def circuit{check.binders(sig)} : BitVec {width} := {body}\n'


def translate(folder, sig, code):
    """Like tri_import.translate. Retain exact submitted bytes and replay them."""
    folder.mkdir(exist_ok=True, parents=True)
    if not code:
        return dict(status='missing')
    try:
        source = _source(code, sig)
        model = _model(sig, source)
        rows = check.domain(sig)
        rtl_y, error = check.simulate(sig, code, rows)
        _need(not error and len(rtl_y) == len(rows) and
              all(v is not None for row in rtl_y for v in row.values()),
              'Native replay failed or returned undefined outputs')
        result = check.validate_translation(sig, rows, rtl_y, model)
    except (ValueError, KeyError, TypeError, IndexError, RecursionError,
            OverflowError, subprocess.TimeoutExpired) as exc:
        why = str(exc)[:1200]
        check.put(folder/'diagnostic.txt', why)
        return dict(status='untranslated', diagnostic=sha256(why.encode()).hexdigest())
    check.put(folder/'Design.sv', code)
    check.put(folder/'Circuit.lean', result)
    return dict(status='imported', route='livehd_guarded_step' if sig.clock else 'livehd_guarded',
                exhaustive=check.bits(sig) <= 8, design=sha256(code.encode()).hexdigest(),
                circuit=sha256(result.encode()).hexdigest())
