"""Offline sensitivity analysis. All branches locked before loading any grades."""
from pathlib import Path
import json
import os
from concurrent.futures import ThreadPoolExecutor

import cegis_score as primary
from cegis_score import score, base, pair, require
from upgrade_specs import check

ROOT=base.ROOT/'runs/cegis_all'
DEST=ROOT/'sensitivity'


def choices():
    freeze,data,controls,selected,_=primary.frozen(ROOT)
    history=pair.read(ROOT/'frozen.json')['tasks']
    audit=ROOT/'relation_audit'
    relations=pair.read(audit/'relations.json')
    require(relations['frozen']==freeze,'Different proof audit')
    arms={s:dict(selected) for s in ('main','no_veto','relation','relation_no_veto')}
    extra={}
    for k,r in history.items():
        t=r['history'][-1]
        if r['reason']=='python_regression':
            require(t['statuses']==['proved','proved'],'Expected two direct proofs')
            use=['no_veto','relation_no_veto']
        elif t['statuses']==['bounded','bounded']:
            obs=[relations['checks'][k+'/'+n] for n in 'AB']
            if not all(v['proved'] for v in obs):
                continue
            m=pair.read(ROOT/'readings/all'/k/'specs.json')['variants']
            require(m[0]['reset']==m[1]['reset'],'Different reset conventions')
            for n,ob in zip('AB',obs):
                file=audit/k/f'Relation{n}.lean'
                require(pair.sha(file)==ob['certificate'] and check.check_lean(file.read_text())[0],
                        'Invalid inductive certificate')
            use=['relation_no_veto']
            if t['agreement']>=r['history'][0]['agreement']:
                use.append('relation')
        else:
            continue
        require(t['prior_replays'] and all(t['prior_replays']) and r['attempts']>0,
                'Prior failure not resolved')
        path=ROOT/'repairs'/k/('rtl_'+str(r['attempts']))/'Native.sv'
        code=score.read_file(path)
        top=score.mate_sim.rtlflow.interface(data[k]['header'])['top']
        require(score.ve.digest(code)==t['rtl'] and
                score.mate_sim.prepare_dut(code.decode(),top)==code.decode().strip(),'Different RTL')
        extra[k]=code
        for name in use:
            arms[name][k]=t['rtl']
    return freeze,data,arms,extra


def plan():
    DEST.mkdir(parents=True,exist_ok=True)
    freeze,data,arms,extra=choices()
    digest=score.ve.seal(DEST/'frozen.json',dict(source=freeze,arms=arms,
                         scripts=base.versions(['cegis_ablation.py','cegis_relation.py','cegis_diagnose.py']),
                         audit=pair.sha(ROOT/'relation_audit/relations.json')))
    return freeze,data,arms,extra,digest


def run(dataset):
    freeze,data,arms,extra,digest=plan()
    main=pair.read(ROOT/'evaluation/scores.json')
    require(main['frozen_sha256']==freeze,'Different primary arm')
    rows=main['tasks']
    cfg=score.protocol(digest,dataset,data)
    scoring=score.ve.seal(DEST/'scoring.json',cfg)
    other={}
    if any(not k.startswith('vev2/') for k in extra):
        keys={k for k in data if not k.startswith('vev2/')}
        other,_=score.study.inputs(False,keys,None)
    def grade(k):
        require(rows[k]['baseline']==rows[k]['final'],'Original choice not retained')
        return score.evaluate(DEST,dataset,other,scoring,k,arms['relation_no_veto'][k],extra[k])[0]
    with ThreadPoolExecutor(6) as pool:
        results=dict(zip(extra,pool.map(grade,extra),strict=True))
    require(pair.sha(DEST/'frozen.json')==digest and score.protocol(digest,dataset,data)==cfg,
            'Changed sensitivity analysis')
    summary={}
    overrides={}
    for name,selections in arms.items():
        updated={k:dict(baseline=v['baseline'],final=v['final'] if selections[k]==arms['main'][k]
                        else results[k]) for k,v in rows.items()}
        summary[name]=primary.summarize(updated)
        overrides[name]={k:updated[k] for k in results if selections[k]!=arms['main'][k]}
    score.ve.seal(DEST/'scores.json',dict(parent=freeze,rule=digest,summary=summary,overrides=overrides))
    print(json.dumps({k:v['all'] for k,v in summary.items()},indent=2))


if __name__=='__main__':
    os.umask(0o077)
    run(Path(os.environ['VE_DATA']).resolve())
