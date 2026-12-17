"""Prove a single asynchronous assertion-edge property on direct FF outputs.

This property is deliberately silent about initialization, deassertion, clocked
updates, and outputs for which the text gives no value. No RTL is rewritten.
"""
import json
from pathlib import Path
import re
import subprocess
import tempfile

import dual_checks as check
import mate_sim as sim


def _require(ok):
    if not ok:
        raise ValueError('Unsupported or ambiguous asynchronous reset')


def _interface(item):
    top,ports = sim.rtlflow.ports(item['header'])
    _require(re.fullmatch(sim.rtlflow.IDENT,top) and len(ports)<=128)
    _require(all(p.kind in ('in','out') and not p.array and p.width<=1024 for p in ports))
    clocks = [p.name for p in ports if p.kind=='in' and sim.rtlflow.CLOCK.fullmatch(p.name)]
    _require(len(clocks)==1 and not any(re.search('clk|clock',p.name,re.I) and p.name!=clocks[0]
                                      for p in ports if p.kind=='in'))
    return top,ports,clocks[0]


def _constant(token, width):
    if token in ('zero','all zeros'):
        return 0
    if token=='one':
        return 1
    if "'" in token:
        bits,number = token.replace('_','').split("'")
        _require(int(bits)==width)
        value = int(number[1:], {'h':16,'b':2,'d':10}[number[0]])
    else:
        # Multi-digit binary strings without a base may also mean decimal.
        _require(token in ('0','1') or set(token)=={'0'})
        value = int(token)
    _require(value.bit_length()<=width)
    return value


def _law(item):
    _,ports,_ = _interface(item)
    resets = [p for p in ports if p.kind=='in' and
              re.fullmatch(r'(?:i_)?(?:a?reset|a?rst|ar)(?:_?(?:n|b|bar|in|ni|i))?',p.name,re.I)]
    _require(len(resets)==1 and resets[0].width==1 and
             len([p for p in ports if p.kind=='in' and re.search('reset|rst|^ar$',p.name,re.I)])==1)
    rst = resets[0].name
    q = ' '.join(item['question'].replace('`','').replace('*','').lower().split())
    _require(not re.search(r'\bsynchronous (?:active[ -](?:low|high) )?reset|\breset is synchronous|'
                           r'\b(?:no|not|never) (?:an? )?(?:active[ -](?:high|low) )?asynchronous',q))
    tag = rf'(?:reset|{re.escape(rst.lower())})'
    polarities = set()
    for active,level,edge in [(0,'low','negative'),(1,'high','positive')]:
        pol = rf'(?:active[ -]{level}|{edge}[ -]edge(?:[ -]triggered)?)'
        if re.search(rf'\b(?:{pol},? asynchronous {tag}|asynchronous,? {pol} {tag}|'
                     rf'asynchronous {tag}(?: signal)?[, (]+{pol}|{tag}(?: input)? is {pol} asynchronous|'
                     rf'{tag}(?: input)? is asynchronous {pol})\b',q):
            polarities.add(active)
        if re.search(rf'\b{tag} (?:is )?(?:an? )?active[ -]{level}\b',q):
            # A polarity alone cannot establish that a reset is asynchronous.
            if re.search(rf'\basynchronous {tag}\b',q):
                polarities.add(active)
    _require(len(polarities)==1)
    active = polarities.pop()
    level = ('low','high')[active]
    _require(not re.search(rf'\bactive[ -]{("high","low")[active]}\b(?:,? asynchronous)? {tag}\b',q))
    _require(not re.search(rf'\b{tag} (?:is )?active[ -]{("high","low")[active]}\b',q))
    outputs = {p.name:p.width for p in ports if p.kind=='out'}
    _require(len({n.lower() for n in outputs})==len(outputs))
    values = {}
    val = r"(all zeros|zero|one|\d+'[hdb][0-9a-f_]+|\d+)(?=$|[,.; )])"
    # Only resolve a pronoun directly following the reset declaration.
    q = re.sub(rf'(asynchronous {tag}(?: signal)?[;:] )(while) it is ',rf'\1\2 {rst.lower()} is ',q)
    when = rf'(?:(?:when|while|whenever) (?:the )?{tag} is (?:asserted(?: {level})?|{level})|during reset)'
    for name,width in outputs.items():
        label = re.escape(name.lower())
        targets = [rf'(?:output )?{label}', r'all outputs']
        if len(outputs)==1:
            targets += ['(?:the )?output','(?:the )?(?:history )?(?:counter|shift register)']
        if len(outputs)==2:
            targets += [r' and '.join(map(str.lower,names)) for names in (list(outputs),list(reversed(outputs)))]
        target = '(?:'+'|'.join(targets)+')'
        predicate = r'(?:is|are|must read|should be|must be|should reset to|=)'
        # Each extraction must mention a particular output or an identified output group.
        patterns = [
            rf'\b{when},? (?:the )?{target} {predicate} {val}',
            rf'\b{target} {predicate} {val} (?:at once )?{when}\b',
            rf'\b{tag}(?: signal)?(?:[, :] (?:and )?should| that|:)? (?:reset[s]?|sets?|clears?) {target} to {val}',
            rf'\b{tag}(?: input)? is active[ -]{level} asynchronous,? and should reset {target} to {val}',
            rf'\basynchronous reset that resets {target} to [a-z-]+(?: [a-z-]+)? \({val}\)',
            rf'\b{tag} (?:sets?|clears?) (?:the )?output {label} to {val}',
            rf'\b{when},? (?:the )?{target} (?:should |must )?(?:be )?(?:reset|cleared|set) to {val}',
            rf'\b{target} (?:should |must )?(?:be )?(?:reset|cleared|set) to {val} {when}\b',
        ]
        found = {_constant(token,width) for pat in patterns for token in re.findall(pat,q)}
        _require(len(found)<=1)
        if found:
            values[name] = found.pop()
    _require(values)
    return dict(reset=rst,active=active,outputs=values)


def async_law(item):
    try:
        return _law(item)
    except (KeyError,ValueError,TypeError,OverflowError):
        return None


def _netlist(code, top):
    # Same restricted frontend as the LiveHD path, allowing the reset edge.
    text = re.sub(r'//[^\n]*|/\*[\s\S]*?\*/',' ',code).strip()
    _require(text and sim.prepare_dut(text,top)==text and re.findall(r'\bmodule\s+(\w+)',text)==[top])
    _require(not re.search(r'["$#\x60\\\x00]|\b(?:initial|final|always_latch|force|release|'
                           r'specify|fork|wait|tran|bind)\b',text))
    _require(not re.search(r"'[sS]?(?:[hHbBoOdD][0-9a-fA-F_]*)?[xXzZ?]",text))
    _require(not re.search('translate_(?:off|on)|synthesis[ ]+off',code,re.I))
    cmd = f'read_verilog -sv -noopt Design.sv; hierarchy -check -top {top}; proc; check -assert; write_json cells.json'
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work/'Design.sv').write_text(text)
        result = subprocess.run(['yosys','-q','-p',cmd],cwd=tmp,timeout=15,capture_output=True,text=True)
        if result.returncode<0 or re.search('out of memory|no space left|cannot allocate memory|'
                                             'disk quota exceeded|error while loading',result.stderr,re.I):
            raise RuntimeError('Reset frontend infrastructure failure')
        _require(result.returncode==0)
        modules = json.loads((work/'cells.json').read_bytes())['modules']
    _require(set(modules)=={top})
    return modules[top]


def _direct(module, ports, clk, law):
    nets = module['ports']
    _require(set(nets)=={p.name for p in ports})
    for p in ports:
        n = nets[p.name]
        _require(n['direction']==p.kind+'put' and len(n['bits'])==p.width and not n.get('upto')
                 and not n.get('offset'))
    rst = nets[law['reset']]['bits']
    tick = nets[clk]['bits']
    _require(len(tick)==1 and rst!=tick)
    driven = {}
    for cell in module['cells'].values():
        if cell['type']!='$adff':
            continue
        pins,params = cell['connections'],cell['parameters']
        if pins['ARST']!=rst or pins['CLK']!=tick or int(str(params['ARST_POLARITY']),2)!=law['active']:
            continue
        value = params['ARST_VALUE']
        if type(value) is int:
            value = format(value,f"0{len(pins['Q'])}b")
        _require(re.fullmatch('[01]+',value) and len(value)==len(pins['Q']))
        for q,b in zip(pins['Q'],reversed(value),strict=True):
            _require(type(q) is int and q not in driven)
            driven[q]=int(b)
    # Port and register vectors are LSB-first. Reconstruct by actual net identity.
    actual = {}
    for name in law['outputs']:
        actual[name]=sum(driven[b]<<i for i,b in enumerate(nets[name]['bits']))
    return actual


def _replay(top, ports, clk, law, code, actual):
    lines = ['module stim_tb;']
    for p in ports:
        lines.append(f'{"reg" if p.kind=="in" else "wire"} [{p.width-1}:0] {p.name};')
    lines += [top+' dut ('+', '.join(f'.{p.name}({p.name})' for p in ports)+');', 'initial begin']
    rst = law['reset']
    lines += [f'{clk}=0;']
    for j in range(2):
        lines.append(f"{rst}={1-law['active']};")
        for p in ports:
            if p.kind=='in' and p.name not in (clk,rst):
                lines.append(f"{p.name}='{j};")
        lines.append(f"#2; {rst}={law['active']}; #2;")
        fmt = ' '.join(n+'=%0d' for n in actual)
        lines.append(f'$display("TEST_{j} {fmt}",'+','.join(actual)+');')
    tb = '\n'.join(lines+['$finish; end endmodule'])
    outputs = [(p.name,p.width) for p in ports if p.name in actual]
    rows,error = sim.verilog(code,sim.Signals(top,[],outputs,[{},{}],0,tb))
    _require(error is None and rows==[actual,actual])


def _theorem(ports, law, actual):
    widths = {p.name:p.width for p in ports if p.name in actual}
    w = sum(widths.values())
    def packed(values):
        return ' ++ '.join(f"{values[n]}#{bits}" for n,bits in widths.items())
    relation = '=' if actual==law['outputs'] else '≠'
    return check.lean._PRE+f"""
def circuit (level : BitVec 1) (previous : BitVec {w}) : BitVec {w} :=
  if level = {law['active']}#1 then {packed(actual)} else previous
def spec : BitVec {w} := {packed(law['outputs'])}
theorem verified : ∀ previous : BitVec {w}, circuit {law['active']}#1 previous {relation} spec := by
  intro previous
  simp [circuit, spec]
  <;> decide
#print axioms verified
"""


def certify(folder, item, code, law):
    """Classify only direct constant asynchronous FF reset bits in the explicit law."""
    requested = law
    law = async_law(item)
    if not law or requested!=law or not isinstance(code,str):
        return 'unknown'
    try:
        top,ports,clk = _interface(item)
        actual = _direct(_netlist(code,top),ports,clk,law)
        _replay(top,ports,clk,law,code,actual)
        source = _theorem(ports,law,actual)
        passed,_ = check.check_lean(source)
        _require(passed)
    except (KeyError,ValueError,TypeError,subprocess.TimeoutExpired):
        return 'unknown'
    folder=Path(folder)
    folder.mkdir(parents=True,exist_ok=True)
    check.put(folder/'Proof.lean',source)
    check.put(folder/'reset.json',json.dumps(dict(law=law,actual=actual),sort_keys=True))
    return 'proved' if actual==law['outputs'] else 'refuted'
