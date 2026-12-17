"""Apply the guarded decoder to the combinational parts of an explicit state machine."""
import re
import subprocess
import examples_import as original
import examples_temporal as timecheck
import enhanced_import as guard
from upgrade_specs import ROOT, OLD, pair, signature, check


def translate(item,code):
    # Keep the existing restrictions on memory, clock, hidden state, and reset.
    sig=signature(item)
    source,names=original._prepare(item,guard._clean(code))
    top,_=original.rtlflow.ports(item['header'])
    original._need(re.fullmatch(original.rtlflow.IDENT,top),'Invalid top')
    module=original.select_reset._netlist(source,top)
    updates,resets,control,comb=original._clocked(module,sig)
    bank,fields,visible=original._layout(module,sig,updates,names)
    updated=guard._combinational(comb)
    reset=[*control,sum(resets[q]<<i for i,q in enumerate(bank))] if control else None
    lines=[]
    def step(phase,state):
        return original._step(sig,module,bank,updates,reset,updated,phase,state,lines)
    update=step('update','p_state')
    lines.append('let updated := '+update)
    outputs=step('observe','updated')
    body='\n'.join([*lines,'updated ++ '+outputs])
    circuit=dict(bits=len(bank),state=fields,visible=visible,reset=reset,body=body,clock=sig.clock)
    timecheck.proof._definition('circuit',sig.inputs[:-1],sum(w for _,w in sig.outputs),circuit)
    return circuit


def verify(folder,key,item,code,model,earlier):
    sig=signature(item)
    folder.mkdir(parents=True,exist_ok=True)
    try:
        circuit=translate(item,code)
    except (ValueError,KeyError,TypeError,IndexError,OverflowError,RecursionError,subprocess.TimeoutExpired):
        return dict(status='unsupported')
    args=sig.inputs[:-1]
    reset=model['reset']
    if not reset:
        model=dict(model,visible=timecheck.visible(folder/'visible',args,sig.outputs,model))
    trace=timecheck.replay.replay(folder,item,code,circuit,model,reset)
    if trace['status']=='counterexample':
        votes=[]
        if reset and earlier['agreement'] and earlier['initialization_checked']:
            votes=timecheck.references(key,item,trace['witness'])
        return dict(trace,votes=votes,route='guarded_state')
    if trace['status']!='matched':
        return dict(status='unreplayed')
    result=timecheck.proof.prove(folder,args,sig.outputs,circuit,model,reset,timecheck.HORIZON)
    if result['status']=='proved' and reset and (not earlier['initialization_checked'] or
            not timecheck.proof.initialized(folder/'init',args,sig.outputs,circuit,reset)):
        return dict(status='conditional')
    return dict(result,route='guarded_state')


def extra(dest,key,item,codes,sources):
    output={}
    for name,earlier in sources.items():
        if not earlier['records']:
            continue
        parent={'C':OLD/'C/specs','D_state':ROOT/'long','split':ROOT/'decomp'}[name]
        first=next(iter(sorted((parent/'all'/key).glob('state[01].json'))))
        model=pair.read(first)
        memo={}
        for i,(code,row) in enumerate(zip(codes,earlier['records'],strict=True)):
            if code and code not in memo and row['status']=='unsupported':
                result=verify(dest/name/str(i),key,item,code,model,earlier)
                memo[code]=dict(result,index=i)
        if memo:
            output[name]=[memo.get(code) for code in codes]
    return output
