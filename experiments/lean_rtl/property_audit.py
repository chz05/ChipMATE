"""Offline diagnostic for frozen VerilogEval runs. Never use reference results in repair."""
from pathlib import Path
import re
import subprocess
import tempfile


def _check_value(value, width):
    if type(value) is not int or not 0 <= value < (1 << width):
        raise ValueError('Expected an unsigned integer of the declared width')


def _bench(io, cases):
    inputs, outputs, clk = io['inputs'], io['outputs'], io['clock']
    if len(cases) > 12 or sum(len(c['inputs']) for c in cases) > 64:
        raise ValueError('Trace budget exceeded')
    if not outputs or any(p.array or p.kind not in ('in', 'out') or
                          not 1 <= p.width <= 256 or not re.fullmatch(r'\w+', p.name)
                          for p in [*inputs, *outputs] + ([clk] if clk else [])):
        raise ValueError('Unsupported interface')
    width = sum(p.width for p in outputs)
    declarations, driver, targets = ['module audit_tb;'], ['initial begin'], []
    for i, case in enumerate(cases):
        # A new instance per trace avoids leaking state between traces, even without reset.
        rows, expected = case['inputs'], case['expected']
        if len(rows) != len(expected) or not 1 <= len(rows) <= 20:
            raise ValueError('Invalid trace length')
        connections = []
        if clk:
            declarations.append(f'reg clk_{i} = 0;')
            connections.append(f'.{clk.name}(clk_{i})')
        for kind, ports, wire in [('in', inputs, 'reg'), ('out', outputs, 'wire')]:
            for j, port in enumerate(ports):
                name = f'{kind}_{i}_{j}'
                declarations.append(f'{wire} [{port.width-1}:0] {name};')
                connections.append(f'.{port.name}({name})')
        declarations.append(f"RefModule dut_{i}({', '.join(connections)});")
        packed = '{' + ', '.join(f'out_{i}_{j}' for j in range(len(outputs))) + '}'
        for t, (sample, target) in enumerate(zip(rows, expected)):
            if clk and t:
                # Advance state using the previous inputs before driving the next cycle.
                driver.append(f'clk_{i} = 1; #1; clk_{i} = 0;')
            for j, (value, port) in enumerate(zip(sample, inputs, strict=True)):
                _check_value(value, port.width)
                driver.append(f"in_{i}_{j} = {port.width}'h{value:x};")
            driver.append('#1;')
            if target is not None:
                _check_value(target, width)
                driver.append(f'$display("AUDIT %b", {packed});')
                targets.append(target)
    return '\n'.join(declarations + driver + ['$finish;', 'end', 'endmodule']), targets, width


def audit(task, io, cases, folder):
    """Compare concrete expectations against a trusted reference after selection and scoring."""
    result = dict(matched=0, mismatched=0, unknown=0, reason='')
    bench, targets, width = _bench(io, cases)
    if not targets:
        return result
    Path(folder).mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as work:
        (Path(work) / 'ref.sv').write_text(task['ref'])
        (Path(work) / 'audit.sv').write_text(bench)
        subprocess.run(['iverilog', '-g2012', '-s', 'audit_tb', '-o', 'audit.vvp',
                        'ref.sv', 'audit.sv'], cwd=work, check=True, timeout=15)
        text = subprocess.check_output(['vvp', 'audit.vvp'], cwd=work, text=True, timeout=15)
    outputs = re.findall(r'^AUDIT ([01xXzZ]+)$', text, re.MULTILINE)
    if len(outputs) != len(targets) or any(len(x) != width for x in outputs):
        raise RuntimeError('Missing or malformed reference observations')
    for bits, target in zip(outputs, targets):
        if re.search('[xXzZ]', bits):
            result['unknown'] += 1
        elif int(bits, 2) == target:
            result['matched'] += 1
        else:
            result['mismatched'] += 1
    return result
