"""Rebuild the two-by-two comparison from categorical records. No hidden tests."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path

HERE=Path(__file__).resolve().parent
RUN=HERE.parents[1]/'runs/cegis_all'
ARMS=('main','no_veto','relation','relation_no_veto')


def read(p):
    return json.loads(p.read_bytes())


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def require(value):
    if not value:
        raise ValueError('Inconsistent sensitivity archive')


def export():
    path=RUN/'sensitivity'
    study=read(path/'scores.json')
    locked=read(path/'frozen.json')
    relations=read(RUN/'relation_audit/relations.json')
    require(study['rule']==digest(path/'frozen.json') and
            locked['audit']==digest(RUN/'relation_audit/relations.json') and
            study['parent']==locked['source']==relations['frozen']==digest(RUN/'frozen.json'))
    obs={}
    for label,r in relations['checks'].items():
        obs[label]={k:r[k] for k in ('cbits','sbits','proved')}
        if r['proved']:
            obs[label]['method']='state_pairs' if 'states' in r else 'bit_equalities'
            obs[label]['terms']=r.get('states',len(r.get('pairs',[])))
            obs[label]['certificate']=r['certificate']
    result=dict(parent=locked['source'],audit=locked['audit'],selection=study['rule'],
                evidence=obs,changes=study['overrides'],summary=study['summary'])
    check(result)
    out=HERE/'sensitivity.json'
    text=json.dumps(result,sort_keys=True,indent=2)+'\n'
    require(not out.exists() or out.read_text()==text)
    out.write_text(text)


def check(data):
    require(data['parent']==read(HERE/'manifest.json')['inputs']['full']['frozen_sha256'])
    with (HERE/'full.csv').open() as f:
        rows={r['task']:r for r in csv.DictReader(f)}
    require(len(rows)==297 and set(data['changes'])==set(ARMS))
    veto={k for k,r in rows.items() if r['reason']=='python_regression'}
    possible={k for k,r in rows.items() if r['statuses'].split(';')[-1]=='bounded|bounded'}
    obs=data['evidence']
    require(set(obs)=={k+'/'+letter for k in possible for letter in 'AB'})
    full={k for k in possible if all(obs[k+'/'+letter]['proved'] for letter in 'AB')}
    kept={k for k in full if float(rows[k]['agreement_last'])>=float(rows[k]['agreement_first'])}
    expected=[set(),veto,kept,veto|full]
    for name,keys in zip(ARMS,expected,strict=True):
        edits=data['changes'][name]
        require(set(edits)==keys)
        for k,r in edits.items():
            require(rows[k]['baseline']==r['baseline']==rows[k]['final']
                    and r==data['changes']['relation_no_veto'][k])
        for suite,reported in data['summary'][name].items():
            group={k:r for k,r in rows.items() if suite=='all' or k.startswith(suite+'/')}
            a={k for k,r in group.items() if r['baseline']=='pass'}
            b={k for k,r in group.items() if edits.get(k,r)['final']=='pass'}
            n=len(group)
            require(reported==dict(n=n,baseline=len(a),final=len(b),baseline_rate=len(a)/n,
                                    final_rate=len(b)/n,gained=len(b-a),lost=len(a-b)))
        print(name,format(data['summary'][name]['all']['final_rate'],'.2%'))


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--export',action='store_true')
    if p.parse_args().export:
        export()
    else:
        check(read(HERE/'sensitivity.json'))
