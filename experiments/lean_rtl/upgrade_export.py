"""Attach the original digest-bound grades only after all choices have been frozen."""
from collections import defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
from upgrade_specs import ROOT, OLD, pair, base, require
import upgrade_freeze as freeze
from examples_export import csv_bytes, outcome_table, OLD_CSV
from results.lean_upgrade import scores

DEST=base.ROOT/'results/lean_upgrade'


def digest(b):
    return sha256(b).hexdigest()


def generate():
    require((ROOT/'frozen.json').exists(),'Choices missing')
    locked=pair.read(ROOT/'frozen.json')
    require(locked['sources']==freeze.sources(),'Changed archive')
    require(freeze.replay()==locked['tasks'],'Selections changed')
    data=pair.public()
    controls=base.verify(data)
    old,lookup=outcome_table(data)
    rows=[]
    meta=locked['sources']['stages']
    raw={s:pair.read(ROOT/s/'sealed.json')['tasks'] for s in meta}
    layout=defaultdict(list)
    for rec in raw['layout'].values():
        require(rec['task'] in controls,'Unknown layout task')
        pool=controls[rec['task']]['pool']
        require(0<=rec['index']<len(pool) and rec['status'] in
                ('proved','counterexample','unknown','unreplayed'),'Bad layout check')
        layout[rec['task']].append(rec)
    jobs=[]
    for j,r in sorted(raw['cap'].items()):
        a,s,name,i=j.split('/')
        jobs.append(dict(task=s+'/'+name,phase='cap',channel=a,reading=i,stage='whole',
                         finish=pair.read(ROOT/'cap/all'/j/'answer.json')['finish'],
                         result=r['status'],tokens=r['tokens']))
    for j,r in sorted(raw['split'].items()):
        key,i=j.rsplit('/',1)
        for t,part in enumerate(('layout','next','output')):
            path=ROOT/'split/all'/j/f'reading{i}_{t}.json'
            if not path.exists():
                break
            rec=pair.read(path)
            jobs.append(dict(task=key,phase='split',channel='C',reading=i,stage=part,
                             finish=rec['finish'],result=r['reason'] if part==r['stage'] else 'typed',
                             tokens=rec['tokens']))
    for k,t in sorted(locked['tasks'].items()):
        ctrl=controls[k]
        require(ctrl['pool']==t['pool']==old[k]['pool'] and
                ctrl['native']==t['baseline']==old[k]['native'],'Pool mismatch')
        r=dict(task=k,baseline=ctrl['native'])
        for name in scores.STAGES:
            row=t['states'][name]
            r[name]=row['index']
            for field in scores.FLAGS:
                r[name+'_'+field]=int(row[field])
        for name in scores.CHOICES:
            require(type(r[name]) is int and 0<=r[name]<len(ctrl['pool']),'Wrong index')
            grade=lookup[k,ctrl['pool'][r[name]]]
            require(grade!='compiler_crash','Ungraded choice')
            r[name+'_pass']=int(grade=='pass')
        for stage in ['long','decomp']:
            entry=raw[stage][k]
            r[stage+'_state']=len(entry['readings'])
            r[stage+'_agreed']=int(raw[stage+'_checks'][k]['state']['agreement'])
        repair=raw['repair'][k]
        r['attribution']=repair['attribution']
        r['repair']=repair['repair']
        r['recovered']=repair['recovered']
        for path in sorted((ROOT/'repair/all'/k).glob('answer*.json')):
            record=pair.read(path)
            jobs.append(dict(task=k,phase='repair',channel='L',reading=path.stem[-1],stage='review',
                             finish=record['finish'],result=repair['repair'],tokens=record['tokens']))
        outputs=raw['routes'][k]['extra']
        idx=r['import']
        attempts=[v[idx] for v in outputs.values() if v[idx]]
        r['route_attempt']=int(bool(attempts))
        r['route_proved']=int(any(x['status']=='proved' and not x.get('diagnostic_only')
                                  for x in attempts))
        r['reset_proved']=int(any(x['status']=='proved' and x.get('diagnostic_only') for x in attempts))
        r['route_refuted']=int(any(x['status']=='counterexample' for x in attempts))
        # One design may occur at multiple indices. Match its frozen RTL digest.
        checks=layout[k]
        selected=[z for z in checks if ctrl['pool'][z['index']]==ctrl['pool'][r['witness']]]
        r['layout_checks']=len(checks)
        for status,total,flag in [('proved','layout_proved','layout_selected'),
                                  ('counterexample','layout_cex','layout_selected_cex')]:
            r[total]=sum(z['status']==status for z in checks)
            r[flag]=int(any(z['status']==status for z in selected))
        rows.append(r)
    prior=base.ROOT/'results/lean_examples/tasks.csv'
    files={'tasks.csv':csv_bytes(rows),'requests.csv':csv_bytes(jobs)}
    info=dict(sha256={k:digest(v) for k,v in files.items()},pool=OLD_CSV,prior=pair.sha(prior),
              sources=meta,freeze=pair.sha(ROOT/'frozen.json'),previous=pair.sha(OLD/'frozen.json'),
              lean=pair.read(ROOT/'cap/manifest.json')['checkpoint'],
              agents=pair.read(base.CONTROL/'manifest.json')['checkpoints'],
              checked=locked['rechecked'],export=pair.sha(Path(__file__)))
    files['manifest.json']=(json.dumps(info,indent=2,sort_keys=True)+'\n').encode()
    scores.report(info,files,DEST)
    return files


def main():
    files=generate()
    for f,content in files.items():
        path=DEST/f
        require(not path.exists() or path.read_bytes()==content,'Immutable file differs '+f)
    for f,content in files.items():
        (DEST/f).write_bytes(content)
    print('Verified pool, hashes and selections for 297 tasks')


if __name__=='__main__':
    os.umask(0o077)
    main()
