"""Validate the blind run and publish only task IDs, categorical outcomes and counts."""
import argparse
from collections import Counter
import csv
from io import StringIO
import json
from pathlib import Path

import legacy_proof as run
import legacy_proof_score as scoring
from legacy_proof_score import ARMS, SIZES, sha, read
from proof_report import request_counts
from proof_more_report import VERDICTS, contract_outcome

DEST = run.pair.ROOT/'results/legacy_proof'
SKIPS = {'no_submission','no_reference','unsupported_timing','no_contract'}
NO_WITNESS = {'probe_match','unknown','reference_error','rtl_error','contract_error',
              'inconsistent_probe','rtl_agrees_with_contract'}
REPLACED = {'archived','repaired'}
REPAIR = REPLACED | {'kept_after_repair'}


def evidence(trace, changed):
    action = trace['action']
    blind = trace['blind']
    dec = trace['decision']
    witness = trace['witness'] is not None
    attempts = trace['attempts']
    if (action not in SKIPS | NO_WITNESS | REPAIR | {'unconfirmed'}
            or changed != (action in REPLACED)
            or (action in SKIPS) != (dec is None)
            or (trace['contract'] is None) != (dec is None)
            or (action in REPAIR | {'unconfirmed'}) != witness
            or witness != (trace['evidence']=='witness') or witness != (blind is not None)
            or blind not in (None,'invalid','abstained','disagrees','confirmed')
            or (blind=='confirmed') != (action in REPAIR)
            or (action in NO_WITNESS and action!=trace['evidence'])):
        raise ValueError('Inconsistent evidence or replacement')
    if dec is not None and (dec['status'] not in {'proved','counterexample','unknown'}
                            or dec['domain'] not in {'full','bounded'}
                            or (dec['status']=='unknown') != (action=='unknown')):
        raise ValueError('Unexpected Lean decision')
    accepted = [i for i,a in enumerate(attempts) if a['status']=='accepted']
    if (accepted != ([len(attempts)-1] if changed else []) or
            (changed and (attempts[-1]['rtl']!=trace['designs']['proof'] or
                          attempts[-1]['source'][0]!=('new' if action=='repaired' else 'archived')))):
        raise ValueError('Unverified replacement')
    # Icarus non-numeric outputs are represented as None by mate_sim.
    undefined = witness and any(v is None for row in trace['witness']['rtl'] for v in row.values())
    return dict(decision=dec['status'] if dec else 'not_checked',
                domain=dec['domain'] if dec else '', domain_size=dec['size'] if dec else 0,
                rtl_disagreement=int(witness), undefined_output=int(undefined), blind=blind or '', attempts=len(attempts),
                action=action, changed=int(changed))


def export(out):
    frozen,keys,designs = scoring.frozen_designs(out)
    cfg,protocol,scores = (read(out/f'{k}.json') for k in ('manifest','scoring','scores'))
    data,stamp = run.legacy_inputs.load()
    history,previous,old = scoring.previous.historical(keys)
    if (run.manifest(data,stamp)!=cfg or scores['frozen_sha256']!=frozen
            or scores['scoring_sha256']!=sha(out/'scoring.json')
            or protocol!=scoring.scoring_config(frozen,history,True)
            or scores['tasks'].keys()!=set(keys)):
        raise ValueError('Wrong generation, scoring version or task inventory')
    rows = []
    for k in keys:
        folder = out/k
        trace = read(folder/'trace.json')
        item = data[k]
        if old[k,'historical']!=designs[k,'baseline']:
            raise ValueError('Different baseline')
        counts = request_counts(folder,trace)
        changed = designs[k,'baseline']!=designs[k,'proof']
        ts = run.more.stimuli(k,item,run.pair.SEED,2)
        row = dict(task=k, mode='unsupported' if run.unsupported(k) else run.more.mode(k,ts),
                   original_pairs=len(item['candidates']), original_match=int(item['rate']==1.0),
                   **evidence(trace,changed),**counts)
        row['formalization'] = 'usable' if trace['contract'] else 'skipped'
        if trace['action']=='no_contract':
            row['formalization'] = contract_outcome(folder,k,item,dict(mode=row['mode'],contract=False))
        row['repair_calls'] = sum(int(n.split('-')[1])>=run.REPAIR_SEED for n in trace['responses'])
        for arm in ARMS:
            grade = scores['tasks'][k][arm]
            code = designs[k,arm]
            h = scoring.digest(code) if code else None
            if (grade['chipmate'] not in VERDICTS or (grade['chipmate']=='no_submission')!=(code is None)
                    or grade['design_sha256']!=h or trace['designs'][arm]!=h):
                raise ValueError('Unrecognized or misaligned grade')
            if h:
                cache = read(out/'evaluation'/k/h/'verdict.json')
                if (cache['outcome']!=grade['chipmate'] or cache['scoring_sha256']!=scores['scoring_sha256']
                        or cache['design_sha256']!=h or cache['task_id']!=k):
                    raise ValueError('Inconsistent fresh simulation')
            row[arm] = grade['chipmate']
        row['historical'] = previous[k]
        rows.append(row)
    return rows


def summarize(rows):
    if (Counter(r['task'].split('/')[0] for r in rows)!=SIZES
            or len({r['task'] for r in rows})!=len(rows)):
        raise ValueError('Wrong task set')
    if any(not r['changed'] and r['proof']!=r['baseline'] for r in rows):
        raise ValueError('Equal designs with different grades')
    summary = {}
    for suite in [*SIZES,'combined']:
        group = [r for r in rows if suite=='combined' or r['task'].startswith(suite+'/')]
        passed = {a:{r['task'] for r in group if r[a]=='pass'} for a in ARMS}
        base_calls = 2*sum(r['original_pairs'] for r in group)
        extra = {k:sum(r[k] for r in group) for k in ('L','Q','L_length','Q_length','repair_calls')}
        summary[suite] = dict(tasks=len(group),passed={a:len(v) for a,v in passed.items()},
            pass_rate={a:len(v)/len(group) for a,v in passed.items()},
            outcomes={a:dict(Counter(r[a] for r in group)) for a in ARMS},
            gained=sorted(passed['proof']-passed['baseline']),lost=sorted(passed['baseline']-passed['proof']),
            changed=[r['task'] for r in group if r['changed']],
            history_differences=[r['task'] for r in group if r['historical']!=r['baseline']],
            formalizations=dict(Counter(r['formalization'] for r in group)),
            decisions=dict(Counter(r['decision'] for r in group)),
            proofs=dict(Counter(r['mode']+'_'+r['domain'] for r in group if r['decision']=='proved')),
            witnesses=dict(Counter(r['decision'] for r in group if r['rtl_disagreement'])),
            undefined_outputs=[r['task'] for r in group if r['undefined_output']],
            blind=dict(Counter(r['blind'] for r in group if r['blind'])),
            actions=dict(Counter(r['action'] for r in group)),baseline_calls=base_calls,extra=extra)
    return summary


def render(out):
    rows = export(out)
    stats = summarize(rows)
    grades = read(out/'scores.json')['summary']['chipmate']
    for suite,group in stats.items():
        for a in ARMS:
            if any(grades[suite][a][k]!=group[k][a] for k in ('passed','pass_rate','outcomes')):
                raise ValueError('Aggregates differ')
    buf = StringIO()
    writer = csv.DictWriter(buf,fieldnames=list(rows[0]),lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    hashes = {f:sha(out/f) for f in ('manifest.json','frozen.json','scoring.json','scores.json')}
    report = dict(sha256=hashes,results=stats)
    return {'tasks.csv':buf.getvalue(),'summary.json':json.dumps(report,sort_keys=True,indent=2)+'\n'}


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=run.OUT)
    parser.add_argument('--write',action='store_true')
    args = parser.parse_args()
    files = render(args.out.resolve())
    if args.write:
        DEST.mkdir(parents=True,exist_ok=True)
    for name,text in files.items():
        if args.write:
            (DEST/name).write_text(text)
        elif (DEST/name).read_text()!=text:
            raise ValueError('Archive differs: '+name)
    print('Verified',sum(SIZES.values()),'tasks')
