"""Lean-triggered RTL repairs, separate from the frozen V+P control and scorer."""
import json
import subprocess

import cegis_state
import examples_replay
import upgrade_layout
import upgrade_routes
from tri_inputs import question,compat
from upgrade_specs import pair,base,check,require,signature
from upgrade_prove import verify

BUDGET=3


def prompt(item,code,events):
    return """You are repairing your current Verilog design. The original public requirement and
interface are authoritative. The runner has checked each recorded discrepancy on native RTL.
For rows, apply one rising edge per row, with inputs held stable, and read outputs after the
last edge. For inputs, evaluate the combinational result. actual is the RTL observation at
the indicated revision. expected is the mathematical prediction that exposed the discrepancy.
The other reading and the independently paired Python model are cross-checks. null means
unavailable. They can be wrong. Resolve conflicts from the original requirement. Derive the
general correction and preserve earlier fixes. Do not hardcode input cases or add test logic.
Keep the module interface, parameter defaults, resets and latency. Use ordinary synthesizable
RTL with explicit widths, one module and no initial blocks. Return one complete module in a
single fenced verilog block without explanations.

Original requirement and interface:
"""+question(item)+"\n\nCurrent RTL:\n```verilog\n"+code+"\n```\n\nChecked history:\n"+json.dumps(
            events,ensure_ascii=True,sort_keys=True,separators=(',',':'))


def expected_at(sig,spec,event):
    """A check at this input is useful in a prompt. It is never a certificate."""
    try:
        if 'inputs' in event:
            return check.values(sig,upgrade_layout.rhs(spec),[event['inputs']])[0]
        reset=spec['reset']
        if not reset or event['rows'][0].get(reset[0])!=reset[1]:
            return None
        src=examples_replay._definitions(sig,spec,spec)
        values=examples_replay._execute(src,sig,spec['bits'],spec['bits'],[event['rows']])
        value=values[-1][1]
        row={}
        for n,w in reversed(sig.outputs):
            row[n]=value & ((1<<w)-1)
            value >>= w
        return row
    except (ValueError,subprocess.TimeoutExpired):
        return None


def visible(folder,item,code,sig,spec):
    """Use the original converter then the guarded fallback. Preserve Lean indentation."""
    try:
        copy=upgrade_routes.top(item,code)
        for tag,module in [('original',verify.importer),('guarded',upgrade_routes.enhanced_import)]:
            dest=folder/tag
            imported=module.translate(dest,sig,copy)
            if imported['status']=='imported':
                _,definition=upgrade_routes.tri_proof.candidate(dest,imported)
                result=upgrade_layout.recheck(folder,sig,copy,definition,spec)
                return dict(result,route=imported['route'])
        return dict(status='unsupported')
    except (check.Invalid,subprocess.TimeoutExpired):
        return dict(status='unknown')


def stage(folder,key,item,code,specs):
    folder.mkdir(parents=True,exist_ok=True)
    check.put(folder/'Native.sv',code)
    sig=signature(item)
    if not code or verify.startup(code) or verify.interface(
            folder,verify.declaration(item['header']),code,{})!='proved':
        return [dict(status='invalid')]
    results=[]
    for name,spec in zip('AB',specs):
        dest=folder/name
        if isinstance(spec,dict):
            result=cegis_state.check_state(dest,key,item,code,spec)
        else:
            require(not sig.clock,'A visible-only temporal witness cannot be injected into Python')
            result=visible(dest,item,code,sig,spec)
        if result['status'] in ('proved','counterexample','bounded'):
            require((dest/'Spec.lean').read_text()==definition(sig,spec),'Specification drift')
        results.append(result)
    return results


def definition(sig,spec):
    if isinstance(spec,str):
        return spec
    return cegis_state.proof._definition('spec',sig.inputs[:-1],sum(w for _,w in sig.outputs),spec)


def holds(item,code,event,spec):
    if 'rows' in event:
        return cegis_state.holds(item,code,event,spec['reset'])
    code=upgrade_routes.top(item,code)
    output,error=check.simulate(signature(item),code,[event['inputs']])
    return not error and output==[event['spec']]


def decide(statuses):
    if 'counterexample' in statuses:
        return 'repair'
    if statuses==['proved','proved']:
        return 'review'
    if statuses==['proved']:
        return 'missing_second'
    return 'inconclusive'


def trajectory(folder,key,item,initial,specs,partner,ask):
    require(1<=len(specs)<=2,'Expected one or two frozen readings')
    folder.mkdir(parents=True,exist_ok=True)
    sig=signature(item)
    for name,model in zip('AB',specs):
        check.put(folder/f'Spec{name}.lean',definition(sig,model))
    history=[]
    witnesses=[]
    events=[]
    current=initial
    selected=initial
    cause='budget'
    for turn in range(BUDGET+1):
        dest=folder/f'rtl_{turn}'
        outcomes=stage(dest,key,item,current,specs)
        statuses=[x['status'] for x in outcomes]
        rate=partner.agreement(current) if turn and current else (partner.original if not turn else None)
        entry=dict(turn=turn,rtl=base.digest(current),statuses=statuses,agreement=rate,issues=[])
        history.append(entry)
        action=decide(statuses)
        if action=='review':
            if not turn:
                cause='already_proved'
            elif isinstance(specs[0],dict) and specs[0]['reset']!=specs[1]['reset']:
                cause='reset_conflict'
            elif not all(holds(item,current,w,specs[j]) for j,w in witnesses):
                cause='regression'
            elif rate is None or rate<partner.original:
                cause='python_regression'
            else:
                selected=current
                cause='accepted'
            break
        if action!='repair':
            cause=action
            break
        seen=set()
        for j,result in enumerate(outcomes):
            if result['status']!='counterexample':
                continue
            w=result['witness']
            keyin='rows' if 'rows' in w else 'inputs'
            tag=json.dumps([w[keyin],w['spec']],sort_keys=True)
            if tag in seen:
                continue
            seen.add(tag)
            require(w['spec']!=w['rtl'],'Invalid discrepancy')
            second=(expected_at(sig,specs[1-j],w) if len(specs)==2 else None)
            observation=partner.observe(w)
            event=dict(revision=turn,reading='AB'[j],actual=w['rtl'],expected=w['spec'],
                       other_reading=second,paired_python=observation)
            event[keyin]=w[keyin]
            events.append(event)
            witnesses.append((j,w))
            entry['issues'].append(event)
        require(entry['issues'],'No reproduced mismatch')
        if turn==BUDGET:
            break
        text=prompt(item,current,events)
        if len(text.encode())>27000:
            cause='context'
            break
        raw=ask(dest/'response.json',text,980+turn,4096)
        top=pair.sim.rtlflow.interface(item['header'])['top']
        current=compat.normalize(pair.prompts.extract_verilog(raw),top)
    check.put(folder/'Selected.sv',selected)
    return dict(reason=cause,attempts=len(history)-1,history=history,selected=base.digest(selected),
                original=base.digest(initial),specs=[pair.sha(folder/f'Spec{n}.lean') for n in 'AB'[:len(specs)]])
