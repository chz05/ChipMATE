"""Audit run provenance and export only categorical evidence and black-box outcomes."""
import csv
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path

import loop_score
import select_collect
from select_freeze import verified
from select_verify import (OUT, DEST, CONTROL, pair, require, fingerprint, select_spec,
                           select_import, versions)
from results.lean_select import scores

PUBLIC=Path(__file__).parent/'results'/'lean_select'


def write_csv(fields,rows):
    buf=StringIO(newline='')
    writer=csv.DictWriter(buf,fieldnames=fields,lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode()


def last_attempt(key,j):
    if key.startswith('vev2/'):
        return 'archived'
    folder=select_spec.DEST/key
    path=next(f for a in (1,0) if (f:=folder/f'reading{j}_{a}.json').is_file())
    raw=pair.read(path)
    if (folder/('AB'[j]+'.lean')).is_file():
        return 'typed'
    if 'UNSUPPORTED' in raw['content']:
        return 'unsupported'
    return 'limit' if raw['finish']=='length' else 'invalid'


def export():
    data,proofs=verified()
    freeze,choices,designs=loop_score.frozen(OUT)
    conf=pair.read(OUT/'manifest.json')
    require(conf['sealed']==pair.sha(DEST/'sealed.json') and conf['scripts']==versions(conf['scripts'])
            and conf['waveforms']==pair.sha(OUT/'waveforms.json')
            and conf['wave_files']==fingerprint(OUT/'waveforms'),'Incomplete verification records')
    stats=pair.read(OUT/'collection/scores.json')
    require(stats['frozen_sha256']==freeze and len(designs)==stats['simulations'] and
            stats['collector_sha256']==pair.sha(Path(select_collect.__file__)) and
            stats['scoring_sha256']==pair.sha(OUT/'collection/scoring.json') and
            stats['tasks'].keys()==data.keys(),'Inconsistent scoring provenance')
    waves=pair.read(OUT/'waveforms.json')
    public,details=[],[]
    baseline=pair.read(CONTROL/'sealed.json')['tasks']
    for k in sorted(data):
        row=proofs[k]
        picks=choices[k]
        recs=row['records']
        outcomes=stats['tasks'][k]
        require(picks==row['picks'] and len(outcomes)==len(recs)==len(waves[k]),'Decisions changed')
        for i,h in enumerate(picks['pool']):
            require((h is None)==(outcomes[i]=='no_submission') and
                    recs[i]==recs[picks['pool'].index(h)] and
                    outcomes[i]==outcomes[picks['pool'].index(h)],'Inconsistent duplicate')
        fields={name:'|'.join(r[attr] for r in recs)
                for name,attr in [('full','status'),('abi','abi'),('reset','reset')]}
        public.append(dict(task=k,**{arm:str(picks[arm]) for arm in loop_score.ARMS},
                           kind=row['kind'],reason=row['reasons']['lean'],
                           reason_native=row['reasons']['native_lean'],
                           outcomes='|'.join(outcomes),**fields))
        first=baseline[k]['first']
        details.append(dict(task=k,clocked=int(bool(select_import.signature(data[k]).clock)),
                            parameters=int('#' in data[k]['header']),
                            reading_a=last_attempt(k,0),reading_b=last_attempt(k,1),
                            distinct_first=len(set(picks['pool'][:3])-{None}),
                            distinct_native=len(set(picks['pool'])-{None}),
                            reference_support=first['support'][picks['vp']],
                            no_python_trace=int(all(first['p_failed'])),
                            waveform='|'.join(waves[k])))
    report=scores.summarize(public)
    direct=loop_score.summarize(choices,stats['tasks'])
    for mode,names in [('primary',('vp','lean','primary_oracle')),('native',('native','native_lean','oracle'))]:
        for suite in (*scores.SIZES,'combined'):
            for name,field in zip(names,['baseline','overlay','oracle'],strict=True):
                require(report[mode][suite][field]==direct[name][suite]['passed'],'Summary differs')
    csv_data=write_csv(scores.FIELDS,public)
    metadata=write_csv(list(details[0]),details)
    manifest=dict(csv_sha256=sha256(csv_data).hexdigest(),details_sha256=sha256(metadata).hexdigest(),
                  frozen_sha256=freeze,scoring_sha256=stats['scoring_sha256'],
                  collector_sha256=stats['collector_sha256'],simulations=len(designs),
                  positions=sum(len(p['pool']) for p in choices.values()),
                  benchmark_waveform_compatibility=stats['waveform_compatibility'],
                  controls_sha256=pair.sha(CONTROL/'sealed.json'),
                  specifications_sha256=pair.sha(select_spec.DEST/'sealed.json'),
                  verification_sha256=conf['sealed'],models=pair.read(CONTROL/'manifest.json')['checkpoints'],
                  new_lean=conf['verification']['prover'],archived_lean=list(pair.MODELS['L']))
    files={'tasks.csv':csv_data,'details.csv':metadata,
           'manifest.json':(json.dumps(manifest,indent=2,sort_keys=True)+'\n').encode()}
    for name,b in files.items():
        dest=PUBLIC/name
        require(not dest.exists() or dest.read_bytes()==b,'Refusing to replace a different archive')
    for name,b in files.items():
        (PUBLIC/name).write_bytes(b)


if __name__=='__main__':
    os.umask(0o077)
    export()
