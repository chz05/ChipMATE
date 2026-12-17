"""Validate new obligations on the original pool before applying any outcomes."""
import argparse
from contextlib import ExitStack
import os
import examples_fixed as fixed
import examples_temporal as temporal
import select_verify as verify
import upgrade_obligations as obligations
import upgrade_specs as u
from upgrade_specs import ROOT, OLD, pair, base, require, signature, fingerprint

PIN='efa0816c383ba62aaaee6f6a25e980e5f450ea683eefe098ffca2cf071c953e8'
VERIFY_FILES=['upgrade_prove.py','examples_proof.py','examples_replay.py','examples_import.py',
              'examples_temporal.py','select_verify.py','select_reset.py','select_default.py',
              'tri_sequence.py','tri_proof.py','tri_import.py','tri_vp.py','dual_agent.py',
              'livehd_import/livehd_import.py','proof_pilot.py','mate_sim.py']


def historical(data,controls):
    require(pair.sha(OLD/'frozen.json')==PIN,'Historical selections changed')
    old=pair.read(OLD/'frozen.json')
    manifest=old['manifest']
    require(manifest['baseline']==pair.sha(base.CONTROL/'sealed.json') and
            old['tasks'].keys()==data.keys(),'Different baseline')
    for a in 'BC':
        for st in ('specs','checks'):
            require(pair.sha(OLD/a/st/'sealed.json')==manifest['stages'][a][st],
                    'Frozen evidence changed')
    b=fixed.verify_records('B',data)
    c=temporal.load(data)
    for k,ctrl in controls.items():
        t=old['tasks'][k]
        require(t['baseline']==ctrl['native'] and ctrl['pool']==b[k]['picks']['pool']
                and 0<=t['C']<len(ctrl['pool']),'Invalid historical selection')
    return old['tasks'],b,c


def cfg(stage):
    return dict(specs=pair.sha(ROOT/stage/'sealed.json'),control=pair.sha(base.CONTROL/'sealed.json'),
                source=PIN,scripts=base.versions(VERIFY_FILES+obligations.FILES),
                original_import=verify.importer.config(verify.dual.inputs()))


def state_checks(dest,k,item,codes,folder,indices):
    # Same formal obligations as examples_temporal.task, with relocatable paths.
    rec=dict(records=[],agreement=False)
    if not indices:
        return rec
    sig=signature(item)
    models=[pair.read(folder/f'state{i}.json') for i in indices]
    reset=models[0]['reset']
    args=sig.inputs[:-1]
    if any(m['reset']!=reset for m in models):
        return dict(rec,conflict='reset')
    ready=True
    for i,m in enumerate(models):
        work=dest/f'reading_{i}'
        if reset is None:
            valid=temporal.visible(work,args,sig.outputs,m)
            m['visible']=valid
        else:
            valid=temporal.proof.initialized(work,args,sig.outputs,m,reset)
        ready=ready and valid
    rec['initialization_checked']=ready
    if len(models)==2:
        cross=temporal.proof.prove(dest/'agreement',args,sig.outputs,*models,
                                   reset,temporal.HORIZON)
        rec['cross_check']=cross['status']
        rec['agreement']=cross['status']=='proved' and ready
        if cross['status']=='unknown':
            return dict(rec,conflict='interpretations')
    distinct={}
    for i,code in enumerate(codes):
        if code not in distinct:
            result=temporal.check_candidate(dest/str(i),k,item,code,sig,models[0],
                                            rec['agreement'],ready)
            distinct[code]=dict(result,index=i)
        rec['records'].append(distinct[code])
    return rec


def codes_for(k,item,ctrl):
    codes=base.pool_codes(k,item,ctrl['turns'])
    require(list(map(base.digest,codes))==ctrl['pool'],'Candidate changed')
    return codes


def check_stage(stage,data):
    return u.gen.check_stage(ROOT/(stage+'_checks'),cfg(stage),data.keys())


def run(stage):
    data=pair.public()
    controls=base.verify(data)
    historical(data,controls)
    specs=obligations.load(stage,data)
    work=ROOT/(stage+'_checks')
    source=ROOT/stage/'all'
    # select_verify.task uses these paths for reading an obligation and writing certificates.
    verify.DEST=work/'all'
    verify.select_spec.DEST=source
    with ExitStack() as stack:
        endpoints=u.Fleet(stack,4) if any(v['visible'] for v in specs.values()) else None
        def one(k):
            row=specs[k]
            item=data[k]
            ctrl=controls[k]
            dest=work/'all'/k
            visible=None
            if row['visible']:
                ob=dict(kind=row['visible'],spec=row['visible_sha'])
                visible=verify.task(k,item,ctrl,ob,endpoints.ask)
                visible.pop('files')
            seq=state_checks(dest/'steps',k,item,codes_for(k,item,ctrl),source/k,row['readings'])
            return dict(visible=visible,state=seq,files=fingerprint(dest))
        keys=sorted(data,key=lambda k:(not bool(specs[k]['visible'] or specs[k]['readings']),
                                      -len(controls[k]['pool']),k))
        u.execute(work,lambda:cfg(stage),keys,one,22)
    require(controls==base.verify(data) and specs==obligations.load(stage,data),'Inputs changed')


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument('stage',choices=['long','decomp'])
    run(parser.parse_args().stage)
