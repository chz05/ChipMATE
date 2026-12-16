"""Publish only task-level counts and grades from fully replayed, frozen submissions."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

import proof_pilot as pilot
import proof_score as scoring
from proof_score import read, sha

DEST = pilot.ROOT/'results/proof_pilot'
BENCHES = ('chipmate', 'verilogeval')
STATES = ('proved','counterexample','unknown','unchecked')


def summarize_trace(trace):
    control, proof = (trace['arms'][a] for a in pilot.ARMS)
    cr, pr = control['rounds'], proof['rounds']
    for field in ('verilog','references'):
        if cr[0][field] != pr[0][field]:
            raise ValueError('Unequal initial candidates')
    if [x['check'] for x in cr[0]['checks']] != [x['check'] for x in pr[0]['checks']]:
        raise ValueError('Unequal initial simulation')
    checks = [c for r in pr for c in r['checks']]
    counts = Counter(c['status'] for c in checks)
    if set(counts)-set(STATES) or len(checks)!=len(pr)*pilot.N:
        raise ValueError('Unexpected proof results')
    if any(c.get('replay_error') for c in checks):
        raise ValueError('Inspect failed RTL witness replays')
    examples = [c['example'] for c in checks if c['example']]
    if len(examples)!=counts['counterexample']:
        raise ValueError('Missing example')
    witnesses = {tuple(sorted(e['inputs'].items())) for e in examples}
    if len(witnesses)!=proof['witnesses']:
        raise ValueError('Incorrect witness count')
    selected = proof['selected']
    decision = 'none'
    if selected is not None:
        t,i = selected
        chosen = pr[t]['checks'][i]
        decision = chosen['status']
        if pilot.eligible(chosen)!=(proof['stop']=='proved_and_matched'):
            raise ValueError('Inconsistent stopping reason')
    feedback = sum(r['feedback_with_witness'] for r in pr)
    contract_calls = sum(name.startswith(('L-901-', 'L-902-')) for name in trace['responses'])
    if contract_calls not in (1,2):
        raise ValueError('Unexpected formalization count')
    return dict(control_turns=len(cr), proof_turns=len(pr), contract_calls=contract_calls,
                contract=int(trace['contract']!=pilot.digest('')),
                **{k:counts[k] for k in STATES}, witnesses=len(witnesses),
                unseen=int(any(e['new_input'] for e in examples)), feedback_turns=feedback,
                selected_status=decision, accepted=int(proof['stop']=='proved_and_matched'),
                new_requests=len(trace['responses']))


def request_counts(folder, trace):
    files={f.name:f for f in (folder/'requests').glob('*.json')}
    if {name:sha(path) for name,path in files.items()}!=trace['responses']:
        raise ValueError('Response hashes changed')
    counts=Counter()
    for name,path in files.items():
        role=name.split('-',1)[0]
        row=read(path)
        if role not in ('L','Q') or row['finish'] not in ('stop','length'):
            raise ValueError('Unknown request type or finish reason')
        counts[role]+=1
        counts[role+'_length']+=row['finish']=='length'
    return {k:counts[k] for k in ('L','Q','L_length','Q_length')}


def export(out):
    freeze,keys,_ = scoring.frozen_designs(out)
    scores=read(out/'scores.json')
    traces=read(out/'traces.json')
    if (scores['frozen_sha256']!=freeze or scores['scoring_sha256']!=sha(out/'scoring.json')
            or scores['tasks'].keys()!=set(keys) or traces.keys()!=set(keys)):
        raise ValueError('Mismatched scoring or trace manifest')
    data=[]
    for key in keys:
        folder=out/key
        trace=read(folder/'trace.json')
        if sha(folder/'trace.json')!=traces[key] or trace['contract']!=pilot.digest(read(folder/'contract.json')['expression']):
            raise ValueError('Mismatched trace')
        row=dict(task=key[5:], **summarize_trace(trace), **request_counts(folder, trace))
        grades=scores['tasks'][key]
        for arm in scoring.ARMS:
            code=grades[arm]['design_sha256']
            if arm in pilot.ARMS:
                arm_trace=trace['arms'][arm]
                selection=arm_trace['selected']
                expected=None
                if selection is not None:
                    t,i=selection
                    expected=arm_trace['rounds'][t]['verilog'][i]
                if code!=expected:
                    raise ValueError('Wrong submitted candidate')
            for bench in BENCHES:
                status=grades[arm][bench]
                if status not in scoring.ve.STATUSES[bench] | {'no_submission'}:
                    raise ValueError('Unrecognized verdict')
                row[bench+'_'+arm]=status
        row['changed']=int(grades['control']['design_sha256']!=grades['proof']['design_sha256'])
        data.append(row)
    return data


def summarize(rows):
    n=len(rows)
    result=dict(tasks=n)
    for bench in BENCHES:
        passed={k:{r['task'] for r in rows if r[bench+'_'+k]=='pass'} for k in scoring.ARMS}
        result[bench]=dict(passed={k:len(v) for k,v in passed.items()},
                           gained=sorted(passed['proof']-passed['control']),
                           lost=sorted(passed['control']-passed['proof']),
                           accepted_but_failed=[r['task'] for r in rows if r['accepted']
                                                and r['task'] not in passed['proof']])
    result['task_counts']={k:sum(bool(r[k]) for r in rows) for k in
                           ('contract','proved','counterexample','unknown','unseen',
                            'feedback_turns','accepted','changed')}
    result['task_counts']['changed_after_feedback']=sum(r['changed'] and bool(r['feedback_turns']) for r in rows)
    result['totals']={k:sum(r[k] for r in rows) for k in
                      (*STATES,'witnesses','feedback_turns','contract_calls','new_requests')}
    result['logical_calls']={k:sum(2*pilot.N*r[k+'_turns'] + (r['contract_calls'] if k=='proof' else 0)
                                   for r in rows) for k in pilot.ARMS}
    if 'L' in rows[0]:
        result['fresh_requests']={k:sum(r[k] for r in rows) for k in ('L','Q','L_length','Q_length')}
    return result


def render(data, out):
    buf=StringIO()
    writer=csv.DictWriter(buf,fieldnames=list(data[0]),lineterminator='\n')
    writer.writeheader()
    writer.writerows(data)
    results=summarize(data)
    results['digests']={name:sha(out/name) for name in
                        ('manifest.json','traces.json','frozen.json','scoring.json','scores.json')}
    results['digests']['tasks.csv']=sha256(buf.getvalue().encode()).hexdigest()
    return {'tasks.csv':buf.getvalue(),'summary.json':json.dumps(results,indent=2,sort_keys=True)+'\n'}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=pilot.OUT)
    parser.add_argument('--write',action='store_true')
    args=parser.parse_args()
    files=render(export(args.out),args.out)
    for name,text in files.items():
        path=DEST/name
        if args.write:
            path.parent.mkdir(exist_ok=True)
            path.write_text(text)
        elif path.read_text()!=text:
            raise ValueError('Published artifact differs: '+name)
    print(files['summary.json'],end='')
