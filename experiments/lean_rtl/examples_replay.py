"""Cross-check an imported transducer on deterministic native RTL traces.

The execution screen does not prove equivalence. A refutation additionally
requires a fresh native replay and a Lean theorem at the concrete trace. For
reset-start traces that theorem quantifies over both arbitrary initial states.
"""
from pathlib import Path
import json
import random
import re
import subprocess
import tempfile

import dual_checks as check
import isolated
import mate_sim as sim
import proof_kernel as kernel
import select_import


def _need(ok, why):
    if not ok:
        raise check.Invalid(why)


def _traces(inputs, reset):
    """Each row is driven before the rising edge. All outputs sampled afterwards."""
    rng = random.Random(42)
    vectors = []
    for i in range(8):
        trace = []
        for t in range(16):
            row = {}
            for j, (n, w) in enumerate(inputs):
                mask = (1 << w) - 1
                seq = [0, mask, 1, 1 << (w - 1), mask >> 1, mask - 1]
                row[n] = seq[(i + t + j) % len(seq)] if i < 3 else rng.getrandbits(w)
            if reset is not None:
                pin, level = reset
                row[pin] = level if t == 0 or (i % 2 and t == 9) else 1 - level
            trace.append(row)
        vectors.append(trace)
    return vectors


def _definitions(sig, circuit, spec):
    inputs = sig.inputs[:-1]
    width = sum(w for _, w in sig.outputs)
    out = '_replay_word'
    while out in dict(inputs):
        out += '_'
    source = kernel._PRE
    for fn, transducer in (('circuit', circuit), ('spec', spec)):
        bits = transducer['bits']
        _need(type(bits) is int and 0 < bits <= 8192-width, 'invalid state width')
        source += kernel._definition(fn, inputs+[('state', bits)], [(out, bits+width)],
                                     transducer['body'])
    return source


def _execute(definitions, sig, cb, sb, traces):
    # Evaluate both transducers in one isolated process, keeping separate state.
    inputs = sig.inputs[:-1]
    width = sum(w for _, w in sig.outputs)
    params = ''.join(f' (BitVec.ofNat {w} row[{j + 1}]!)' for j, (_, w) in enumerate(inputs))
    source = definitions + f"""
def main : IO Unit := do
  let fin ← IO.getStdin
  let mut c := 0#{cb}
  let mut s := 0#{sb}
  repeat
    let line ← fin.getLine
    if line.isEmpty then break
    let row := (line.trimAscii.toString.splitOn " ").filterMap String.toNat?
    if row[0]! == 1 then
      c := 0#{cb}
      s := 0#{sb}
    let a := circuit{params} c
    let b := spec{params} s
    c := BitVec.extractLsb' {width} {cb} a
    s := BitVec.extractLsb' {width} {sb} b
    IO.println ("PAIR " ++ toString a.toNat ++ " " ++ toString b.toNat)
"""
    data = ''.join(str(int(i == 0)) + ''.join(f' {r[n]}' for n, _ in inputs) + '\n'
                   for trace in traces for i, r in enumerate(trace))
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work/'Eval.lean').write_text(source)
        proc = isolated.run([kernel._binary(), '-s65536', '--run', 'Eval.lean'],
                            cwd=work, timeout=25, input=data.encode())
    if proc.returncode or proc.stderr:
        sim.diagnostic(proc)
        raise check.Invalid('lean execution')
    result = []
    for line in proc.stdout.decode().splitlines():
        m = re.fullmatch(r'PAIR (\d+) (\d+)', line)
        _need(m, 'unexpected output')
        a, b = map(int, m.groups())
        _need(a.bit_length() <= cb+width and b.bit_length() <= sb+width, 'overflow')
        result.append((a,b))
    _need(len(result) == sum(map(len, traces)), 'incomplete execution')
    return result


def _native(top, sig, code, traces, reset, circuit):
    """Replay on original RTL, including an edge-free observation on async assertion."""
    inputs, outputs, clk = sig.inputs[:-1], sig.outputs, sig.clock
    bank = circuit.get('state')
    asynchronous = circuit.get('reset') is not None
    names = [(clk, 1)] + inputs + outputs
    _need(all(re.fullmatch(sim.rtlflow.IDENT, n) and n != 'dut' for n,_ in names),
          'invalid identifier')
    body = ['module stim_tb;']
    for n, w in names:
        kind = 'wire' if n in dict(outputs) else 'reg'
        body.append(f'{kind} [{w-1}:0] {n};')
    body.append(top + ' dut (' + ', '.join(f'.{n}({n})' for n,_ in names) + ');')
    body += ['initial begin', f'{clk}=0; #1;']
    fmt = ' '.join(f'{n}=%0d' for n,_ in outputs)
    args = ','.join(n for n,_ in outputs)
    observed_ports = list(outputs)
    if bank:
        _need(sum(w for _,w in bank)==circuit['bits']
              and all(re.fullmatch(sim.rtlflow.IDENT,n) and w>0 for n,w in bank),
              'invalid state mapping')
        name = '_rtl_state'
        while name in dict(names):
            name += '_'
        observed_ports.append((name,circuit['bits']))
        fmt += f' {name}=%0d'
        args += ',{' + ','.join(f'dut.{n}' for n,_ in bank) + '}'
    count = 0
    for trace in traces:
        if reset is None:
            # Only used for direct visible register banks from a common state.
            for n,_ in (bank or outputs):
                body.append(f'dut.{n}=0;')
            body.append('#1; if ({'+','.join(n for n,_ in outputs)+"} !== '0) $finish;")
        else:
            body.append(f'{reset[0]}={1-reset[1]}; #1;')
        for i, row in enumerate(trace):
            if i == 0 and reset is not None:
                _need(row[reset[0]] == reset[1], 'expected reset first')
            for n,w in inputs:
                body.append(f"{n}={w}'d{row[n]};")
            body.append('#1;')
            if asynchronous and row[reset[0]] == reset[1]:
                # Direct asynchronous constant reset, with identical stable data
                # before and after the following rising clock.
                body.append(f'$display("TEST_{count} {fmt}",{args});')
                count += 1
            body += [f'{clk}=1; #1;', f'$display("TEST_{count} {fmt}",{args});',
                     f'{clk}=0; #1;']
            count += 1
    body.append('$finish; end endmodule')
    signals = sim.Signals(top, inputs, observed_ports, [{}]*count, 0, '\n'.join(body))
    rows, err = sim.verilog(code, signals)
    _need(not err and rows and len(rows) == count, 'simulation')
    for row in rows:
        _need(all(type(row[n]) is int and 0 <= row[n] < (1 << w) for n,w in observed_ports),
              'unknown RTL output')
    observed = iter(rows)
    result = []
    for trace in traces:
        for row in trace:
            if asynchronous and row[reset[0]] == reset[1]:
                pre = next(observed)
                post = next(observed)
                _need(pre == post, 'async assertion did not reproduce')
            else:
                post = next(observed)
            value = check.packed(sig, post)
            if bank:
                value |= post[name] << sum(w for _,w in outputs)
            result.append(value)
    return result


def _refutation(defs, sig, cb, sb, prefix, actual, expected, arbitrary):
    """For the fixed inputs the outputs at this edge differ for every allowed start."""
    width = sum(w for _,w in sig.outputs)
    text = defs
    for name,bits in [('circuit',cb),('spec',sb)]:
        text += f'def trace_{name} (q : BitVec {bits}) : BitVec {width} :=\n'
        state = 'q'
        for i,row in enumerate(prefix):
            params = ''.join(f' {row[n]}#{w}' for n,w in sig.inputs[:-1])
            text += f'  let r{i} := {name}{params} {state}\n'
            state = f"(BitVec.extractLsb' {width} {bits} r{i})"
        text += f"  BitVec.extractLsb' 0 {width} r{len(prefix)-1}\n"
    binders = f' (c : BitVec {cb}) (s : BitVec {sb})' if arbitrary else ''
    c,s = ('c','s') if arbitrary else (f'0#{cb}',f'0#{sb}')
    tactic = ('unfold trace_circuit trace_spec circuit spec\n  bv_decide'
              if arbitrary else 'decide +kernel')
    text += (f'theorem verified{binders} : trace_circuit {c} = {actual}#{width} ∧ '
             f'trace_spec {s} = {expected}#{width} ∧ {actual}#{width} ≠ {expected}#{width} := by\n'
             f'  {tactic}\n#print axioms verified\n')
    _need(check.check_lean(text)[0], 'no trusted refutation')
    return text


def replay(folder, item, code, circuit, spec, reset):
    """Compare native output with both Lean functions. Unknown always means abstain."""
    try:
        sig = select_import.signature(item)
        top = sim.rtlflow.interface(item['header'])['top']
        _need(sig.clock and re.fullmatch(sim.rtlflow.IDENT, top), 'expected clock')
        _need(code and sim.prepare_dut(code, top) == code.strip()
              and re.findall(r'\bmodule\s+(\w+)',code)==[top]
              and not re.search(r'\b(initial|final|force|release|wait|fork)\b',code),
              'unsupported native code')
        width = sum(w for _, w in sig.outputs)
        cb,sb = circuit['bits'],spec['bits']
        ar = circuit.get('reset')
        if reset is None:
            _need(circuit['visible'] and spec['visible'] and cb == sb == width,
                  'unobservable initialization')
        else:
            pin, level = reset
            _need(dict(sig.inputs[:-1]).get(pin)==1 and type(level) is int
                  and level in (0,1), 'invalid reset')
        definitions = _definitions(sig,circuit,spec)
        if ar is not None:
            _need(reset is not None and len(ar)==3 and list(ar[:2])==list(reset)
                  and type(ar[2]) is int and 0 <= ar[2] < (1<<cb), 'wrong asynchronous reset')
        traces = _traces(sig.inputs[:-1],reset)
        native = _native(top,sig,code,traces,reset,circuit)
        values = _execute(definitions,sig,cb,sb,traces)
        mask = (1<<width)-1
        first = None
        pos = 0
        for trace in traces:
            for i,row in enumerate(trace):
                c,s = values[pos]
                if ar is not None and row[ar[0]] == ar[1]:
                    _need(c >> width == ar[2], 'imported reset state differs')
                observed = c if circuit.get('state') else c & mask
                _need(observed == native[pos], 'translation mismatch')
                if first is None and s & mask != native[pos] & mask:
                    first = trace[:i+1], native[pos-i:pos+1], s & mask
                pos += 1
        if first is None:
            return dict(status='matched',steps=pos)
        prefix,original,expected = first
        actual = original[-1] & mask
        repeated = _native(top,sig,code,[prefix],reset,circuit)
        _need(repeated==original, 'witness replay diverged')
        proof = _refutation(definitions,sig,cb,sb,prefix,actual,expected,reset is not None)
        def fields(value):
            result = {}
            for n,w in reversed(sig.outputs):
                result[n] = value & ((1<<w)-1)
                value >>= w
            return result
        witness = dict(rows=prefix,rtl=fields(actual),spec=fields(expected))
        folder = Path(folder)
        folder.mkdir(parents=True,exist_ok=True)
        check.put(folder/'TraceRefutation.lean',proof)
        check.put(folder/'trace_witness.json',json.dumps(witness,sort_keys=True)+'\n')
        return dict(status='counterexample',steps=pos,witness=witness)
    except (KeyError,IndexError,TypeError,ValueError,subprocess.TimeoutExpired) as exc:
        return dict(status='unknown',reason=str(exc)[:120])
