"""Check frozen explicit-state specifications with independent certificates and replay."""
from dataclasses import replace
import os
from pathlib import Path

import examples_run as gen
import examples_fixed as fixed
import examples_import as importer
import examples_proof as proof
import examples_replay as replay
import select_base as base
import select_import
import tri_vp
from dual_checks import Invalid,check_lean,lean,put
from examples_run import OUT,fingerprint,pair,require

DEST=OUT/'C'/'checks'
HORIZON=4


def config():
    cfg=fixed.settings('C')
    cfg.update(horizon=HORIZON)
    cfg['scripts'].update(base.versions(['examples_temporal.py','examples_state.py',
                  'examples_proof.py','examples_replay.py','examples_import.py']))
    return cfg


def visible(dest,ins,outs,model):
    """The model's private state must actually be the entire visible post-edge word."""
    width=sum(w for _,w in outs)
    if model['bits']!=width:
        return False
    definition=proof._definition('stepFn',ins,width,model)
    variables=''.join(f' (arg{i} : BitVec {w})' for i,(_,w) in enumerate(ins))
    params=''.join(f' arg{i}' for i in range(len(ins)))
    source=lean._PRE+definition+f"""
theorem verified{variables} (q : BitVec {width}) :
    BitVec.extractLsb' {width} {width} (stepFn{params} q) =
    BitVec.extractLsb' 0 {width} (stepFn{params} q) := by
  unfold stepFn
  bv_decide
#print axioms verified
"""
    if not check_lean(source)[0]:
        return False
    dest.mkdir(parents=True,exist_ok=True)
    put(dest/'Visible.lean',source)
    return True


def references(key,item,trace):
    """Execute existing Python code on a witness, with no new reference generation."""
    signal=pair.sim.stimuli(item['header'],pair.SEED)
    texts=base.responses(base.CONTROL/'python'/key,item)
    replay_signal=replace(signal,rows=trace['rows'],offset=0,tb='')
    votes=[]
    for text in texts:
        pred,error=tri_vp._python(pair.prompts.extract_python(text),replay_signal)
        votes.append(tri_vp._label(pred[-1] if not error and pred else None,signal.outputs,trace))
    return votes


def check_candidate(folder,key,item,code,sig,spec,agreed,ready):
    if not code:
        return dict(status='missing')
    try:
        circuit=importer.translate(item,code)
    except Invalid:
        return dict(status='unsupported')
    folder.mkdir(exist_ok=True,parents=True)
    reset=spec['reset']
    args=sig.inputs[:-1]
    outputs=sig.outputs
    trace=replay.replay(folder,item,code,circuit,spec,reset)
    info=dict(bits=circuit['bits'],has_hidden=not circuit['visible'],async_reset=bool(circuit['reset']))
    if trace['status']=='unknown':
        return dict(info,status='unreplayed')
    if trace['status']=='counterexample':
        votes=references(key,item,trace['witness']) if agreed and ready and reset else []
        return dict(info,status='counterexample',votes=votes)
    require(trace['status']=='matched','Unknown replay status')
    result=proof.prove(folder,args,outputs,circuit,spec,reset,HORIZON)
    if result['status']=='proved' and reset and (not ready or
            not proof.initialized(folder/'init',args,outputs,circuit,reset)):
        # Even full equality from a common state does not align two unknown power-on states.
        return dict(info,status='conditional')
    return dict(info,**result)


def task(key,item,control,obligation):
    folder=DEST/'all'/key
    folder.mkdir(exist_ok=True,parents=True)
    sig=select_import.signature(item)
    result=dict(kind=obligation['kind'],agreement=False,records=[])
    if not sig.clock or not obligation.get('readings'):
        return dict(result,files={})
    models=[pair.read(OUT/'C'/'specs'/'all'/key/f'state{i}.json') for i in obligation['readings']]
    inputs,outputs=sig.inputs[:-1],sig.outputs
    reset=models[0]['reset']
    if any(m['reset']!=reset for m in models):
        return dict(result,files={},conflict=True)
    ready=True
    for i,m in enumerate(models):
        if reset is None:
            m['visible']=visible(folder/f'reading_{i}',inputs,outputs,m)
            ready=ready and m['visible']
        else:
            init=proof.initialized(folder/f'reading_{i}',inputs,outputs,m,reset)
            ready=ready and init
    if len(models)==2:
        agreement=proof.prove(folder/'agreement',inputs,outputs,*models,reset,HORIZON)
        result['cross_check']=agreement['status']
        result['agreement']=agreement['status']=='proved' and ready
        if agreement['status']=='unknown':
            return dict(result,files=fingerprint(folder),conflict=True)
    result['initialization_checked']=ready
    result['diagnostic_only']=not result['agreement']
    codes=base.pool_codes(key,item,control['turns'])
    require([base.digest(c) for c in codes]==control['pool'],'Changed source')
    distinct={}
    for i,c in enumerate(codes):
        if c not in distinct:
            row=check_candidate(folder/str(i),key,item,c,sig,models[0],result['agreement'],ready)
            distinct[c]=dict(row,index=i)
        result['records'].append(distinct[c])
    return dict(result,files=fingerprint(folder))


def load(data):
    return gen.check_stage(DEST,config(),data.keys())


def main():
    data=pair.public()
    controls=base.verify(data)
    obligations=fixed.spec_records('C',data)
    keys=sorted(data,key=lambda k:('spec' not in obligations[k],-len(controls[k]['pool']),k))
    gen.execute(DEST,config,keys,lambda k:task(k,data[k],controls[k],obligations[k]),20)
    require(base.verify(data)==controls and obligations==fixed.spec_records('C',data),
            'Evidence changed while checking transitions')


if __name__=='__main__':
    os.umask(0o077)
    main()
