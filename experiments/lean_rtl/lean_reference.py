"""Executable Lean 4 reference for ChipMATE's paired behavioral checks.

The public interface supplies unsigned words. The caller includes any reset
warmup in rows, strips the clock, and discards the warmup outputs afterwards.
Each simulation starts with empty state and has one output row per input row.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import isolated


_PRELUDE = """set_option linter.unusedVariables false

def reg (s : List Nat) (k : Nat) : Nat := s[k]?.getD 0
"""

_EXAMPLE = """def step (s : List Nat) (i_reset i_d : Nat) : List Nat × List Nat :=
  let old := reg s 0
  let q := if i_reset = 1 then 0 else (old + i_d) &&& 255
  ([q], [q])"""


def _args(inputs):
    names = ['i_' + re.sub(r'[^A-Za-z0-9_]', lambda m: f'_x{ord(m[0]):x}_', name)
             for name, _ in inputs]
    if len(set(names)) != len(names):
        raise ValueError('Ambiguous Lean port names')
    return names


def build_prompt(question, inputs, outputs, turn, previous, feedback):
    names = _args(inputs)
    args = ' (' + ' '.join(names) + ' : Nat)' if names else ''
    mapping = ', '.join(f'{name} -> {arg} [{width}]'
                        for (name, width), arg in zip(inputs, names)) or 'none'
    out_names = ', '.join(f'{name} [{width}]' for name, width in outputs)
    text = f"""Implement an executable Lean 4 reference model of the specified hardware.
Return one complete def step in a single ```lean block. Only Lean core is available.
Write a pure function. Omit imports, IO, proofs, additional declarations and test code.

Each call consumes the current inputs once. For sequential logic one call is a rising
edge. Read all old registers first, then return the updated registers and the outputs
visible immediately after that edge. Follow the specified reset polarity and priority.
State s is a list of arbitrary-precision unsigned integers, initially []. The supplied
function reg s k reads register k (zero-based), defaulting to 0 if missing. Keep the
same register order each cycle. For combinational logic return ([], [outputs]).

Every input and output is a Nat, including single-bit ports. Match each width explicitly.
Use &&&, |||, ^^^, <<<, >>> for bit operations. Use (x &&& ((1 <<< w) - 1)) to
keep w bits. Nat subtraction saturates, so add 2^w before subtracting for wraparound.
Use if x = 1 then ... else ... for a 1-bit condition.

Example for an 8-bit accumulator with one output and active-high reset:
```lean
{_EXAMPLE}
```

Hardware specification:
{question}

Widths in bits are shown in square brackets.
Inputs supplied to step (clock implicit): {mapping}.
Return (nextState, [output values]) with exactly {len(outputs)} values in this order:
{out_names}.
Use this exact declaration and complete its body:
def step (s : List Nat){args} : List Nat × List Nat :=
"""
    if turn > 0:
        if previous:
            text += f'\nPrevious attempt:\n```lean\n{previous}\n```\n'
        if feedback:
            text += f'\nCross-verification feedback:\n{feedback}\n'
        text += ('Check the specification carefully. Either agent can be wrong. '
                 'Return the full step function even when unchanged.\n')
    return text


def extract(response):
    """Read the final Lean block or a bare step definition."""
    body = (response or '').rsplit('</think>', 1)[-1].rsplit('<answer>', 1)[-1]
    body = body.split('</answer>', 1)[0].strip()
    blocks = re.findall(r'```(?:lean4?)?[ \t]*\r?\n(.*?)```', body, re.S | re.I)
    if blocks:
        return blocks[-1].strip()
    return body if re.match(r'def\s+step\b', body) and '```' not in body else ''


# These filters enforce the intended function format. The runtime isolation
# boundary is isolated.run, including during elaboration of the submitted code.
_FORBIDDEN = re.compile(
    r'#(?!\[|\d)|[@"`«»]|\b(?:IO|EIO|BaseIO|ST|System|Lean|unsafe|sorry|admit|axiom|opaque|'
    r'initialize|builtin_initialize|import|def|instance|structure|class|inductive|'
    r'set_option|run_meta|run_elab|syntax|macro|elab|theorem|attribute|namespace|'
    r'open|export|section|partial|noncomputable|dbgTrace|dbgSleep|dbg_trace)\b')


def _source(code, inputs):
    # Erase comments before checking for additional commands. Strings are not
    # part of this interface. Reject nested/unfinished block comments.
    code = re.sub(r'--[^\n]*', '', code)
    code = re.sub(r'/-.*?-/', ' ', code, flags=re.S).strip()
    match = re.match(r'def\s+step\b', code)
    if not match or '/-' in code or '-/' in code or _FORBIDDEN.search(code[match.end():]):
        return None
    args = ' '.join(f'({arg} := row[{j}]!)' for j, arg in enumerate(_args(inputs)))
    return f"""{_PRELUDE}
{code}

def main : IO Unit := do
  let fin ← IO.getStdin
  let mut s : List Nat := []
  repeat
    let line ← fin.getLine
    if line.isEmpty then break
    let row := (line.trimAscii.toString.splitOn " ").filterMap String.toNat?
    let (nextState, ys) : List Nat × List Nat := step s {args}
    IO.println ("ROW " ++ String.intercalate " " (ys.map toString))
    s := nextState
"""


def _stdin(inputs, rows):
    lines = []
    for row in rows:
        words = []
        for name, width in inputs:
            value = row[name]
            if type(value) is not int or value < 0 or value.bit_length() > width:
                raise ValueError(f'Invalid stimulus for {name}')
            words.append(str(value))
        # Even a module without inputs advances one step per newline.
        lines.append(' '.join(words) + '\n')
    return ''.join(lines).encode()


def simulate(code, inputs, outputs, rows):
    """Run one independent trajectory. Return (output rows, None) or (None, error)."""
    source = _source(code, inputs)
    if not source:
        return None, 'Expected a single pure def step. The helper reg is already supplied.'
    binary = os.environ.get('LEAN_BIN') or shutil.which('lean')
    if not binary or Path(binary).resolve().name != 'lean':
        raise RuntimeError('Set LEAN_BIN to the executable from elan which lean')
    with tempfile.TemporaryDirectory() as directory:
        cwd = Path(directory)
        (cwd / 'Ref.lean').write_text(source)
        try:
            cp = isolated.run([binary, '--run', 'Ref.lean'], cwd=cwd, timeout=30,
                              input=_stdin(inputs, rows))
        except subprocess.TimeoutExpired:
            return None, 'Lean execution timed out'
    log = cp.stdout.decode(errors='replace').splitlines()
    err = cp.stderr.decode(errors='replace')
    if cp.returncode or 'PANIC' in err:
        detail = '\n'.join([line for line in log if not line.startswith('ROW ')] + [err])
        if re.search(r'no space left|cannot allocate memory|failed to create thread|'
                     r'no such file or directory|cannot open shared object', detail, re.I):
            raise RuntimeError(f'Lean infrastructure failure: {detail[:800]}')
        # A Lean panic can return status zero with fallback values. Do not
        # accept those values or include local backtrace paths in feedback.
        detail = detail.partition('backtrace:')[0].strip()
        return None, f'Lean failed (exit {cp.returncode}): {detail[:800]}'
    names = [name for name, _ in outputs]
    result = []
    for line in log:
        if not line.startswith('ROW '):
            continue
        words = line.split()[1:]
        if len(words) != len(names):
            return None, f'Expected {len(names)} output values, received {len(words)}'
        try:
            result.append(dict(zip(names, map(int, words))))
        except ValueError:
            return None, 'Invalid or oversized output integer'
    if len(result) != len(rows):
        return None, f'Expected {len(rows)} output rows, received {len(result)}'
    return result, None
