"""Export decisions, counters and verdicts only. No responses, sources or diagnostics."""
import csv
from collections import Counter
from io import StringIO
import json

import tri_freeze as audit
import tri_score as grader
from tri_inputs import OUT, ROOT, ROLES, fingerprint, pair, require
from results.tri_ve import scores

DEST = ROOT/'results'/'tri_ve'
ACTIONS = {'first','vp','control','rerank','retain','new_rtl','new_spec','python_repair'}


def describe(role, results):
    def load(stage):
        return pair.read(OUT/stage/role/'sealed.json')['tasks']
    decisions = load('decisions')
    extra = load('traces')
    initial = load('initial')
    def votes(k):
        row = decisions[k]
        if extra[k]['choice']['action']=='python_repair' or row['choices']['import']['action']=='new_rtl':
            return True
        if row['choices']['repair']['action']=='new_rtl':
            return True
        return row['control']['support'][row['index']] >= 1
    arm = role.lower()+'_trace'
    rows = {k:r['choice'] for k,r in extra.items()}
    def group(support):
        ks = [k for k,r in rows.items() if r['status']=='proved' and votes(k)==support]
        return dict(tasks=len(ks),passed=sum(results[k][arm]=='pass' for k in ks))
    return dict(specs=Counter(x['status'] for x in initial.values()),
                initial_selection=Counter(x['choices']['select']['status'] for x in decisions.values()),
                attribution=Counter(x['attribution'] for x in decisions.values()),
                proposals=Counter(a['kind'] for x in decisions.values() for a in x['attempts']),
                trace_tasks=sum(bool(x['attempts']) for x in extra.values()),
                trace_attempts=Counter(a['status'] for x in extra.values() for a in x['attempts']),
                final=Counter(x['status'] for x in rows.values()),
                final_proved_with_python=group(True),final_proved_without_python=group(False))


def main():
    require(audit.NAMES==grader.ARMS==scores.ARMS,'Unexpected policy list')
    freeze, tasks, _ = grader.frozen(OUT)
    grade = pair.read(OUT/'evaluation/scores.json')
    manifest = pair.read(OUT/'manifest.json')
    require(grade['frozen_sha256']==freeze and grade['tasks'].keys()==tasks.keys()
            and grade['scoring_sha256']==pair.sha(OUT/'evaluation/scoring.json')
            and manifest==dict(audit.identity(),bundles=manifest['bundles'],
                               sequences=fingerprint(OUT/'sequences')), 'Changed protocol')
    records = audit.dual.inputs()
    evidence = {role:audit.records(role,records) for role in audit.agent.ROLES}
    buf = StringIO()
    writer = csv.DictWriter(buf,fieldnames=scores.FIELDS,lineterminator='\n')
    writer.writeheader()
    for key in sorted(tasks):
        for arm in scores.ARMS:
            before = scores.PARENT[arm] or arm
            current = tasks[key][arm]
            changed = current != tasks[key][before]
            verdict = grade['tasks'][key][arm]
            require((current is None)==(verdict=='no_submission'),'Missing design')
            row = dict(task=key,arm=arm,verdict=verdict,changed=int(changed),action=arm,
                       proof=0,method='',route='',typed=0)
            if arm not in ('first','vp'):
                role,stage = arm.split('_')
                _,_,decision,extra = evidence[role.upper()][key]
                r = extra['choice'] if stage=='trace' else decision['choices'][stage]
                require(r['design']==current and r['action'] in ACTIONS,'Design or action changed')
                row.update(typed=int(decision['typed']),action=r['action'],proof=int(r['status']=='proved'),
                           method=r.get('method',''),route=r.get('route',''))
            writer.writerow(row)
    raw = buf.getvalue().encode()
    totals = scores.summarize(raw)
    for arm,row in totals['arms'].items():
        require(row['outcomes']==grade['summary'][arm]['outcomes'], 'Grade tally differs')
    summary = dict(checkpoints={k:list(v) for k,v in ROLES.items()}, freeze_sha256=freeze,
                   scores_sha256=pair.sha(OUT/'evaluation/scores.json'),
                   protocol_sha256=grade['scoring_sha256'],tasks_sha256=totals['tasks_sha256'],
                   replayed_bundles=manifest['bundles'],sequence_theorems=len(manifest['sequences']),
                   simulations=grade['simulations'],waveform_compatibility=len(grade['waveform_compatibility']),
                   roles={r:describe(r,grade['tasks']) for r in audit.agent.ROLES})
    both = [k for k in tasks if all(evidence[r][k][-1]['choice']['status']=='proved'
                                     for r in evidence) and tasks[k]['i_trace']==tasks[k]['g_trace']]
    summary['same_rtl_proved_by_both'] = dict(tasks=len(both),
        passed=sum(grade['tasks'][k]['g_trace']=='pass' for k in both))
    (DEST/'tasks.csv').write_bytes(raw)
    (DEST/'evidence.json').write_text(json.dumps(summary,indent=2,sort_keys=True)+'\n')
    scores.main(['--write'])


if __name__=='__main__':
    main()
