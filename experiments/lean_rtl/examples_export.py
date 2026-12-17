"""Join sealed decisions to immutable per-design outcomes. Never call a generator."""
import csv
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path

import examples_limit as limit
from examples_freeze import snapshot,OUT,PREVIOUS,pair,base,require,select_import
from results.lean_examples import scores

DEST=base.ROOT/'results'/'lean_examples'
PRIOR=base.ROOT/'results'/'lean_select'
OLD_CSV='f4d905c2651af4e69f0f3a4582875820acd29c05ee30976c60914c8ae91f5ba5'


def csv_bytes(rows):
    f=StringIO(newline='')
    writer=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return f.getvalue().encode()


def outcome_table(data):
    # Private digest-indexed cache and previously published table must agree.
    old=pair.read(base.OUT/'frozen.json')['tasks']
    prior=pair.read(base.OUT/'collection/scores.json')
    require(pair.sha(base.OUT/'frozen.json')==PREVIOUS==prior['frozen_sha256'] and
            data.keys()==old.keys()==prior['tasks'].keys(),'Wrong frozen pool')
    require(pair.sha(PRIOR/'tasks.csv')==OLD_CSV,'Previous archive drift')
    with (PRIOR/'tasks.csv').open() as f:
        public={r['task']:r for r in csv.DictReader(f)}
    require(data.keys()==public.keys(),'Task inventory drift')
    lookup={}
    for k,task in old.items():
        verdicts=prior['tasks'][k]
        require(verdicts==public[k]['outcomes'].split('|'),'Different per-design grades')
        for i,(h,outcome) in enumerate(zip(task['pool'],verdicts,strict=True)):
            if h:
                require(h==pair.sha(base.OUT/'submissions'/k/f'{i}.sv'),'Candidate changed')
            require((not h)==(outcome=='no_submission') and
                    lookup.setdefault((k,h),outcome)==outcome,'Inconsistent outcome')
    require(len([h for k,h in lookup if h])==prior['simulations'],'Missing black-box evaluations')
    return old,lookup


def reason(row):
    if row['finish']=='length':
        return 'limit'
    return 'unsupported' if 'UNSUPPORTED' in row['content'] else 'completed'


def counts(arm,key):
    folder=OUT/arm/'specs'/'all'/key
    readings=[pair.read(p) for p in sorted(folder.glob('reading*.json'))]
    return {arm+'_'+k:v for k,v in dict(calls=len(readings),
            limit=sum(reason(r)=='limit' for r in readings),
            empty=sum(not r['content'].strip() for r in readings),
            unsupported=sum(reason(r)=='unsupported' for r in readings),
            tokens=sum(r['tokens'] for r in readings)).items()}


def probes(data):
    manifest=pair.read(limit.DEST/'manifest.json')
    sealed=pair.read(limit.DEST/'sealed.json')
    require(manifest['questions']==limit.sample(data) and manifest['script']==pair.sha(Path(limit.__file__))
            and sealed['manifest']==pair.sha(limit.DEST/'manifest.json'),'Wrong token probe')
    rows=[]
    for k in limit.sample(data):
        item=data[k]
        path=limit.DEST/k/'probe.json'
        original=pair.read(OUT/'C'/'specs'/'all'/k/'reading0_0.json')
        extended=pair.read(path)
        short=limit.classify(item,original,3072)
        long=limit.classify(item,extended,limit.LIMIT)
        require(sealed['tasks'][k]==dict(status=long,finish=extended['finish'],sha=pair.sha(path))
                and original['payload']|dict(max_tokens=limit.LIMIT)==extended['payload'],
                'Cap probe changed another parameter')
        rows.append(dict(task=k,short=short,long=long,short_finish=original['finish'],
                         long_finish=extended['finish']))
    return rows


def make():
    frozen=pair.read(OUT/'frozen.json')
    snapshot_now,specs,checks=snapshot()
    require(snapshot_now==frozen,'Selection replay mismatch')
    data=pair.public()
    old,lookup=outcome_table(data)
    rows=[]
    details=[]
    for k,picks in sorted(frozen['tasks'].items()):
        pool=old[k]['pool']
        r={'task':k}
        detail=dict(task=k,**picks)
        for arm,i in picks.items():
            require(type(i) is int and 0<=i<(3 if arm.endswith('_first') else len(pool)),
                    'Selection outside candidate pool')
            verdict=lookup[k,pool[i]]
            require(verdict!='compiler_crash','Unscored selected candidate')
            r[arm]=int(verdict=='pass')
        for a in ('A','B'):
            spec=specs[a][k]
            full=checks[a][k]['records'][picks[a]]['status']
            r['spec_'+a]=int('spec' in spec)
            r['agreement_'+a]=int(spec['kind'] not in ('unresolved','single','conflicting'))
            r['proof_'+a]=int(full=='proved')
            detail['kind_'+a]=spec['kind']
            detail['status_'+a]=full
            detail['candidates_'+a]='|'.join(t['status'] for t in checks[a][k]['records'])
        c=checks['C'][k]
        state=c['records'][picks['C']] if c['records'] else {}
        status=state.get('status','unavailable')
        detail['candidates_state']='|'.join([t['status'] for t in c['records']]
                                             or ['unavailable']*len(pool))
        original_check=checks['B'][k]['records'][picks['C']]['status']
        r['spec_C']=int('spec' in specs['C'][k] or r['spec_B'])
        r['agreement_C']=int(c['agreement'] or r['agreement_B'])
        r['proof_C']=int('proved' in (status,original_check))
        r['bounded_C']=int(not r['proof_C'] and status=='bounded')
        r['clocked']=int(bool(select_import.signature(data[k]).clock))
        detail.update(state_readings=len(specs['C'][k].get('readings',[])),
                      state_agreement=int(c['agreement']),state_status=status,
                      state_initialization=int(c.get('initialization_checked',False)),
                      import_hidden=int(state.get('has_hidden',False)),
                      import_async=int(state.get('async_reset',False)),
                      lessons_B='|'.join(specs['B'][k]['examples']),
                      lessons_C='|'.join(specs['C'][k]['examples']))
        for a in 'ABC':
            r['changed_'+a]=int(pool[picks[a]]!=pool[picks['baseline']])
            detail.update(counts(a,k))
        rows.append({field:str(r[field]) for field in scores.FIELDS})
        details.append(detail)
    scores.summarize(rows)
    files={'tasks.csv':csv_bytes(rows),'diagnostics.csv':csv_bytes(details),
           'limit.csv':csv_bytes(probes(data))}
    manifest=dict(csv_sha256=sha256(files['tasks.csv']).hexdigest(),
                  details_sha256=sha256(files['diagnostics.csv']).hexdigest(),
                  limit_sha256=sha256(files['limit.csv']).hexdigest(),
                  freeze_sha256=pair.sha(OUT/'frozen.json'),sources=frozen['manifest'],
                  old_table_sha256=OLD_CSV,export_sha256=pair.sha(Path(__file__)),
                  model=pair.read(OUT/'A/specs/manifest.json')['model'],
                  candidates=pair.read(base.CONTROL/'manifest.json')['checkpoints'])
    files['manifest.json']=(json.dumps(manifest,indent=2,sort_keys=True)+'\n').encode()
    return files


def main():
    files=make()
    for name,content in files.items():
        p=DEST/name
        require(not p.exists() or p.read_bytes()==content,'Archive differs: '+name)
    for name,content in files.items():
        (DEST/name).write_bytes(content)
    print('Verified all 297 tasks against the immutable scoring archive')


if __name__=='__main__':
    os.umask(0o077)
    main()
