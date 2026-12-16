"""Checked BitVec expression evaluation and all-input Lean equivalence checks.

Only fixed-width combinational functions are compared. A successful proof
relates two expressions, not their natural-language intent or any RTL file.
"""
from functools import lru_cache
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import textwrap

import isolated


_IDENT = re.compile(r'[a-zA-Z_][a-zA-Z_0-9]*')
_NUMBER = r'(?:0[xX][a-fA-F0-9]+|0[bB][01]+|[0-9]+)'
_TOKEN = re.compile(
    rf"{_NUMBER}(?:#[0-9]+)?|[a-zA-Z_][a-zA-Z_0-9]*'?|"
    r"\s+|:=|[()!&|^~<>=+*%/:.\-≤≥≠¬∧∨⊕]+")
_WORDS = set("if then else true false BitVec Bool Nat decide not".split())
_METHODS = set(("extractLsb' extractLsb getLsbD getMsbD zeroExtend signExtend setWidth truncate "
                "ofBool ofNat ofInt toNat allOnes msb reverse replicate rotateLeft rotateRight "
                "shiftLeft sshiftRight ushiftRight slt ult sle ule sdiv smod srem udiv umod "
                "neg xor and or not add sub mul cpop").split())
_PRE = """import Std.Tactic.BVDecide
set_option linter.unusedVariables false
set_option maxHeartbeats 2000000
"""


def _binary():
    path = Path(os.environ['LEAN_BIN']).resolve(strict=True)
    if path.name != 'lean' or path.parent.name != 'bin':
        raise RuntimeError('Expected the Lean 4.36 executable from elan which lean')
    return path


def _width(inputs, outputs):
    ports = [*inputs,*outputs]
    if (not outputs or len({n for n,_ in ports})!=len(ports)
            or any(not _IDENT.fullmatch(n) or type(w) is not int or not 1 <= w <= 8192 for n,w in ports)
            or sum(w for _,w in outputs)>8192):
        raise ValueError('Invalid BitVec interface')
    return sum(w for _,w in outputs)


def _body(inputs, text):
    if not text or len(text)>40000:
        raise ValueError('Expected a BitVec expression')
    names = {'p_'+n:'p_'+n for n,_ in inputs}
    binding = None
    last = ''
    text = re.sub(r'--[^\n]*','',text)
    tokens = _TOKEN.findall(text)
    if ''.join(tokens)!=text:
        raise ValueError('Unsupported character in BitVec expression')
    chunks = []
    for tok in tokens:
        if tok.isspace():
            chunks.append(tok.replace('\t','  '))
            continue
        if tok == 'let':
            if binding is not None:
                raise ValueError('Invalid let binding')
            binding = ''
        elif binding == '':
            if not _IDENT.fullmatch(tok) or tok in _WORDS or tok.startswith('p_'):
                raise ValueError('Expected a fresh local name after let')
            binding = tok
            tok = 'local_'+tok
        elif tok == ':=' and binding is not None:
            names[binding] = 'local_'+binding
            binding = None
        elif tok[0].isalpha() or tok[0]=='_':
            if last.endswith('.') and tok in _METHODS:
                pass
            elif tok in names:
                tok = names[tok]
            elif tok not in _WORDS:
                raise ValueError('Unknown name in BitVec expression: '+tok)
        elif tok[0].isdigit():
            if len(tok)>2600 or ('#' in tok and int(tok.split('#')[1])>8192):
                raise ValueError('Oversized BitVec literal')
        elif '/-' in tok or '-/' in tok:
            raise ValueError('No block comments')
        chunks.append(tok)
        last = tok
    if binding is not None or not last:
        raise ValueError('Expected a complete expression')
    return textwrap.indent(textwrap.dedent(''.join(chunks).strip('\n')).strip('\n'),'  ')


def _definition(name, inputs, outputs, body):
    w = _width(inputs,outputs)
    args = ''.join(f' (p_{k} : BitVec {n})' for k,n in inputs)
    return f'def {name}{args} : BitVec {w} :=\n{_body(inputs,body)}\n'


def _diagnostic(s):
    return re.sub(r'\s+', ' ', s.strip())[:600]


def evaluate(inputs, outputs, body, rows):
    """Evaluate a pure Lean expression on the exact sequence of input rows."""
    try:
        source = _PRE+_definition('implementation',inputs,outputs,body)
    except ValueError as e:
        return None,str(e)
    args = ''.join(f' (BitVec.ofNat {w} row[{i}]!)' for i,(_,w) in enumerate(inputs))
    source += f"""
def main : IO Unit := do
  let fin ← IO.getStdin
  repeat
    let line ← fin.getLine
    if line.isEmpty then break
    let row := (line.trimAscii.toString.splitOn " ").filterMap String.toNat?
    let y := implementation{args}
    IO.println ("RESULT " ++ toString y.toNat)
"""
    data = []
    for row in rows:
        if any(type(row[k])!=int or row[k]<0 or row[k].bit_length()>w for k,w in inputs):
            raise ValueError('Input row does not match declared widths')
        data.append(' '.join(str(row[k]) for k,_ in inputs)+'\n')
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path/'Eval.lean').write_text(source)
        try:
            proc = isolated.run([_binary(),'-s65536','--run','Eval.lean'],cwd=path,
                                timeout=25,input=''.join(data).encode())
        except subprocess.TimeoutExpired:
            return None,'Lean evaluation timed out'
    log = proc.stdout.decode(errors='replace')
    if proc.returncode or proc.stderr:
        detail = _diagnostic(log + proc.stderr.decode(errors='replace'))
        if re.search(r'failed to create thread|no space left|cannot allocate memory|error while loading',detail,re.I):
            raise RuntimeError(detail)
        return None,detail or 'Lean evaluation failed'
    result = []
    for line in log.splitlines():
        if not re.fullmatch('RESULT [0-9]+',line):
            return None,_diagnostic(line) or 'Unexpected Lean output'
        val = int(line[7:])
        row = {}
        for name,w in reversed(outputs):
            row[name] = val & ((1<<w)-1)
            val >>= w
        result.append(row)
    if len(result)!=len(rows):
        return None,'Missing Lean output'
    return result,None


@lru_cache(maxsize=1)
def _proof_launcher():
    # Reuse the pinned isolation helper unchanged on disk. CaDiCaL needs
    # legacy stat and a fork; grant only the bundled solver as extra executable.
    source = Path(isolated.__file__).with_name('isolated_exec.c').read_text()
    for before,after in [('ALLOW(fstat),','ALLOW(stat), ALLOW(fstat),'),
                         ('restrict_syscalls(!strcmp(argv[2], "iverilog"), !strcmp(argv[2], "lean"));',
                          'restrict_syscalls(1, 1);')]:
        if source.count(before)!=1:
            raise RuntimeError('Unexpected isolation helper')
        source = source.replace(before,after)
    build = tempfile.TemporaryDirectory(prefix='proof-launch-')
    subprocess.run(['/usr/bin/gcc','-std=c11','-O2','-Wall','-Wextra','-Werror',
                    '-x','c','-','-o',build.name+'/proof'],check=True,input=source.encode(),
                   env={'PATH':'/usr/bin:/bin','TMPDIR':build.name})
    return build


def _check(source):
    lean = _binary()
    solver = lean.with_name('cadical').resolve(strict=True)
    build = _proof_launcher()
    cmd = [build.name+'/proof','25','lean','r'+str(lean.parents[1]/'lib'),'x'+str(solver),
           '--',str(lean),'-j1','-s65536','Proof.lean']
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as log:
        (Path(tmp)/'Proof.lean').write_text(source)
        env = dict.fromkeys(('HOME','TMP','TEMP','TMPDIR'),tmp)
        env.update(PATH='/usr/bin:/bin',LANG='C.UTF-8',LEAN_NUM_THREADS='1')
        with subprocess.Popen(cmd,cwd=tmp,env=env,stdin=subprocess.DEVNULL,stdout=log,
                              stderr=log,start_new_session=True) as child:
            try:
                child.wait(timeout=25)
            finally:
                try:
                    os.killpg(child.pid,signal.SIGKILL)
                except ProcessLookupError:
                    pass
        log.seek(0)
        text = log.read(8<<20).decode(errors='replace')
        if child.returncode==125 or re.search(r'failed to create thread|no space left|cannot allocate memory|error while loading',text,re.I):
            raise RuntimeError(_diagnostic(text))
        return child.returncode,text.strip()


def _unknown(detail):
    return dict(status='unknown',row=None,detail=_diagnostic(detail))


def _trusted(log):
    # In Lean 4.36 bv_decide checks LRAT certificates using native code.
    # Accept only the expected native checker and Lean's standard axioms.
    if log=="'verified' does not depend on any axioms":
        return True
    match = re.fullmatch(r"'verified' depends on axioms:\s*\[([^\]]*)\]",log)
    if not match:
        return False
    return all(x.strip() in {'propext','Classical.choice','Quot.sound'} or
               re.fullmatch(r'verified\._native\.bv_decide\.ax_[0-9_]+',x.strip())
               for x in match[1].split(','))


def prove(inputs, outputs, body, spec):
    """Prove equality for every input, or return only a concretely replayed counterexample."""
    try:
        d1 = _definition('implementation',inputs,outputs,body)
        d2 = _definition('specification',inputs,outputs,spec)
    except ValueError as e:
        return _unknown(str(e))
    args = ''.join(f' (p_{k} : BitVec {w})' for k,w in inputs)
    names = ''.join(f' p_{k}' for k,_ in inputs)
    source = _PRE+d1+d2+f"""
theorem verified{args} : implementation{names} = specification{names} := by
  unfold implementation specification
  bv_decide
#print axioms verified
"""
    try:
        rc,text = _check(source)
    except subprocess.TimeoutExpired:
        return _unknown('Lean proof timed out')
    if rc==0 and _trusted(text):
        return dict(status='proved',row=None,detail='Lean bv_decide')
    if 'The prover found a counterexample' not in text:
        return _unknown(text or 'Lean proof failed')
    row = dict.fromkeys((name for name,_ in inputs),0)
    for name,val,width in re.findall(r'(?m)^\s*p_(\w+)\s*=\s*(\d+)#(\d+)\s*$',text):
        if (name not in row or str(dict(inputs)[name])!=width or len(val)>2600 or
                int(val).bit_length()>int(width)):
            return _unknown('Unexpected counterexample variable')
        row[name]=int(val)
    x,err = evaluate(inputs,outputs,body,[row])
    if err:
        return _unknown(err)
    y,err = evaluate(inputs,outputs,spec,[row])
    if err:
        return _unknown(err)
    if x==y:
        return _unknown('Solver result did not reproduce a disagreement')
    return dict(status='counterexample',row=row,
                detail=_diagnostic(f'Reference {x[0]} and specification {y[0]} disagree'))
