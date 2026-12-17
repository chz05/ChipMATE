"""Verification-only adapter. The submitted native source remains immutable."""
import re

import dual_checks as check
import rtlflow


def _ports(header):
    try:
        io = rtlflow.interface(header)
    except (KeyError, TypeError, ValueError, RuntimeError) as exc:
        raise check.Invalid('Unsupported RTL declaration') from exc
    if any(p.array or p.kind not in ('in', 'out') for p in io['inputs'] + io['outputs']):
        raise check.Invalid('Only plain input and output ports are supported')
    return io


def signature(item):
    """Use the public declared default widths and the existing visible-state convention."""
    io = _ports(item['header'])
    inputs = [(p.name, p.width) for p in io['inputs']]
    outputs = [(p.name, p.width) for p in io['outputs']]
    clock = io['clock']
    if clock:
        if 'previous' in dict(inputs):
            raise check.Invalid('Reserved port name')
        inputs.append(('previous', sum(w for _, w in outputs)))
    return check.Interface(inputs, outputs, clock.name if clock else None)


def canonical(item, code):
    """Rename only the declared top in a private copy for tri_import.translate.

    Reject dependencies, name collisions and any source needing further cleanup.
    Never substitute this copy for the native submission.
    """
    public = _ports(item['header'])
    if (not isinstance(code, str) or not code.isascii() or not 0 < len(code) <= 64000
            or re.search(r'//|/\*|\*/|::|[.\x00`"\\#$]|\b(?:RefModule|stim_tb)\b', code)):
        raise check.Invalid('Expected plain RTL without comments or directives')
    source = code.strip()
    decl = re.match(rf'module\s+({rtlflow.IDENT})\s*\(', source)
    top = public['top']
    if (not decl or decl[1] != top or not source.endswith('endmodule')
            or re.findall(r'\b(?:module|endmodule)\b', source) != ['module','endmodule']):
        raise check.Invalid('Expected one native module with the declared name')
    if re.search(rf'\b(?:{re.escape(top)}|TopModule)\b', source[decl.end(1):]):
        raise check.Invalid('Module name collision or hierarchical reference')
    copy = source[:decl.start(1)] + 'TopModule' + source[decl.end(1):]
    if check.rtl('```verilog\n'+copy+'\n```').strip() != copy:
        raise check.Invalid('Verification would change the design')
    tree = rtlflow.sv.SyntaxTree.fromText(copy)
    if tree.root.kind != rtlflow.sv.SyntaxKind.ModuleDeclaration or any(d.isError() for d in tree.diagnostics):
        raise check.Invalid('Malformed RTL or extra declarations')

    def visit(node):
        if node.kind == rtlflow.sv.SyntaxKind.HierarchyInstantiation:
            raise check.Invalid('Unsupported module dependency')

    tree.root.visit(visit)
    actual = _ports(copy.split(';',1)[0]+';')
    if (any(actual[k] != public[k] for k in ('inputs', 'outputs', 'clock'))
            or rtlflow.ports(actual['header'])[1] != rtlflow.ports(public['header'])[1]):
        raise check.Invalid('Wrong port directions, names, widths or order')
    events = re.findall(r'\b(?:posedge|negedge)\b', source)
    approved = (re.findall(rf"@\s*\(\s*posedge\s+{public['clock'].name}\s*\)", source)
                if public['clock'] else [])
    if (any(p.width == 1 and rtlflow.CLOCK.fullmatch(p.name) for p in public['inputs'])
            or len(approved) != len(events)):
        raise check.Invalid('Expected at most one positive clock edge')
    return copy
