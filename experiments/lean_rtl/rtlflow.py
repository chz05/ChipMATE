"""Restricted Sparkle and historical CKTLean front ends with a common RTL adapter."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import os
import re
import subprocess
import sys
import textwrap

ROOT = Path(__file__).resolve().parent
import pyslang as sv

TOOLCHAINS = {
    'sparkle': dict(compiler='Verilean/sparkle', compiler_version='0.2.2',
                    revision='b50e1bbdd64a9a04795e3b9975c0ee7985616fa5',
                    lean='4.36.0', exact_signature=True),
    'cktlean': dict(compiler='menik1126/NL2Chip',
                    revision='5f068aa54182642d5b2d7d89226ae2b37a795708',
                    lean='4.28.0-rc1', exact_signature=False),
}
SPARKLE_PRELUDE = """import Sparkle.Compiler.Elab
open Sparkle.Core.Domain
open Sparkle.Core.Signal
"""
PRELUDE = """import cktlean
open cktlean.Core.Domain
open cktlean.Core.Signal
"""
IDENT = r'[A-Za-z_][A-Za-z0-9_]*'
CLOCK = re.compile(r'(?:clk|clock|[is]_clk|clk_i|clk_in|i_clock|sys_clk|aclk|clk_a|clka|pclk|clk_?1|clk100mhz|ap_clk|clk_sys|hclk|w_?clk|clk_fast|axi_aclk|i_capture_pulse)', re.I)


@dataclass(frozen=True)
class Port:
    name: str
    kind: str
    width: int
    array: tuple = ()

    @property
    def lean(self):
        return 'p_' + self.name

    def pieces(self):
        return [f'{self.name}[{i}]' for i in self.array] or [self.name]

    def expr(self):
        return '{' + ', '.join(self.pieces()) + '}' if self.array else self.name


def ports(header):
    # Only a declaration, never a module body. Parse parameterized/legacy interfaces too.
    if len(header) > 65536 or re.search(r'`(?:include|define)|\bendmodule\b|\$(?:readmem|system)', header):
        raise ValueError("Unsafe declaration")
    comp = sv.Compilation()
    comp.addSyntaxTree(sv.SyntaxTree.fromText(header+'\nendmodule\n'))
    tops = comp.getRoot().topInstances
    if len(tops) != 1:
        raise ValueError('Expected one top')
    direction = {sv.ArgumentDirection.In: 'in', sv.ArgumentDirection.Out: 'out',
                 sv.ArgumentDirection.InOut: 'inout'}
    result = []
    for s in tops[0].body.portList:
        if not re.fullmatch(IDENT, s.name) or not 0 < s.type.bitstreamWidth <= 1048576:
            raise ValueError(f'Bad port {s.name} {s.type}')
        indices = ()
        if s.type.isUnpackedArray:
            r = s.type.fixedRange
            step = 1 if r.left <= r.right else -1
            indices = tuple(range(r.left, r.right + step, step))
        result.append(Port(s.name, direction[s.direction], s.type.bitstreamWidth, indices))
    if not result or not any(p.kind == 'out' for p in result):
        raise ValueError('Missing output')
    errors = [str(d.code) for d in comp.getAllDiagnostics() if d.isError()]
    if errors:
        raise ValueError(f'Invalid declaration {errors[:4]}')
    return tops[0].name, result


def interface(header):
    header = re.sub(r'//[^\n]*|/\*[\s\S]*?\*/', ' ', header).strip()
    # Instance outputs drive wires. Strip storage classes in the adapter only.
    header = re.sub(r'\breg\b', 'wire', header)
    top, pp = ports(header)
    inputs = [p for p in pp if p.kind != 'out']
    clock = next((p for p in inputs if p.width == 1 and CLOCK.fullmatch(p.name)), None)
    if clock:
        inputs.remove(clock)
    outputs = [p for p in pp if p.kind == 'out']
    # Bidirectional buses are inputs plus (enable, data) in the return value.
    for p in pp:
        if p.kind == 'inout':
            outputs.extend([Port(p.name+'_oe', 'enable', 1), Port(p.name+'_drive', 'drive', p.width)])
    width = sum(p.width for p in outputs)
    args = ''.join(f' ({p.lean} : Signal dom (BitVec {p.width}))' for p in inputs)
    signature = f'def leanCircuit {{dom : DomainConfig}}{args} : Signal dom (BitVec {width}) :='
    return dict(top=top, header=header, inputs=inputs, outputs=outputs, clock=clock, signature=signature)


GUIDE = """Write a synthesizable CKTLean hardware definition body. Respond with ONE lean code block, only the expression after :=. No theorem, no Verilog, no imports, commands, comments, helpers, IO, tools or prose.
All inputs are signals of BitVec W, even for W=1. Use exactly the names in the signature, prefixed p_. Return a single Signal dom (BitVec totalWidth). Pack outputs in the requested MSB to LSB order using ++.
Use only the following Lean operations. Write let bindings on separate lines, then one final expression.
- Signal.pure 3#8 is constant 3 of width 8. Write literals as decimal N#W. For a standalone let constant use Signal.lit dom 3#8.
- Equal-width signals: + - * % &&& ||| ^^^ ~~~ <<< >>>. Example: (p_word >>> 2#8) &&& 7#8. Use ++ for concatenation, MSB first.
- Signal.map (BitVec.extractLsb' 2 3) p_word takes bits [4:2] (start, length). Signal.cast (outW := 12) p_word zero extends or truncates; Signal.signExtend (outW := 12) p_word sign extends.
- Signal.mux (p_flag === 1#1) p_left p_right chooses left when flag is 1. Conditions must be Bool signals. Compare via === or Signal.ult p_a p_b or Signal.slt p_a p_b. Convert Bool to a bit using Signal.mux cond (Signal.pure 1#1) (Signal.pure 0#1).
- For a register use Signal.registerNoReset 0#8 p_word (width 8). Clock is implicit. Implement reset explicitly with a mux in the next-state logic, respecting reset polarity. Only use registers for sequential logic.
- Feedback example (5-bit accumulator):
  let acc := Signal.loop fun (q : Signal dom (BitVec 5)) =>
    let n := Signal.mux (p_clear === 1#1) (Signal.pure 0#5) (q + p_delta)
    Signal.registerNoReset 0#5 n
  acc
- Signal.loop must return a registered signal. No recursion, lists or iteration. Use concrete widths, fully unroll small repetitions. Use an expression even for complex questions. Do not output the function signature."""


SPARKLE_GUIDE = (GUIDE.replace('CKTLean', 'Sparkle')
    .replace('Signal.registerNoReset', 'Signal.register')
    .replace('+ - * % &&&', '+ - * &&&')
    .replace("Signal.map (BitVec.extractLsb' 2 3)", "Signal.map (fun x => BitVec.extractLsb' 2 3 x)")
    .replace('Signal.cast (outW := 12)', 'Signal.map (fun x => BitVec.zeroExtend 12 x)')
    .replace('Signal.signExtend (outW := 12)', 'Signal.map (fun x => BitVec.signExtend 12 x)'))


def prompt(spec, io, compiler='sparkle', *, tutorial=True):
    guide, language = (SPARKLE_GUIDE, 'Sparkle') if compiler=='sparkle' else (GUIDE, 'CKTLean')
    if compiler == 'sparkle' and tutorial:
        from sparkle_tutorial import TUTORIAL
        guide += '\n\n' + TUTORIAL
    order = ', '.join(f'{p.name} ({p.width} bits)' for p in io['outputs'])
    clock = io['clock'].name if io['clock'] else 'none'
    extra = (' The inout bus is read as an input. Return its drive enable and drive data last.'
             if any(p.kind=='drive' for p in io['outputs']) else '')
    return f"""{guide}

Hardware specification:
{spec.strip()}

Target interface, using default parameter widths:
{io['header']}
Implicit clock: {clock}. Packed result, MSB first: {order}.{extra}
Translate the above Verilog specification into {language}. Regardless of requested output language in the original task, return only the Lean body after := for:
{io['signature']}
"""


# Closed vocabulary for Lean terms: no command names, tactics, quotation, paths,
# attribute syntax, strings, user-defined functions or arbitrary qualified names.
WORDS = set("""let fun dom Signal BitVec Bool true false outW inW
Signal.mux Signal.pure Signal.lit Signal.cast Signal.signExtend Signal.loop
Signal.map BitVec.extractLsb' Signal.slt Signal.sle Signal.sgt Signal.sge
Signal.ult Signal.ule Signal.ugt Signal.uge Signal.ashr Signal.udiv Signal.sdiv
Signal.beq Signal.registerNoReset Signal.register Signal.registerNeg""".split())
SPARKLE_WORDS = (WORDS - {
    'Signal.cast', 'Signal.signExtend', 'Signal.registerNoReset', 'Signal.registerNeg',
    'Signal.ugt', 'Signal.uge', 'Signal.sgt', 'Signal.sge', 'Signal.udiv', 'Signal.sdiv'
}) | {'BitVec.zeroExtend', 'BitVec.signExtend', 'BitVec.setWidth'}
RESERVED = set("""by sorry admit axiom syntax elab macro unsafe partial import export where do
deriving instance noncomputable mutual theorem def opaque abbrev open set_option run_cmd
initialize builtin_initialize example notation namespace section end command match
termination_by decreasing_by rec evaluate IO tactic private protected""".split())
TOKEN = re.compile(r"\s+|[0-9]{1,1024}#[0-9]{1,7}|[0-9]{1,7}|[A-Za-z_][A-Za-z_0-9']*(?:\.[A-Za-z_][A-Za-z_0-9']*)*|:=|=>|===|<<<|>>>|\+\+|&&&|\|\|\||\^\^\^|~~~|[():+*%\-]")


FENCE = re.compile(r'```(?:lean4?)?[ \t]*\n(.*?)```', re.S|re.I)


def body_from(content, io, compiler='sparkle'):
    words = SPARKLE_WORDS if compiler=='sparkle' else WORDS
    blocks = FENCE.findall(content)
    body = blocks[0] if len(blocks) == 1 else content
    try:
        return _expression(body, io, words)
    except ValueError as exc:
        # Retry only an exact echo of our own declaration inside one code block.
        if (compiler!='sparkle' or str(exc)!='Unknown name: def' or len(blocks)!=1):
            raise
        block, sig = blocks[0].strip(), io['signature']
        if not block.startswith(sig) or block.count(sig)!=1:
            raise
        return _expression(block[len(sig):], io, words)


def _expression(body, io, words):
    body = textwrap.dedent(re.sub(r'--[^\n]*', '', body).strip('\n')).strip()
    if not body or len(body)>40000:
        raise ValueError('Empty or oversized expression')
    allowed = words | {p.lean for p in io['inputs']}
    # Model-supplied names must not become Lean commands during parser error recovery.
    # Keep the fixed syntax untouched. Mangle every identifier declared in the answer.
    rename = {}
    for name in re.findall(r'\b(?:let|fun)\s+\(?\s*('+IDENT+r')\b',body):
        if name in RESERVED or name.startswith('__'):
            raise ValueError('Reserved binder '+name)
        if name in words or name in {p.lean for p in io['inputs']}:
            raise ValueError('Shadowing a fixed identifier: '+name)
        allowed.add(name)
        rename[name] = 'v_' + name
    chunks = []
    pos = 0
    while pos < len(body):
        m = TOKEN.match(body, pos)
        if not m:
            raise ValueError('Token outside DSL: '+body[pos:pos+22])
        token = m.group()
        if (token[0].isalpha() or token[0]=='_') and token not in allowed:
            raise ValueError('Unknown name: '+token)
        if token[0].isdigit() and int(token.split('#')[-1]) > 1048576:
            raise ValueError('Excessive index or width')
        if token[0].isdigit() and m.end() < len(body) and body[m.end()] in "0123456789#'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_":
            raise ValueError('Malformed number')
        chunks.append(rename.get(token,token))
        pos = m.end()
    body = ''.join(chunks)
    # Pin the implicit clock domain to avoid ambiguous overloaded operators in let bindings.
    return re.sub(r'\bSignal\.pure\b(?!\s*\(dom\s*:=)', 'Signal.lit dom', body)


def lean_source(body, io, compiler='sparkle'):
    prelude = SPARKLE_PRELUDE if compiler=='sparkle' else PRELUDE
    return prelude+'\n'+io['signature']+'\n'+textwrap.indent(body,'  ')+'\n\n#writeVerilogDesign leanCircuit "raw.sv"\n'


@lru_cache(maxsize=2)
def toolchain(compiler):
    spec = TOOLCHAINS[compiler]
    if compiler=='sparkle':
        project = Path(os.environ.get('SPARKLE', ROOT/'sparkle')).resolve()
        module = 'Sparkle/Compiler/Elab.olean'
    else:
        project = Path(os.environ.get('NL2CHIP', ROOT/'NL2Chip')).resolve()
        module = 'cktlean.olean'

    def cmd(*args):
        return subprocess.check_output(args, cwd=project, text=True).strip()

    if not (project/'.lake/build/lib/lean'/module).is_file():
        raise RuntimeError(f'Build {module} in {project} first')
    if (cmd('git','rev-parse','HEAD')!=spec['revision'] or
            cmd('git','status','--porcelain','--untracked-files=no')):
        raise RuntimeError(f"Expected clean {spec['compiler']} at {spec['revision']}")
    if (project/'lean-toolchain').read_text().strip()!='leanprover/lean4:v'+spec['lean']:
        raise RuntimeError('Unexpected Lean toolchain')
    if compiler=='sparkle':
        lean = cmd('elan','which','lean')
        env = {k:cmd('lake','env','printenv',k) for k in ('LEAN_PATH','LD_LIBRARY_PATH')}
    else:
        lean = os.environ.get('LEAN_BIN') or cmd('elan','which','lean')
        env = {'LEAN_PATH': str(project/'.lake/build/lib/lean')}
    if not cmd(lean,'--version').startswith(f"Lean (version {spec['lean']},"):
        raise RuntimeError(f"Expected Lean {spec['lean']}")
    return lean, env


def compile_lean(source, dest, compiler='sparkle'):
    lean, paths = toolchain(compiler)
    (dest/'Design.lean').write_text(source)
    env = dict(paths, LEAN_NUM_THREADS='2', LANG='C.UTF-8', HOME=str(dest), PATH='/usr/bin:/bin')
    if compiler=='sparkle':
        env['TMPDIR'] = str(dest)
    (dest/'raw.sv').unlink(missing_ok=True)
    with (dest/'lean.log').open('w') as out:
        run = subprocess.run(['prlimit','--cpu=50','--as=8589934592','--fsize=16777216','--',
                              str(lean), '-j2','Design.lean'], cwd=dest, env=env, stdout=out,
                             stderr=subprocess.STDOUT, timeout=70)
    if compiler=='sparkle' and run.returncode<0:
        raise RuntimeError(f'Lean terminated by signal {-run.returncode}')
    if run.returncode or not (dest/'raw.sv').exists():
        return None
    return (dest/'raw.sv').read_text()


def wrap(raw, io):
    if not re.match(r'\s*(?://[^\n]*\s*)*module\s+leanCircuit\s*\(',raw):
        raise ValueError('Missing generated module')
    _, actual = ports(raw[:raw.index(';')+1])
    connections = {'_gen_'+p.lean:p.expr() for p in io['inputs']}
    decl = []
    outputs = []
    for p in io['outputs']:
        if p.kind in ('drive','enable'):
            name = 'leanrtl_' + p.name
            decl.append(f'  wire [{p.width-1}:0] {name};')
            outputs.append(name)
            if p.kind == 'drive':
                bus = p.name.removesuffix('_drive')
                decl.append(f"  assign {bus} = leanrtl_{bus}_oe ? {name} : {p.width}'bz;")
        else:
            outputs.extend(p.pieces())
    connections['out'] = '{'+', '.join(outputs)+'}'
    if any(p.name == 'clk' for p in actual):
        if not io['clock']:
            raise ValueError('Design requires a clock but no clock port was declared')
        connections['clk'] = io['clock'].name
    if any(p.name == 'rst' for p in actual):
        connections['rst'] = "1'b0"
    if set(connections) != {p.name for p in actual}:
        raise ValueError(f'Unexpected compiler interface: {actual}')
    widths = {'_gen_'+p.lean:p.width for p in io['inputs']}
    widths.update(out=sum(p.width for p in io['outputs']),clk=1,rst=1)
    if any(p.width != widths[p.name] for p in actual):
        raise ValueError('Compiler port width mismatch')
    conn = ',\n    '.join(f'.{p.name}({connections[p.name]})' for p in actual)
    return '\n'.join([io['header'],*decl,'  leanCircuit leanrtl_dut (', '    '+conn,
                      '  );','endmodule','',raw])
