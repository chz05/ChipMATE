"""Lean checks on combinational RTL and observable-state synchronous steps. This module has no benchmark reader."""
from dataclasses import dataclass
import random
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

import chipmate_v_compat as compat
import proof_kernel as lean
from proof_pilot import extract, sim


class Invalid(ValueError):
    """An artifact could not pass a required check."""


@dataclass
class Interface:
    inputs: list
    outputs: list
    clock: str | None


def interface(item):
    io = sim.rtlflow.interface(item['header'])
    inputs = [(p.name, p.width) for p in io['inputs']]
    outputs = [(p.name, p.width) for p in io['outputs']]
    if io['top'] != 'TopModule' or not outputs:
        raise Invalid('Expected a TopModule with outputs')
    if io['clock']:
        if 'previous' in dict(inputs):
            raise Invalid('Reserved port name')
        inputs.append(('previous', sum(w for _, w in outputs)))
    return Interface(inputs, outputs, io['clock'].name if io['clock'] else None)


def bits(sig):
    return sum(w for _, w in sig.inputs)


def unpack(sig, value):
    row = {}
    for n, w in reversed(sig.inputs):
        row[n] = value & ((1 << w) - 1)
        value >>= w
    return {n: row[n] for n, _ in sig.inputs}


def corners(sig):
    bound = 1 << bits(sig)
    return [unpack(sig, i) for i in sorted({0, bound // 2, max(0, bound // 2 - 1), bound - 1})]


def domain(sig):
    if bits(sig) <= 8:
        return [unpack(sig, i) for i in range(1 << bits(sig))]
    rng = random.Random(42)
    return corners(sig) + [unpack(sig, rng.getrandbits(bits(sig))) for _ in range(256)]


def quantify(sig):
    return '∀' + binders(sig) + ', ' if sig.inputs else ''


def simulate(sig, code, rows):
    # Drive a fresh pre-edge state for each transition. Only directly visible
    # output registers are eligible, never a guessed reset or hidden state.
    ins = sig.inputs[:-1] if sig.clock else sig.inputs
    ports = ins + sig.outputs
    decl = [f'{"reg" if (n,w) in ins else "wire"} [{w-1}:0] {n};' for n,w in ports]
    pins = [f'.{n}({n})' for n, _ in ports]
    if sig.clock:
        decl.append(f'reg {sig.clock};')
        pins.append(f'.{sig.clock}({sig.clock})')
    lines = ['module stim_tb;', *decl, 'TopModule dut (' + ','.join(pins) + ');', 'initial begin']
    for i, row in enumerate(rows):
        if sig.clock:
            lines.append(f'{sig.clock}=0; #1;')
            value = row['previous']
            for n, w in reversed(sig.outputs):
                lines.append(f"dut.{n}={w}'d{value & ((1 << w)-1)};")
                value >>= w
        lines.extend(f"{n}={w}'d{row[n]};" for n, w in ins)
        if sig.clock:
            state = ','.join(n for n,_ in sig.outputs)
            width = sum(w for _, w in sig.outputs)
            lines.append(f"#1; if ({{{state}}} !== {width}'d{row['previous']}) $finish;")
            lines.append(f'{sig.clock}=1;')
        fmt = ' '.join(n+'=%0d' for n,_ in sig.outputs)
        names = ','.join(n for n,_ in sig.outputs)
        lines.append(f'#1; $display("TEST_{i} {fmt}",{names});')
    lines.append('$finish; end endmodule')
    bench = sim.Signals('TopModule', ins, sig.outputs, rows, 0, '\n'.join(lines))
    return sim.verilog(code, bench)


def binders(sig):
    return ''.join(f' (p_{n} : BitVec {w})' for n, w in sig.inputs)


def arguments(sig):
    return ''.join(' p_' + n for n, _ in sig.inputs)


def packed(sig, values):
    x = 0
    for n, w in sig.outputs:
        x = (x << w) | values[n]
    return x


def put(path, text):
    if path.exists() and path.read_text() != text:
        raise RuntimeError('Frozen source changed: ' + str(path))
    path.write_text(text)


def expression(sig, raw):
    body = extract(raw)
    # A self-contained definition is accepted only if the signature is identical.
    body = body.removeprefix('def spec' + binders(sig) + ' : BitVec ' +
                             str(sum(w for _, w in sig.outputs)) + ' :=').strip()
    try:
        lean._definition('spec', sig.inputs, sig.outputs, body)
    except ValueError as e:
        raise Invalid(str(e)) from e
    return body


def values(sig, body, rows):
    outputs, err = lean.evaluate(sig.inputs, sig.outputs, body, rows)
    if err:
        raise Invalid(err)
    return outputs


def json_answer(text):
    """Take exactly one JSON block, or an unwrapped JSON response."""
    raw = text.strip().rsplit('</think>', 1)[-1].strip()
    blocks = re.findall(r'`{3}(?:json)?[ \t]*\r?\n(.*?)`{3}', raw, re.S|re.I)
    if len(blocks) == 1 and raw.count('```') == 2:
        raw = blocks[0]
    def unique(entries):
        obj = dict(entries)
        if len(obj) != len(entries):
            raise Invalid('Duplicate output field')
        return obj
    try:
        return json.loads(raw.removeprefix('<answer>').removesuffix('</answer>').strip(),
                          object_pairs_hook=unique)
    except ValueError:
        raise Invalid('Return exactly one JSON result') from None


def unpack_answer(sig, item):
    """Only lossless encodings. Never coerce strings, booleans or incomplete buses."""
    if type(item) is int:
        if not 0 <= item < 1 << sum(w for _,w in sig.outputs):
            raise Invalid('Packed output out of range')
        return item
    if isinstance(item,list):
        if all(isinstance(x,list) and len(x)==2 and isinstance(x[0],str) for x in item):
            mapping = dict(item)
            if len(mapping) != len(item):
                raise Invalid('Duplicate port')
            item = mapping
        elif len(item) == len(sig.outputs):
            item = dict(zip(dict(sig.outputs),item,strict=True))
    if not isinstance(item,dict) or set(item) != dict(sig.outputs).keys():
        raise Invalid('Expected one value per output port')
    if any(type(item[k]) is not int or not 0 <= item[k] < (1 << w) for k,w in sig.outputs):
        raise Invalid('Invalid per-port value')
    return packed(sig,item)


def boundary_values(sig, text):
    ys = json_answer(text)
    if not isinstance(ys, list) or len(ys) != len(corners(sig)):
        raise Invalid('Expected a JSON array with one packed integer per boundary case')
    return [unpack_answer(sig, y) for y in ys]


def check_lean(source):
    try:
        rc, log = lean._check(source)
    except subprocess.TimeoutExpired:
        return False, 'Lean proof timed out'
    return rc == 0 and lean._trusted(log), log.strip()


def sanity(folder, sig, spec, law, expected):
    """Check a separate exact mathematical law for all inputs and concrete boundary claims."""
    definition = lean._definition('spec', sig.inputs, sig.outputs, spec)
    prop = lean._definition('law', sig.inputs, sig.outputs, law)
    ys = values(sig, spec, domain(sig))
    ar = arguments(sig)
    width = sum(w for _, w in sig.outputs)
    tests = []
    for x, y in zip(corners(sig), expected, strict=True):
        args = ''.join(f' {x[n]}#{w}' for n, w in sig.inputs)
        tests.append(f'example : spec{args} = {y}#{width} := by decide')
    tactic = 'decide +kernel' if bits(sig) <= 8 else 'intros\n  unfold spec law\n  bv_decide'
    src = (lean._PRE + definition + prop + '\n'.join(tests) + '\n'
           + f'theorem verified : {quantify(sig)}spec{ar} = law{ar} := by\n'
           + f'  {tactic}\n#print axioms verified\n')
    put(folder/'Spec.lean', src)
    passed, log = check_lean(src)
    if not passed:
        raise Invalid(lean._diagnostic(log) or 'Unverified specification')
    return ys, definition


def rtl(text):
    code = compat.normalize(compat.pair.prompts.extract_verilog(text), 'TopModule')
    # Allow state only under the single-step importer.
    if (not code or re.findall(r'\bmodule\s+(\w+)', code) != ['TopModule']
            or len(re.findall(r'\bendmodule\b', code)) != 1
            or re.search(r'["$#]|\b(?:initial|final|always_latch|'
                         r'force|release|wait|fork|specify|tran|pullup|pulldown)\b|'
                         r"'[sS]?(?:[hHbBoOdD][0-9a-fA-F_]*)?[xXzZ?]", code)):
        raise Invalid('Use one synthesizable TopModule. Remove initial blocks and X/Z literals. No power-on value is assumed. Use concrete widths.')
    return code + '\n'


def translate(folder, sig, code, importers):
    """Exhaustive replay through 8 bits. Wider domains get boundary and random replay."""
    header = code.split(';', 1)[0] + ';'
    try:
        ports = sim.rtlflow.interface(header)
    except ValueError as e:
        raise Invalid('Bad module interface') from e
    if ((ports['clock'].name if ports['clock'] else None) != sig.clock
            or [(p.name, p.width) for p in ports['inputs']] != (sig.inputs[:-1] if sig.clock else sig.inputs)
            or [(p.name, p.width) for p in ports['outputs']] != sig.outputs):
        raise Invalid('Use exactly the requested names, port order and widths')
    put(folder/'Design.sv', code)
    rows = domain(sig)
    rtl_y, error = simulate(sig, code, rows)
    if error:
        raise Invalid('RTL simulation: ' + error[:420])
    if any(v is None for row in rtl_y for v in row.values()):
        raise Invalid('Unknown or undriven output in the RTL')
    errors = []
    for name, importer in importers:
        try:
            src = importer(folder, code)
            model = validate_translation(sig, rows, rtl_y, src)
        except (Invalid, subprocess.TimeoutExpired) as e:
            errors.append(name + ': ' + str(e)[:550])
            continue
        put(folder/'Circuit.lean', model)
        return rtl_y, model, name, errors
    raise Invalid(' | '.join(errors) or 'No supported importer')


def sparkle(folder, code, step=False):
    driver = Path(__file__).with_name('DualStep.lean' if step else 'DualImport.lean').resolve()
    env = dict(PATH='/usr/bin:/bin', LEAN_NUM_THREADS='1',
               LEAN_PATH=os.environ['DUAL_IMPORT'] + ':' +
               str(Path(os.environ['SPARKLE'])/'.lake/build/lib/lean'))
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work/'Design.sv').write_text(code)
        env.update(dict.fromkeys(('HOME', 'TMP', 'TEMP', 'TMPDIR'), tmp))
        proc = subprocess.run([lean._binary(), '-j1', '--run', driver, 'Design.sv', 'Circuit.lean'],
                              cwd=work, env=env, capture_output=True, timeout=50)
        if proc.returncode or not (work/'Circuit.lean').is_file():
            if not proc.stderr and proc.stdout:
                proc.stderr = proc.stdout
            detail = sim.diagnostic(proc)
            if 'object file' in detail or 'unknown module prefix' in detail:
                raise RuntimeError(detail)
            raise Invalid('Sparkle import: ' + detail[:450])
        src = (work/'Circuit.lean').read_text().strip()
    return src


def validate_translation(sig, rows, rtl_y, src):
    prefix = f'def circuit{binders(sig)} : BitVec {sum(w for _, w in sig.outputs)} :='
    if not src.startswith(prefix):
        raise Invalid('Interface changed during translation')
    body = src[len(prefix):].strip()
    try:
        definition = lean._definition('circuit', sig.inputs, sig.outputs, body)
    except ValueError as e:
        raise Invalid('Invalid translation: ' + str(e)) from e
    circuit_y = values(sig, body, rows)
    if circuit_y != rtl_y:
        raise Invalid('Imported definition and Icarus disagree during translation replay')
    return definition


def goal(sig):
    a = arguments(sig)
    return f'theorem verified : {quantify(sig)}circuit{a} = spec{a} := by'


def tactic(sig, text):
    """The model supplies the proof, never the theorem statement or assumptions."""
    script = extract(text).strip().removeprefix(goal(sig)).strip()
    if script.startswith('by\n') or script.startswith('by '):
        script = script[2:].strip()
    lines = [l.strip() for l in script.splitlines() if l.strip()]
    intro = 'intro' + arguments(sig)
    valid = [['decide +kernel'], [intro, 'rfl'], ['intros', 'rfl'], ['rfl']]
    for first in (['intros'], [intro], []):
        for middle in ('unfold circuit spec', 'unfold spec circuit'):
            valid.append([*first, middle, 'bv_decide'])
    if lines not in valid:
        raise Invalid('Use decide +kernel or intros then unfold circuit spec then bv_decide')
    return '\n'.join('  ' + line for line in lines)


def prove(folder, sig, circuit, spec, proof, rtl_y, spec_y):
    src = (lean._PRE + circuit + spec + '\n' + goal(sig) + '\n'
           + tactic(sig, proof) + '\n#print axioms verified\n')
    put(folder/'Proof.lean', src)
    ok, log = check_lean(src)
    # A tactic failure alone never counts as a functional counterexample.
    rows = domain(sig)
    differences = [(row, a, b) for row, a, b in zip(rows, rtl_y, spec_y, strict=True) if a != b]
    if ok:
        if differences:
            raise RuntimeError('A successful theorem contradicted the executed circuit')
        return None
    if not differences and 'The prover found a counterexample' in log:
        row = dict.fromkeys(dict(sig.inputs), 0)
        for n, v, w in re.findall(r'p_(\w+)\s*=\s*(\d+)#(\d+)', log):
            if n not in row or int(w) != dict(sig.inputs)[n] or int(v).bit_length() > int(w):
                raise Invalid('Invalid solver witness')
            row[n] = int(v)
        a, b = (values(sig, definition.split(':=', 1)[1].strip(), [row])[0]
                for definition in (circuit, spec))
        if a != b:
            differences.append((row, a, b))
    if not differences:
        raise Invalid(log or 'Proof inconclusive')
    row, a, b = differences[0]
    again, err = simulate(sig, (folder/'Design.sv').read_text(), [row])
    if err or again != [a]:
        raise Invalid('Witness does not reproduce on the original RTL')
    return dict(inputs=row, rtl=a, spec=b)
