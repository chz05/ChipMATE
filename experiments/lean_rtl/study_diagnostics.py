"""Recompute aggregate generation diagnostics from local, frozen trajectories."""
from collections import Counter
from itertools import combinations
import json

from paired_audit import audit
from paired_agents import ARMS, BASE, ROOT, read
from study_summary import collect, paired_test


def summarize():
    scores, _, _ = collect(ROOT, True)
    totals = audit(BASE)
    plan = {}
    for name in ('plan_review_ve', 'plan_review_more'):
        for key, record in read(ROOT/'runs'/name/'goedel/frozen.json')['tasks'].items():
            plan[('vev2/' if name=='plan_review_ve' else '')+key] = record
    if plan.keys()!=scores['plan'].keys():
        raise ValueError('Mismatched plan tasks')
    selected = {a:read(BASE/a/'frozen.json')['tasks'] for a in ARMS}
    totals['first']['missing_with_truncated_output'] = sum(
        not record['design'] and read(BASE/'first'/key/'v0.json')['finish']=='length'
        for key,record in selected['first'].items())
    for arm in ('python','lean'):
        rows = selected[arm]
        totals[arm]['rounds_used'] = Counter(len(row['history']) for row in rows.values())
        totals[arm]['benchmark_given_perfect_agreement'] = Counter(
            scores[arm][key] for key,row in rows.items() if row['best']==1.)
        totals[arm]['benchmark_without_perfect_agreement'] = Counter(
            scores[arm][key] for key,row in rows.items() if row['best']!=1.)
    pairs = {}
    for a,b in combinations(ARMS,2):
        same = [t for t,r in selected[a].items() if r['design'] and r['design']==selected[b][t]['design']]
        if any(scores[a][t]!=scores[b][t] for t in same):
            raise ValueError('Different verdicts on identical submissions')
        gained,lost,p = paired_test(scores[a],scores[b])
        pairs[a+'_to_'+b] = dict(identical_submissions=len(same), gained=gained,lost=lost,exact_p=p)
    return dict(plan=dict(calls=sum(len(v['calls']) for v in plan.values()),
                          stop=Counter(v['stop'] for v in plan.values()),
                          changed_after_review=sum(v['first']!=v['selected'] for v in plan.values())),
                generation=totals,pairs=pairs,
                functional_verdicts={k:Counter(v.values()) for k,v in scores.items()})


if __name__=='__main__':
    report=summarize()
    path=ROOT/'results/agent_study/diagnostics.json'
    path.write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
