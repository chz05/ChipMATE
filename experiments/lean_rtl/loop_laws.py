"""Public requirement normalizers. No RTL, trajectories or benchmark readers."""
from itertools import combinations, product
import re


def taps(text, sig):
    if (not sig.clock or len(sig.outputs)!=1 or len(sig.inputs)!=2
            or sig.inputs[0][1]!=1 or sig.inputs[-1]!=('previous',sig.outputs[0][1])):
        return
    name,w = sig.outputs[0]
    reset = sig.inputs[0][0]
    if (not 2<=w<=256 or not re.fullmatch(r'(?:reset|rst)',reset,re.I)
            or not re.search(r'Galois LFSR', text,re.I)
            or not re.search(r'shifts? right',text,re.I)
            or not re.search(r'XORed with the LSB',text,re.I)
            or not re.search(r'active[ -]high synchronous',text,re.I)
            or not re.search(r'(?:rising|positive) (?:clock )?edge',text,re.I)
            or re.search(r'asynchronous|falling|left shift|negative edge',text,re.I)):
        return
    clauses = re.findall(r'taps at bit positions? ([\d, ]+(?:and \d+)?)\.',text,re.I)
    init = re.findall(r"clear (?:the )?(?:LFSR )?output(?: \w+)? to (\d+)(?:'([hdb])([a-fA-F0-9]+))?\.",text,re.I)
    if len(clauses)!=1 or len(init)!=1:
        return
    indices = [int(x) for x in re.findall(r'\d+',clauses[0])]
    if (w not in indices or min(indices)<1 or max(indices)>w
            or len(set(indices))!=len(indices)):
        return
    value,base,digits=init[0]
    if base:
        if int(value)!=w:
            return
        try:
            value=int(digits,{'b':2,'h':16,'d':10}[base.lower()])
        except ValueError:
            return
    value=int(value)
    if value>=1<<w:
        return
    mask=sum(1<<(i-1) for i in indices)
    body=(f'let shifted := p_previous >>> 1#{w}\n'
          f'if p_{reset} = 1#1 then {value}#{w} else\n'
          f'  shifted ^^^ (if (BitVec.extractLsb\' 0 1 p_previous) = 1#1 then {mask}#{w} else 0#{w})')
    hint=(f'Tap positions are one-based. After a logical right shift of {name}, XOR the entire '
          f'{w}-bit shifted word with 0x{mask:x} when the OLD bit zero was one, otherwise XOR with zero. '
          f'Use the shifted bit, never the old destination bit. On {reset} load {value}. '
          'Use one nonblocking assignment per branch in a rising-edge block, with a constant mask.')
    return body,hint


def neighbors(text, sig):
    """Require unambiguous direction, padding, wrap and explicit output names."""
    if sig.clock or len(sig.inputs)!=1 or len(sig.outputs)!=3:
        return
    x,w=sig.inputs[0]
    if not 2<=w<=1024 or any(b!=w for _,b in sig.outputs):
        return
    fields = re.split(r'\(\d+\) +(\w+): ',text)[1:]
    if len(fields)!=6 or set(fields[::2])!=set(dict(sig.outputs)):
        return
    expr, hints, kinds = {},[],set()
    word='p_'+x
    for name,clause in zip(fields[::2],fields[1::2]):
        clause=clause.lower().replace('neighbor','neighbour')
        high = 'neighbour to the left' in clause
        low = 'neighbour to the right' in clause
        if high==low:
            return
        edge = w-1 if high else 0
        operand = f'({word} {">>>" if high else "<<<"} 1#{w})'
        if 'different' in clause and 'wrapping around' in clause and high:
            value=f'{word} ^^^ ({operand} ||| ({word} <<< {w-1}#{w}))'
            kind='XOR'
            boundary=f'bit {edge} wraps to bit 0'
        else:
            if not re.search(rf'{re.escape(name.lower())}\[{edge}\] to (?:be )?zero',clause):
                return
            if 'both ' in clause and "are '1'" in clause:
                kind='AND'
                value=f'{word} &&& {operand}'
            elif 'either ' in clause and "are '1'" in clause:
                kind='OR'
                value=f'({word} ||| {operand}) &&& {(1<<w)-1-(1<<edge)}#{w}'
            else:
                return
            boundary=f'output bit {edge} must be zero'
        expr[name]='('+value+')'
        kinds.add(kind)
        hints.append(f'{name}[i] = {x}[i] {kind} {x}[i{"+" if high else "-"}1], {boundary}.')
    if len(kinds)==3:
        return ' ++ '.join(expr[k] for k,_ in sig.outputs), ' '.join(hints)+' Use slices with explicit padding.'


def cover(n, ones, zeros):
    """Choose a minimum cover with a lexical tie break on explicitly unreachable rows."""
    cubes = []
    for raw in product('01-',repeat=n):
        m = {x for x in range(1<<n) if all(c=='-' or int(c)==((x>>(n-1-i))&1)
                                             for i,c in enumerate(raw))}
        if m & ones and not m & zeros:
            cubes.append((m,''.join(raw)))
    prime = [(m,t) for m,t in cubes if not any(m < bigger for bigger,_ in cubes)]
    if len(prime)>16:
        return
    for size in range(1,len(prime)+1):
        valid = []
        for group in combinations(prime,size):
            support = set.union(*(m for m,_ in group))
            if ones<=support:
                terms=[t for _,t in group]
                valid.append((sum(n-t.count('-') for t in terms),terms,support))
        if valid:
            return min(valid)[1]


def minterms(text,sig):
    n=len(sig.inputs)
    if (sig.clock or not 1<=n<=5 or len(sig.outputs)!=2 or
            any(w!=1 for _,w in sig.inputs+sig.outputs)):
        return
    order = re.findall(r'inputs? *\(([\w, ]+)\)',text)
    if len(order)!=1 or order[0].replace(' ','').split(',')!=[k for k,_ in sig.inputs]:
        return
    fields = [re.findall(p,text) for p in (r'logic-1 when ([\d, ]+(?:or \d+)?) appears',
                                             r'logic-0 when ([\d, ]+(?:or \d+)?) appears',
                                             r'numbers ([\d, ]+and \d+) never occur')]
    if any(len(rows)!=1 for rows in fields):
        return
    ones,zeros,dc = [set(map(int,re.findall(r'\d+',r[0]))) for r in fields]
    if not (ones and zeros and dc and ones|zeros|dc == set(range(1<<n))
            and len(ones)+len(zeros)+len(dc)==1<<n):
        return
    hints, packed = [],[]
    for out,_ in sig.outputs:
        sop = f'{out} in minimum sum-of-products form' in text
        pos = f'{out} in minimum product-of-sums form' in text
        if sop==pos:
            return
        terms = cover(n,ones,zeros) if sop else cover(n,zeros,ones)
        if not terms:
            return
        op,join = (' &&& ',' ||| ') if sop else (' ||| ',' &&& ')
        parts=[]
        for t in terms:
            literals = [('' if (c=='1')==sop else '~~~')+'p_'+k
                        for c,(k,_) in zip(t,sig.inputs,strict=True) if c!='-']
            parts.append('('+op.join(literals)+')')
        packed.append('('+join.join(parts)+')')
        hints.append(out+' follows '+packed[-1].replace('p_','').replace('~~~','NOT ')
                     .replace('&&&','AND').replace('|||','OR')+'.')
    return ' ++ '.join(packed), ' '.join(hints)


def derive(item,sig):
    text=' '.join(item['question'].split())
    for fn in (taps,neighbors,minterms):
        result=fn(text,sig)
        if result:
            return (fn.__name__,*result)
