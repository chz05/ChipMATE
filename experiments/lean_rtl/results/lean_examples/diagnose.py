"""Reproduce the stage-level effects and the separate output-cap check."""
from collections import Counter
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path


def diagnostic(group):
    selected=Counter(v['state_status'] for v in group)
    counts={
        'tasks':len(group),
        'with_state_spec':sum(int(v['state_readings'])>0 for v in group),
        'two_state_readings':sum(v['state_readings']=='2' for v in group),
        'state_agreement':sum(int(v['state_agreement']) for v in group),
        'state_status':dict(selected),
        'state_changes':sum(v['B']!=v['C'] for v in group),
        'new_full_at_same_pick':sum(v['B']==v['C'] and v['status_B']!='proved'
                                     and v['state_status']=='proved' for v in group),
        'new_full_already_passed_vp':sum(v['B']==v['C'] and v['status_B']!='proved'
            and v['state_status']=='proved' and v['baseline_pass'] for v in group),
        'corroborated_state_refutations':sum(v['state_status']=='counterexample'
            and v['state_agreement']=='1' for v in group),
        'hidden_state_proved':sum(v['state_status']=='proved' and v['import_hidden']=='1'
                                  for v in group),
        'both_certificates':sum(v['B']==v['C'] and v['status_B']=='proved'
                                and v['state_status']=='proved' for v in group),
        'B_full_with_state_witness':sum(v['status_B']=='proved' and v['state_status']=='counterexample'
                                       for v in group),
        'B_one_or_more_new_specs':sum(v['spec_B']=='1' and v['spec_A']=='0' for v in group),
        'B_lost_specs':sum(v['spec_B']=='0' and v['spec_A']=='1' for v in group),
    }
    for arm in 'ABC':
        counts[arm]={key:sum(int(v[arm+'_'+key]) for v in group)
                     for key in ['calls','limit','empty','unsupported','tokens']}
    return counts


def report(root):
    manifest=json.loads((root/'manifest.json').read_text())
    def load(name,field):
        b=(root/name).read_bytes()
        if sha256(b).hexdigest()!=manifest[field+'_sha256']:
            raise ValueError('Different '+name)
        return list(csv.DictReader(StringIO(b.decode(),newline=''),strict=True))
    rows=load('tasks.csv','csv')
    details=load('diagnostics.csv','details')
    probe=load('limit.csv','limit')
    if (len(rows)!=297 or len(set(x['task'] for x in rows))!=len(rows)
        or [r['task'] for r in rows]!=[r['task'] for r in details]):
        raise ValueError('Wrong task records')
    items=[]
    for r,d in zip(rows,details,strict=True):
        # Diagnostics stores choice indices. Tasks stores the outcome for each choice.
        if (not set(d['lessons_B'].split('|')).isdisjoint({'bell',''}) or
            len(set(d['lessons_B'].split('|')))!=3 or 'bell' in d['lessons_C'] or
            (r['clocked']=='1')!=(len(set(d['lessons_C'].split('|')))==3)):
            raise ValueError('Incorrect demonstrations')
        for arm in 'AB':
            if (d['status_'+arm]=='proved')!=(r['proof_'+arm]=='1'):
                raise ValueError('Full certificate mismatch')
        if (r['spec_C']=='1')!=(r['spec_B']=='1' or int(d['state_readings'])>0):
            raise ValueError('State specification mismatch')
        items.append(r|d|dict(baseline_pass=int(r['baseline'])))
    clocked=[v for v in items if v['clocked']=='1']
    other=[v for v in items if not v['task'].startswith('vev2/')]
    expected=set()
    for suite in ['vev2','rtllm','chipbench','cvdp']:
        keys=[v['task'] for v in clocked if v['task'].startswith(suite+'/')]
        expected.update(sorted(keys,key=lambda k:sha256(('state-cap-v1/'+k).encode()).hexdigest())[:10])
    if len(probe)!=40 or expected!={v['task'] for v in probe}:
        raise ValueError('Incorrect probe inventory')
    caps={name:dict(Counter(v[name] for v in probe))
          for name in ['short','long','short_finish','long_finish']}
    caps['newly_typed']=sum(v['long']=='typed' and v['short']!='typed' for v in probe)
    caps['lost_typed']=sum(v['long']!='typed' and v['short']=='typed' for v in probe)
    return dict(all=diagnostic(items),clocked=diagnostic(clocked),
                other141=diagnostic(other),clocked109=diagnostic([v for v in other if v['clocked']=='1']),
                limit_probe=caps)


if __name__=='__main__':
    print(json.dumps(report(Path(__file__).parent),indent=2,sort_keys=True))
