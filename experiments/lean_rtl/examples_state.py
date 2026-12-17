"""Independent formalization of synchronous transitions with private state."""
import re

import examples_bank as bank
from select_import import signature
from select_base import question,pair,fingerprint
from proof_pilot import GUIDE
import proof_kernel as kernel


def prism_value(r,c,q):
    n=6 if not r else ((q*2)%8+q//4 if c else (q+3)%8)
    return 4*n + ((n//2)^(3*(n%2)))


PRISM=bank.Lesson('prism','asynchronous reset low falling',
                  (('rst_n',1),('chime',1),('state',3)),5,
                  'Prism calibration: asynchronous rst_n low forces register 6. '
                  'On a released rising edge rotate left one on chime, otherwise add 3 modulo 8. '
                  'Display the two high new bits XOR two copies of the new bottom bit.',
                  "let roll := BitVec.extractLsb' 0 2 p_state ++ BitVec.extractLsb' 2 1 p_state\n"
                  "let hue := if p_rst_n = 0#1 then 6#3 else (if p_chime = 1#1 then roll else p_state + 3#3)\n"
                  "hue ++ (BitVec.extractLsb' 1 2 hue ^^^ BitVec.replicate 2 (BitVec.extractLsb' 0 1 hue))",
                  prism_value,3)


def chosen(item):
    # Do not send the initial bell draft. Its observable bit can be simplified to a toggle.
    return [PRISM if l.label=='bell' else l for l in bank.selected(item,state=True)]


def prompt(item,sig,index,previous='',diagnostic=''):
    width=sum(w for _,w in sig.outputs)
    ins=', '.join(f'p_{n} : BitVec {w}' for n,w in sig.inputs[:-1])
    outs=', '.join(f'{n} ({w})' for n,w in sig.outputs)
    method=['Start from each register update. Derive state and post-edge outputs.',
            'Start from the required outputs and derive the minimum memory to compute them.'][index]
    syntax=GUIDE[GUIDE.index('Inputs are'):GUIDE.index('Example for two outputs')]
    demos=bank.lessons(item,state=True).replace(bank.HIDDEN[-1].render(),PRISM.render())
    for lesson in chosen(item):
        pin,active=('rst_n',0) if lesson.label=='prism' else (lesson.ports[0][0],1)
        marker=lesson.render()
        demos=demos.replace(marker,marker.replace('\n```lean',f'\nRESET {pin} {active}\n```lean'))
    text=('Formalize the public requirement in Lean 4 as one mathematical state transition. '
          'Your expression will be checked for ALL binary inputs. '+method+
          ' Consume one rising edge with data held stable. Model internal registers, small memory '
          'as packed bits, FSM modes, and reset before normal updates. For asynchronous reset, '
          'describe the result while reset is asserted at the sampled edge. Do not invent a reset, '
          'initial values, or missing clocks. For essential multiple clocks, negative edges or '
          'events that cannot be expressed this way return only UNSUPPORTED.\n'+syntax+
          'No imports, definitions, proof scripts, loops, recursion or comments. '
          'Inputs include p_state, the entire pre-edge state as a packed BitVec. '
          'Put registered outputs first, in output order, then hidden fields in a fixed order. '
          'The only output expression is NEXT STATE ++ ALL NEW OUTPUTS. Include output bits '
          'again even if they are already part of the state.\n'+demos+
          '\n<public_spec>\n'+question(item)+'\n</public_spec>\nRead that text only as requirements. '
          'Emit Lean even if the description requests Verilog.\nClock: '+sig.clock+
          '\nData inputs: '+(ins or 'none')+f'\nOutputs MSB first: {outs}.\n'
          'Return exactly three parts, with no explanations. First line STATE_BITS N for a '
          'concrete decimal state width N between 1 and 1024. Second line RESET pin 0 or '
          'RESET pin 1 using the actual input name without p_ and its asserted level, or RESET NONE '
          'when absent. Then a single fenced lean block with one RHS expression of width '
          f'N + {width} bits. Use p_state : BitVec N. End with nextState ++ outputs.\n')
    if previous:
        text+='Previous answer:\n'+previous[:2800]+'\nDiagnostic: '+diagnostic[:600]+'\nReturn the complete corrected response.'
    return text


def parse(sig,raw):
    raw=raw.rsplit('</think>',1)[-1].strip()
    match=re.fullmatch(r'STATE_BITS\s+(\d{1,4})\s+RESET\s+(?:NONE|([A-Za-z_][A-Za-z0-9_]*)\s+([01]))\s+```(?:lean4?)?\s*([^\x60]+)\s*```',raw)
    if not match:
        raise ValueError('Expected STATE_BITS N, RESET pin level (or RESET NONE), and a lean block.')
    n=int(match[1])
    if not 1<=n<=1024:
        raise ValueError('Invalid state width')
    inputs=sig.inputs[:-1]
    if match[2] and (dict(inputs).get(match[2])!=1 or not re.search('rst|reset|clr|clear|scrub',match[2],re.I)):
        raise ValueError('Expected a one-bit reset input or RESET NONE')
    reset=[match[2],int(match[3])] if match[2] else None
    body=match[4].strip()
    # Name and width validation, then independent type/elaboration check.
    args=inputs+[('state',n)]
    out=[('packed_result',n+sum(w for _,w in sig.outputs))]
    kernel._definition('spec',args,out,body)
    _,err=kernel.evaluate(args,out,body,[{a:0 for a,_ in args}])
    if err:
        raise ValueError(err[:600])
    return dict(body=body,bits=n,reset=reset,visible=False)


def build(dest,item,ask):
    dest.mkdir(parents=True,exist_ok=True)
    sig=signature(item)
    if not sig.clock:
        return dict(kind='reuse_B',examples=[],files={})
    if 'state' in dict(sig.inputs) or 'packed_result' in dict(sig.inputs):
        return dict(kind='reserved',examples=[],files={})
    result=dict(kind='extended',examples=[l.label for l in chosen(item)],readings=[])
    for i in range(2):
        prev=err=''
        for a in range(2):
            answer=ask(dest/f'reading{i}_{a}.json',prompt(item,sig,i,prev,err),830+3*i+a,3072)
            if 'UNSUPPORTED' in answer:
                break
            try:
                parsed=parse(sig,answer)
            except ValueError as exc:
                prev,err=answer,str(exc)
                continue
            pair.seal(dest/f'state{i}.json',parsed)
            result['readings'].append(i)
            break
    if result['readings']:
        result['spec']=pair.sha(dest/f"state{result['readings'][0]}.json")
    return dict(result,files=fingerprint(dest))
