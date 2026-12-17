"""Import only the default configuration of a narrow parameterized RTL subset.

Retain parameter types and expression sizing by moving simple literal defaults
to localparams, never by replacing uses of their names in the native body.
"""
import re

from dual_checks import Invalid
from rtlflow import IDENT, sv
from select_import import canonical, signature


_HEADER = re.compile(rf'\s*module\s+({IDENT})\s*#\s*\(([^();]+)\)\s*\(([^();]+)\)\s*;')
_PARAM = re.compile(rf'\s*(parameter\s+)?({IDENT})\s*=\s*([0-9]{{1,10}})\s*')
_TERM = rf'(?:{IDENT}|[0-9]{{1,10}})'
_PORT = re.compile(rf'\s*(input|output)\s+(?:(reg|wire|logic)\b\s*)?'
                   rf'(?:\[\s*({_TERM}(?:\s*[+*-]\s*{_TERM}){{0,8}}\s*):\s*0\s*\]\s*)?({IDENT})\s*')


def _need(ok):
    if not ok:
        raise Invalid('Unsupported or inconsistent default parameter specialization')


def _parse(header):
    """No directives, escaped names, arbitrary expressions or side effects."""
    m = _HEADER.fullmatch(header)
    _need(m)
    names = []
    for p in m[2].split(','):
        param = _PARAM.fullmatch(p)
        _need(param and (param[1] or names) and int(param[3]) < 2**31)
        names.append(param[2])
    decls = [_PORT.fullmatch(s) for s in m[3].split(',')]
    _need(all(decls))
    return m[1], names, decls


def _evaluate(declaration):
    # Elaborate only a validated declaration, never the candidate's module body.
    comp = sv.Compilation()
    comp.addSyntaxTree(sv.SyntaxTree.fromText(declaration+'\nendmodule\n'))
    tops = comp.getRoot().topInstances
    _need(len(tops) == 1 and not any(d.isError() for d in comp.getAllDiagnostics()))
    body = tops[0].body
    constants = []
    for s in body.parameters:
        _need(not s.isOverridden and not s.value.value.hasUnknown)
        constants.append((s.name, int(s.value.value), str(s.type)))
    ports = []
    for p in body.portList:
        t = p.type
        _need(t.isIntegral and not t.isSigned and t.fixedRange.right == 0
              and t.fixedRange.left + 1 == t.bitstreamWidth and 0 < t.bitstreamWidth <= 1048576)
        ports.append((p.name, p.direction, t.fixedRange.left, t.isPackedArray))
    return constants, ports


def adapt(item, code):
    """Return (TopModule item, verification copy), or raise dual_checks.Invalid."""
    _need(isinstance(code, str) and code.isascii() and 0 < len(code) <= 64000)
    public = item['header'].strip()
    native, sep, body = code.strip().partition(';')
    _need(sep and not re.search(r'\b(?:signed|defparam|parameter)\b', body))
    native += sep
    declared_top, _, _ = _parse(public)
    top, names, decls = _parse(native)
    _need(top == declared_top)
    params, ports = _evaluate(native)
    _need((params,ports) == _evaluate(public) and [p[0] for p in params] == names)
    _need(len(ports) == len(decls))
    specialized = []
    for m,(name,_,msb,vector) in zip(decls, ports, strict=True):
        _need(name == m[4] and vector == bool(m[3]))
        span = f'[{msb}:0] ' if vector else ''
        storage = m[2]+' ' if m[2] else ''
        specialized.append(f'{m[1]} {storage}{span}{name}')
    header = f"module {top} (" + ', '.join(specialized) + ');'
    locals_ = ''.join(f'\n  localparam {name} = {value};' for name,value,_ in params)
    _need((params,ports) == _evaluate(header+locals_))
    copy = canonical(dict(item,header=header), header+locals_+'\n'+body)
    normalized = dict(item,header=copy.split(';',1)[0]+';')
    _need(signature(item) == signature(normalized))
    return normalized, copy
