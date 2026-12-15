"""RTLLM v2.0 via the ChipMATE differential testbench. See DATA.md."""
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data' / 'rtllm'
sys.path.insert(0, str(ROOT.parents[1]))
from paper_repro.rtllm.rtllm_framework import synth_tb

MODULE = re.compile(r'\bmodule\s+(\w+)\s*(#\s*\([^()]*\))?\s*\(([^();]*)\)\s*;')
DECL = re.compile(r'((?:input|output)\s+(?:(?:reg|wire)\b\s*)?(?:\[[^\]]+\]\s*)?)?(\w+)')


def _ports(declarations):
    """Expand 'input [7:0] a, b' to make both directions and widths explicit."""
    ports = {}
    current = None
    for field in declarations.split(','):
        match = DECL.fullmatch(field.strip())
        if not match:
            raise ValueError(f'Bad field {field!r}')
        current = match[1] or current
        if current is None or match[2] in ports:
            raise ValueError(f'Ambiguous field {field!r}')
        ports[match[2]] = ' '.join(current.split())
    return ports


def _interface(ref, ref_top, top):
    code = re.sub(r'//[^\n]*|/\*.*?\*/', ' ', ref, flags=re.S)
    declaration = next(m for m in MODULE.finditer(code) if m[1] == ref_top)
    params = ' '.join((declaration[2] or '').split())
    fields = declaration[3]
    if re.search(r'\binput\b|\boutput\b', fields):
        ports = _ports(fields)
    else:
        # Older Verilog uses an ordered list then declares each group separately.
        body = code[declaration.end():].split('endmodule', 1)[0]
        groups = re.findall(r'\b(?:input|output)\b[^;]+(?=;)', body)
        declared = _ports(','.join(groups))
        ports = {name.strip(): declared[name.strip()] for name in fields.split(',')}
        if ports.keys() != declared.keys():
            raise ValueError(f'Inconsistent interface on {top}')
    port_list = ', '.join(f'{decl} {name}' for name, decl in ports.items())
    prefix = f'module {top}' + (f' {params}' if params else '')
    return f'{prefix} ({port_list});'


def _make_task(info):
    directory = DATA/'source'/info['directory']
    spec = (directory/'design_description.txt').read_bytes()
    ref = (directory/info['reference']).read_bytes()
    if hashlib.sha256(spec + b'\0' + ref).hexdigest() != info['sha256']:
        raise ValueError(f"RTLLM data changed for {info['id']}")
    header = _interface(ref.decode(), info['ref_top'], info['top'])
    return dict(id=info['id'], question=spec.decode(), header=header,
                _reference=str(directory/info['reference']), _ref_top=info['ref_top'])


def tasks():
    """The 33 tasks selected by the released ChipMATE testbench eligibility check."""
    manifest = json.loads((DATA/'manifest.json').read_text())
    return [_make_task(info) for info in manifest['chipmate']]


def extra_tasks():
    """The 17 other RTLLM v2.0 problems. Report separately from the 33."""
    manifest = json.loads((DATA/'manifest.json').read_text())
    return [_make_task(info) for info in manifest['extra']]


def _testbench(header):
    # ChipMATE understands literal ranges but not #(parameter ...) or expressions.
    m = MODULE.fullmatch(header)
    params = dict(re.findall(r'parameter\s+(\w+)\s*=\s*(\d+)', m[2] or ''))

    def resolve(match):
        base, mult, offset = match.groups()
        n = int(params.get(base, base)) * int(mult or '1') - int(offset or '0')
        return f'[{n}:'

    fields = re.sub(r'\[\s*(\w+)\s*(?:\*\s*(\d+))?\s*(?:-\s*(\d+))?\s*:', resolve, m[3])
    ports = _ports(fields)
    # synth_tb treats ALL 'clk'/'clock' connections as the clock input. Alias
    # outputs while generating the TB and restore the original named connections.
    aliases = {}
    for name, decl in ports.items():
        if decl.startswith('output') and name in ('clk', 'clock'):
            aliases[name] = 'observed_' + name
        elif decl.startswith('input') and name in ('Clk', 'CLK', 'CLK_in'):
            aliases[name] = 'clk'
        elif decl.startswith('input') and name in ('Rst', 'RST'):
            aliases[name] = 'rst'
    fields = ', '.join(f'{decl} {aliases.get(name, name)}' for name, decl in ports.items())
    tb = synth_tb(f'module {m[1]} ({fields});')
    for orig, alias in aliases.items():
        tb = tb.replace(f'.{alias}(', f'.{orig}(')
    if 'input EN' in fields and 'Rst' in aliases:
        # The LIFO samples its reset only while enabled.
        tb = tb.replace('  EN=0;', '  EN=1;')
    for name, decl in ports.items():
        # The two modules must both be connected, and all outputs compared.
        if tb.count(f'.{name}(') != 2:
            raise ValueError(f'Lost TB connection {name}')
        signal = aliases.get(name, name)
        if decl.startswith('output') and f'({signal}_ref !== {signal}_dut)' not in tb:
            raise ValueError(f'Lost TB comparison {name}')
    return tb


def score(task, design, dest):
    """Run ChipMATE's generated bench and save the exact sources and transcripts."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    if not design.strip():
        return 'no_code'
    ref = Path(task['_reference']).read_text()
    ref, count = re.subn(r'(?m)^(\s*module\s+)' + re.escape(task['_ref_top']) + r'\b',
                         r'\1RefModule', ref, count=1)
    if count != 1:
        raise ValueError('Missing RTLLM reference module')
    top = MODULE.fullmatch(task['header'])[1]
    dut, count = re.subn(r'(?m)^(\s*module\s+)' + re.escape(top) + r'\b',
                         r'\1DUTModule', design, count=1)
    if count != 1:
        (dest/'compile.log').write_text(f'Missing candidate top {top}\n')
        return 'compile_fail'
    timescale = '`timescale 1ns/1ps\n'
    (dest/'dut.sv').write_text(timescale + dut)
    (dest/'ref.sv').write_text(timescale + ref)
    (dest/'tb.sv').write_text(_testbench(task['header']))
    try:
        for log, command in (
            ('compile.log', ['iverilog', '-g2012', '-o', 'sim.vvp', '-s', 'tb', 'dut.sv', 'ref.sv', 'tb.sv']),
            ('sim.log', ['vvp', '-n', 'sim.vvp'])
        ):
            with (dest/log).open('w') as stream:
                rc = subprocess.run(command, cwd=dest, stdout=stream, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, timeout=30).returncode
            if rc:
                return 'compile_fail' if log == 'compile.log' else 'simulation_fail'
    except subprocess.TimeoutExpired:
        with (dest/log).open('a') as stream:
            stream.write('Timeout after 30s\n')
        return 'timeout'
    output = (dest/'sim.log').read_text(errors='replace').splitlines()
    if 'TIMEOUT' in output:
        return 'timeout'
    if 'Mismatches: 0 in 200 samples' in output and 'STRICT_PASS' in output:
        return 'pass'
    return 'mismatch'
