"""Derive a total, fixed-width Lean specification from a complete public binary table."""
from itertools import product
import re


def _indices(n):
    return {''.join(row) for row in product('01', repeat=n)}


def _axis(label):
    # In a compact map, e.g. x[0]x[1] or ab, reject ambiguous token boundaries.
    return re.findall(r'[a-zA-Z](?:\[\d+\])?', label)


def _projection(question, cols, name, width):
    """Require explicit binary wiring of the selector, never use display order."""
    selector = ''.join(cols)
    if not (re.fullmatch('[A-Za-z]+', selector) and 'mux' in question.lower()):
        return False
    q = re.sub(r'\s+', '', question)
    if '{'+','.join(cols)+'}' not in q or f'{name}[{width-1}:0]' not in q:
        return False
    wiring = re.findall(rf'{selector}=([01]+)isconnectedto{re.escape(name)}\[(\d+)\]', q)
    labels = {bits for bits,_ in wiring}
    return (len(labels) == len(wiring) >= 2 and
            all(len(bits) == len(cols) and int(bits, 2) == int(pin) for bits,pin in wiring)
            and (len(labels) == width or ('0'*len(cols) in labels and
                 format(1, f'0{len(cols)}b') in labels and re.search('ands(o|O)(on|in)', q))))


def _kmap(question, lines, inputs, name, width):
    if len(lines) < 4 or not re.fullmatch(r'(?:[A-Za-z](?:\[\d+\])?)+', lines[0]):
        return None
    cols = _axis(lines[0])
    row_label, *order = lines[1].split()
    rows = _axis(row_label)
    if (not rows or ''.join(rows) != row_label or len(cols)+len(rows) > 6
            or len(set(cols+rows)) != len(cols+rows)
            or len(order) != 2**len(cols) or set(order) != _indices(len(cols))
            or len(lines)-2 != 2**len(rows)):
        return None
    projected = width > 1
    if projected and (width != len(order) or not _projection(question, cols, name, width)):
        return None
    labels = rows if projected else rows+cols
    if set(labels) != set(inputs):
        return None
    table = {}
    for line in lines[2:]:
        address, *cells = [v.strip() for v in line.removesuffix('|').split('|')]
        if (address not in _indices(len(rows)) or len(cells) != len(order)
                or not set(cells) <= {'0','1'}):
            return None
        if projected:
            # Binary selector i picks output bit i even when columns use Gray order.
            packed = sum(int(v) << int(c,2) for c,v in zip(order,cells))
            table[address] = packed
        else:
            for c,v in zip(order,cells):
                table[address+c] = int(v)
    return labels,table


def derive(item, sig):
    """Return the Lean expression and a text-only explanation, or abstain."""
    q = item['question']
    if (sig.clock or len(sig.outputs)!=1 or not 1 <= sum(w for _,w in sig.inputs) <= 6
            or re.search(r"don['’]?t[\s-]*care|do\s+not\s+care",q,re.I)):
        return None
    name,width = sig.outputs[0]
    inputs = []
    for n,w in sig.inputs+sig.outputs:
        if w > 1 and not re.search(rf'\[\s*{w-1}\s*:\s*0\s*\]\s*{re.escape(n)}\b',
                                  item.get('header','')):
            return None
        if (n,w) in sig.inputs:
            inputs += [n] if w==1 else [f'{n}[{i}]' for i in reversed(range(w))]
    lines = [line.strip() for line in q.splitlines()]
    bars = [i for i,line in enumerate(lines) if '|' in line]
    if not bars or bars != list(range(bars[0], bars[-1]+1)):
        return None
    if re.search(r'\bKarnaugh\s+map\b|\bk-map\b',q,re.I) and bars[0]>=2:
        parsed = _kmap(q,lines[bars[0]-2:bars[-1]+1],inputs,name,width)
        if parsed is None:
            return None
        labels,table = parsed
    elif width == 1 and re.search(r'\btruth\s+table\b',q,re.I):
        rows = [[x.strip() for x in lines[i].strip('|').split('|')] for i in bars]
        labels = rows[0][:-1]
        if (set(labels)!=set(inputs) or len(labels)!=len(inputs) or rows[0][-1]!=name
                or len(rows)!=1+2**len(inputs)
                or any(len(r)!=len(inputs)+1 or not set(r)<={'0','1'} for r in rows[1:])):
            return None
        table = {''.join(r[:-1]):int(r[-1]) for r in rows[1:]}
    else:
        return None
    if set(table)!=_indices(len(inputs)):
        return None
    values = {}
    for bits,y in table.items():
        by_label = dict(zip(labels,bits,strict=True))
        values[int(''.join(by_label[n] for n in inputs),2)] = y
    expr = f'0#{width}'
    for x,y in sorted(values.items(),reverse=True):
        if y:
            expr = f'if addr = {x}#{len(inputs)} then {y}#{width} else {expr}'
    addr = ' ++ '.join('p_'+n for n,_ in sig.inputs)
    body = f'let addr := {addr}\n{expr}'
    guidance = ['Read input bits MSB first in order '+', '.join(inputs)+'.']
    for bit in range(width):
        target = name if width==1 else f'{name}[{bit}]'
        ones = [str(x) for x in sorted(values) if values[x] & (1<<bit)]
        guidance.append(target+(' is 1 exactly at decimal addresses '+', '.join(ones)+'.'
                                if ones else ' is always 0.'))
    return body,' '.join(guidance)
