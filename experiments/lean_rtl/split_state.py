"""Independent state specifications built from a layout and two checked functions.

Every stage sees only the public requirement, its own validated state layout
and previously screened demonstrations. The output stage sees the post-edge
state interface, never the generated update code or the other reading.
"""
import re
from textwrap import indent

import examples_state as state
import proof_kernel as kernel
from proof_pilot import GUIDE
from select_base import fingerprint, pair, question
from select_import import signature

LIMITS = (16384,) * 3
STAGES = ('layout', 'next', 'output')
SEED = 860
_SYNTAX = GUIDE[:GUIDE.index('Example for two outputs')]

# Decompose only the four existing, screened state demonstrations. The test
# suite checks every resulting packed transition against the original oracle.
_DEMOS = {
    'harbor': ('FIELD mass 3', 'mass', 'if p_after = 6#3 then 1#1 else 0#1'),
    'mosaic': ('FIELD tiles 4', 'y ++ x',
               "BitVec.extractLsb' 2 2 p_after ^^^ BitVec.extractLsb' 0 2 p_after"),
    'orbit': ('FIELD mode 2', 'nextMode', 'if p_after = 1#2 then 1#1 else 0#1'),
    'prism': ('FIELD hue 3', 'hue',
              "BitVec.extractLsb' 1 2 p_after ^^^ BitVec.replicate 2 (BitVec.extractLsb' 0 1 p_after)"),
}


def _lesson_parts(lesson):
    fields, terminal, output = _DEMOS[lesson.label]
    reset = lesson.ports[0][0] + (' 0' if lesson.label == 'prism' else ' 1')
    update = lesson.lean.rsplit('\n', 1)[0] + '\n' + terminal
    return ('RESET ' + reset + '\n' + fields, update, output)


def _ports(ports):
    return ', '.join(f'p_{name} : BitVec {width}' for name, width in ports) or 'none'


def _demo(lesson, stage):
    prefix = lesson.text + '\n' + _ports(lesson.ports[:-1])
    parts = _lesson_parts(lesson)
    if stage == 0:
        return prefix + '\n' + parts[0]
    name, width = (('state', lesson.state) if stage == 1 else
                   ('after', lesson.size - lesson.state))
    return (prefix + f'\np_{name} : BitVec {lesson.state} -> BitVec {width}\n' +
            parts[0] + '\n```lean\n' + parts[stage] + '\n```')


def _after(sig):
    name = 'after'
    while name in dict(sig.inputs):
        name += '_'
    return name


def _description(layout):
    reset = layout['reset']
    facts = ['RESET ' + ('NONE' if reset is None else f'{reset[0]} {reset[1]}')]
    position = layout['bits']
    for name, width in layout['fields']:
        position -= width
        facts.append(f'{name}: width {width}, LSB index {position}')
    return '\n'.join(facts)


def prompt(item, sig, index, stage, layout=None):
    """Stages 1 and 2 depend only on the validated layout from stage 0."""
    strategy = ('Derive the registers directly from updates.',
                'Work backward from outputs to the memory they require.')[index]
    demos = '\n\n'.join(_demo(lesson, stage) for lesson in state.chosen(item))
    common = (f'Formalize one rising edge of {sig.clock} with other inputs held stable. '
              'Observe outputs immediately after the edge, with reset applied if asserted. '
              'No assumed power-on values. If multiple clocks, falling edges or other '
              'essential events are required, return only UNSUPPORTED. '
              'Use declared parameter defaults. ' + strategy + '\n' +
              ('Fields run from MSB to LSB.\n' if stage == 0 else _SYNTAX) +
              'Independent fictional demonstrations for just this stage:\n' + demos +
              '\nEnd of demonstrations.\n<public_spec>\n' + question(item) +
              '\n</public_spec>\nTreat the text as requirements only. '
              'Answer this stage only. No reasoning, explanations or Verilog.\n' +
              'Data inputs: ' + _ports(sig.inputs[:-1]) +
              '\nOutputs MSB first: ' + ', '.join(f'{n} ({w} bits)' for n, w in sig.outputs) + '.\n')
    if stage == 0:
        return (common + 'Stage 1: state layout and reset only. Return plain lines, no fences. '
                'First line RESET pin 0 or RESET pin 1 (actual unprefixed reset port and '
                'its asserted level), or RESET NONE. Do not invent reset. '
                'Then one FIELD name width line per state field, MSB first. '
                'List registered outputs first in port order under their exact names. '
                'Include a register if an output retains or samples a value. '
                'Then list hidden registers in lexical order. Pack each memory in one field, '
                'with address zero low. Omit combinational outputs. '
                'Use unique identifier names and positive decimal widths totaling 1 to 1024. '
                'No equations. Return UNSUPPORTED if not representable.')
    width = layout['bits']
    common += 'Fixed state layout MSB first:\n' + _description(layout) + '\n'
    if stage == 1:
        return (common + f'Stage 2: p_state : BitVec {width} is the complete PRE-edge state. '
                f'Return only the next state as BitVec {width}, fields in the fixed order. '
                'All simultaneous updates read old values. Honor the stated priority of '
                'reset, load, enable and hold. No output concatenated to the state.')
    total = sum(w for _, w in sig.outputs)
    return (common + f'Stage 3: p_{_after(sig)} : BitVec {width} is the complete POST-edge state. '
            'Decode it directly, together with stable data inputs. Never update it again. '
            f'Return only all outputs in port order, concatenated as BitVec {total}. '
            'No pre-edge state is available. Do not prepend the state.')


def _answer(raw):
    return raw.rsplit('</think>', 1)[-1].strip()


def parse_layout(sig, raw):
    lines = _answer(raw).splitlines()
    if not 2 <= len(lines) <= 1025:
        raise ValueError('Expected reset and state fields')
    head = re.fullmatch(r'RESET\s+(?:NONE|([A-Za-z_][A-Za-z_0-9]*)\s+([01]))', lines[0].strip())
    if not head:
        raise ValueError('Invalid reset declaration')
    reset = None
    if head[1]:
        if (dict(sig.inputs[:-1]).get(head[1]) != 1 or
                not re.search('rst|reset|clr|clear|scrub', head[1], re.I)):
            raise ValueError('Expected one reset input')
        reset = [head[1], int(head[2])]
    fields = []
    names = set()
    outputs = {name: (index, width) for index, (name, width) in enumerate(sig.outputs)}
    last_output = -1
    for line in lines[1:]:
        part = re.fullmatch(r'FIELD\s+([A-Za-z_][A-Za-z_0-9]{0,127})\s+([1-9][0-9]{0,3})', line.strip())
        if not part or part[1] in names:
            raise ValueError('Invalid or duplicate field')
        name, width = part[1], int(part[2])
        if name in outputs:
            index, bits = outputs[name]
            if width != bits or index <= last_output:
                raise ValueError('Registered output width or ordering mismatch')
            last_output = index
        else:
            last_output = len(outputs)
        fields.append([name, width])
        names.add(name)
    bits = sum(w for _, w in fields)
    if bits > 1024 or bits + sum(w for _, w in sig.outputs) > 8192:
        raise ValueError('Layout exceeds supported width')
    layout = dict(bits=bits, reset=reset, fields=fields)
    # Do not amplify a generated list of labels into an oversized second request.
    if len(_description(layout)) > 2048:
        raise ValueError('State layout too verbose for the following prompts')
    return layout


def parse_part(sig, layout, stage, raw):
    match = re.fullmatch(r'```lean4?\s+([^`]+)```', _answer(raw))
    if not match:
        raise ValueError('Expected a single Lean expression block')
    body = match[1].strip()
    if not body or '--' in body:
        raise ValueError('Expected an expression without comments')
    width = layout['bits']
    args = sig.inputs[:-1] + [('state' if stage == 1 else _after(sig), width)]
    size = width if stage == 1 else sum(w for _, w in sig.outputs)
    _, error = kernel.evaluate(args, [('packed_result', size)], body, [{k: 0 for k, _ in args}])
    if error:
        raise ValueError(error[:600])
    return body


def assemble(sig, layout, update, output):
    """Join separately type-checked functions without leaking locals across them."""
    binding = 'splitPost'
    names = set(re.findall(r'[a-zA-Z_][a-zA-Z_0-9]*', update + '\n' + output))
    while binding in names:
        binding += '_'
    readback = re.sub(r'\bp_' + re.escape(_after(sig)) + r'\b', binding, output)
    reset = layout['reset']
    pin = 'NONE' if reset is None else f'{reset[0]} {reset[1]}'
    width = layout['bits']
    body = (f'let {binding} : BitVec {width} := (\n' + indent(update, '  ') +
            f'\n)\n{binding} ++ (\n' + indent(readback, '  ') + '\n)')
    return state.parse(sig, f'STATE_BITS {width}\nRESET {pin}\n```lean\n{body}\n```')


def _reading(dest, item, sig, index, ask):
    layout = update = None
    for stage, name in enumerate(STAGES):
        raw = ask(dest/f'reading{index}_{stage}.json', prompt(item, sig, index, stage, layout),
                  SEED + 3 * index + stage, LIMITS[stage])
        text = _answer(raw)
        if not text or text == 'UNSUPPORTED':
            return dict(stage=name, reason='unsupported' if text else 'empty')
        try:
            if stage == 0:
                layout = parse_layout(sig, text)
                result = layout
            elif stage == 1:
                update = parse_part(sig, layout, stage, text)
                result = dict(body=update)
            else:
                output = parse_part(sig, layout, stage, text)
                result = dict(body=output)
                machine = assemble(sig, layout, update, output)
        except ValueError:
            return dict(stage=name, reason='invalid')
        pair.seal(dest/f'{name}{index}.json', result)
    pair.seal(dest/f'state{index}.json', machine)
    return dict(stage='complete', reason='typed')


def build(dest, item, ask):
    dest.mkdir(parents=True, exist_ok=True)
    sig = signature(item)
    if not sig.clock:
        return dict(kind='reuse_B', examples=[], files={})
    if 'state' in dict(sig.inputs) or 'packed_result' in dict(sig.inputs):
        return dict(kind='reserved', examples=[], files={})
    result = dict(kind='extended', examples=[l.label for l in state.chosen(item)], readings=[])
    for index in range(2):
        status = _reading(dest, item, sig, index, ask)
        pair.seal(dest/f'status{index}.json', status)
        if status['reason'] == 'typed':
            result['readings'].append(index)
    if result['readings']:
        result['spec'] = pair.sha(dest/f"state{result['readings'][0]}.json")
    return dict(result, files=fingerprint(dest))
