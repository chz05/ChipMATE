"""Combinational logic and visible-state synchronous RTL via Yosys JSON and the upstream LiveHD pass.lean backend.

The frontend maps unsigned Yosys word cells to typed LiveHD DesignScans.
The C++ helper builds LiveHD certificates and emits Lean expressions. Here we
wire those expressions together, preserving the declared input/output order.
"""
import argparse
from functools import lru_cache, reduce
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


def require(test, reason):
    if not test:
        raise ValueError(reason)


def frontend(source, step=False):
    # The caller also checks the generated RTL. Do not execute a preprocessor
    # directive, read external data or include any other design in the import.
    source = re.sub(r'//[^\n]*|/\*[\s\S]*?\*/', ' ', source)
    require(len(source) <= 64000 and source.isascii(), 'invalid source')
    if not step:
        require(not re.search(r'\b(?:posedge|always_ff)\b',source), 'unexpected clock edge')
    require(not re.search(r'["$#\x60\\\x00]|\b(?:initial|negedge|final|always_latch)\b',
                          source), 'only standalone untimed RTL is supported')
    require(not re.search(r"'[sS]?(?:[hHbBoOdD][0-9a-fA-F_]*)?[xXzZ?]", source),
            'unknown and wildcard literals are unsupported')
    require(re.findall(r'\bmodule\s+(\w+)', source) == ['TopModule'], 'expected one TopModule')
    command = ('read_verilog -sv -noopt Design.sv; hierarchy -check -top TopModule; '
               'proc; check -assert; write_json cells.json')
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        (work/'Design.sv').write_text(source)
        proc = subprocess.run(['yosys', '-q', '-p', command], cwd=work,
                              capture_output=True, timeout=15, text=True)
        if proc.returncode < 0 or re.search('out of memory|no space left|cannot allocate memory|'
                                             'disk quota exceeded|error while loading', proc.stderr, re.I):
            raise RuntimeError('RTL frontend infrastructure failure: ' + proc.stderr[-500:])
        require(proc.returncode == 0, 'RTL frontend failed: ' + proc.stderr[-500:])
        modules = json.loads((work/'cells.json').read_bytes())['modules']
    require(set(modules) == {'TopModule'}, 'unexpected extra modules')
    return modules['TopModule']


def next_state(module):
    """Expose the complete current register bank as a packed input.

    A netlist bit must be the Q pin of exactly one positive-edge register and
    also drive exactly one output bit. The corresponding D pin is the next bit.
    No assumption about the value of an uninitialized register is made.
    """
    ports = module['ports']
    require('previous' not in ports, 'reserved input name')
    clocks = [n for n,p in ports.items() if p['direction']=='input' and n in ('clk','clock')]
    require(len(clocks) == 1, 'expected one clock')
    clk = clocks[0]
    clock_bits = ports[clk]['bits']
    require(len(clock_bits)==1, 'expected a single bit clock')
    combinational, update = {}, {}
    for name, cell in module['cells'].items():
        if cell['type'] != '$dff':
            combinational[name] = cell
            continue
        pins = cell['connections']
        require(pins['CLK'] == clock_bits and int(str(cell['parameters']['CLK_POLARITY']),2)==1,
                'all registers must use the same rising edge')
        for q,d in zip(pins['Q'], pins['D'], strict=True):
            require(type(q) is int and q not in update, 'multiple register drivers')
            update[q] = d
    fields = [(n, p['bits']) for n,p in ports.items() if p['direction']=='output']
    # Yosys arrays are LSB-first. Our first output field is the most significant.
    bank = [bit for _,bus in reversed(fields) for bit in bus]
    require(bank and len(bank)==len(update) and set(bank)==set(update),
            'the output ports must be the complete register bank')
    cut = {n:p for n,p in ports.items() if n != clk and p['direction'] != 'output'}
    cut['previous'] = dict(direction='input',bits=bank)
    for n,bus in fields:
        cut[n] = dict(direction='output',bits=[update[bit] for bit in bus])
    return dict(module,ports=cut,cells=combinational)


@lru_cache(maxsize=512)
def template(op, width, widths):
    """Only numeric widths and a fixed operator name cross the C++ boundary."""
    emitter = os.environ['LIVEHD_EMITTER']
    request = ' '.join(map(str, (op, width, *widths))) + '\n'
    proc = subprocess.run([emitter], input=request, capture_output=True, timeout=5, text=True)
    require(proc.returncode == 0, 'LiveHD lowering failed: ' + proc.stderr[-500:])
    expr = proc.stdout.strip()
    # Inline the three LiveHD runtime helpers in the restricted Lean dialect.
    # The emitter is pinned. Refuse new or unrecognized forms.
    expr = re.sub(r'\(\(bv_zext (@\d+@)\) : BitVec (\d+)\)',
                  r'(BitVec.zeroExtend \2 \1)', expr)
    expr = expr.replace('bitvec_nonzero @0@', '(@0@ != 0#1)')
    if expr.startswith('(bool_to_bv1 ') and expr.endswith(')'):
        expr = '(if ' + expr[len('(bool_to_bv1 '):-1] + ' then 1#1 else 0#1)'
    require(not any(token in expr for token in ('bv_zext', 'bitvec_nonzero', 'bool_to_bv1')),
            'unexpected LiveHD runtime call')
    require(set(map(int, re.findall(r'@(\d+)@', expr))) == set(range(len(widths))),
            'unexpected LiveHD operands')
    return expr


def emit(op, width, *parts):
    expr = template(op, width, tuple(w for w, _ in parts))
    result = re.sub(r'@(\d+)@', lambda m: parts[int(m[1])][1], expr)
    require(len(result) <= 40000, 'expanded circuit too large')
    return width, result


def slice_bit(part, bit):
    width, expr = part
    return (1, f"(BitVec.extractLsb' {bit} 1 {expr})") if width > 1 else part


def concatenate(parts):
    require(parts, 'empty bit vector')
    if len(parts) == 1:
        return parts[0]
    require(sum(len(text) for _, text in parts) <= 40000, 'expanded wiring too large')
    return sum(w for w, _ in parts), '(' + ' ++ '.join(t for _, t in parts) + ')'


def primitive(op, width, deps):
    if op == 'mux':
        return emit('mux', width, deps['S'], deps['A'], deps['B'])
    a = deps['A']
    if op == 'not':
        return emit('not', width, a)
    if op.startswith('reduce_'):
        method = {'reduce_xor': 'xor', 'reduce_xnor': 'xor', 'reduce_bool': 'or',
                  'reduce_or': 'or', 'reduce_and': 'and'}[op]
        y = reduce(lambda x, z: emit(method, 1, x, z),
                   [slice_bit(a, i) for i in range(a[0])])
        return emit('not', 1, y) if op == 'reduce_xnor' else y
    if op == 'logic_not':
        return emit('eq', 1, a, (a[0], f'0#{a[0]}'))
    b = deps['B']
    if op in ('logic_and', 'logic_or'):
        return emit(op[6:], 1, *(primitive('reduce_bool', 1, {'A': x}) for x in (a, b)))
    if op in ('xnor', 'ne', 'le', 'ge'):
        inverse = {'xnor': 'xor', 'ne': 'eq', 'le': 'gt', 'ge': 'lt'}[op]
        return emit('not', width, emit(inverse, width, a, b))
    return emit(op, width, a, b)


ALLOWED = {'mux', 'not', 'and', 'or', 'xor', 'xnor', 'add', 'sub', 'mul', 'lt',
           'gt', 'le', 'ge', 'eq', 'ne', 'shl', 'logic_and', 'logic_or', 'logic_not',
           'reduce_and', 'reduce_or', 'reduce_bool', 'reduce_xor', 'reduce_xnor'}


def convert(module):
    """Wire numbers in the JSON are LSB-first. Lean concatenation is MSB-first."""
    by_bit = {}
    inputs, outputs = [], []

    def connect(bits, value):
        require(0 < len(bits) <= 256 and len(bits) == value[0], 'unsupported bus width')
        for i, wire in enumerate(bits):
            require(type(wire) is int and wire not in by_bit, 'multiple drivers')
            by_bit[wire] = (value, i)

    def wire(bits):
        require(0 < len(bits) <= 256, 'unsupported wire width')
        require(all(type(b) is int or b in ('0', '1') for b in bits), 'nonbinary value')
        pins = [by_bit[b] if type(b) is int else ((1, b + '#1'), 0) for b in bits]
        first = pins[0][0]
        if len(bits) == first[0] and all(p == (first, i) for i, p in enumerate(pins)):
            return first
        return concatenate([slice_bit(*p) for p in reversed(pins)])

    require(not module.get('memories'), 'memories unsupported')
    for name, port in module['ports'].items():
        require(re.fullmatch('[A-Za-z_][A-Za-z0-9_]*', name), 'bad port name')
        bits = port['bits']
        if port['direction'] == 'input':
            inputs.append(f' (p_{name} : BitVec {len(bits)})')
            connect(bits, (len(bits), 'p_' + name))
        else:
            require(port['direction'] == 'output', 'unsupported inout')
            outputs.append(bits)
    cells = list(module['cells'].values())
    require(len(cells) <= 256, 'too many cells')
    while cells:
        pending = []
        for cell in cells:
            require(cell['type'].startswith('$'), 'external cell or unexpanded instance')
            op = cell['type'][1:]
            require(op in ALLOWED, 'unsupported cell: ' + op)
            for name, value in cell['parameters'].items():
                if name.endswith('_SIGNED'):
                    require(not int(str(value), 2), 'signed operand')
            conns = cell['connections']
            args = {key: bits for key, bits in conns.items() if key != 'Y'}
            if not all(type(b) is str or b in by_bit for bus in args.values() for b in bus):
                pending.append(cell)
                continue
            deps = {key: wire(bits) for key, bits in args.items()}
            y = conns['Y']
            connect(y, primitive(op, len(y), deps))
        require(len(pending) < len(cells), 'cycle or missing driver')
        cells = pending
    parts = []
    for bits in outputs:
        # Keep even a wire-only output or a constant under LiveHD's typed resize.
        parts.append(emit('resize', len(bits), wire(bits)))
    width, body = concatenate(parts)
    require(len(body) <= 40000 and not re.search(r'\b[xz]#', body), 'unknown or oversized output')
    return f"def circuit{''.join(inputs)} : BitVec {width} := {body}\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('rtl', type=Path)
    parser.add_argument('lean', type=Path)
    parser.add_argument('--step', action='store_true')
    args = parser.parse_args()
    rtl = frontend(args.rtl.read_text(), args.step)
    model = convert(next_state(rtl) if args.step else rtl)
    args.lean.write_text(model)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f'LiveHD import failed: {exc}') from None
