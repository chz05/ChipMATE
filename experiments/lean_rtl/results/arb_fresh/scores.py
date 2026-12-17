"""Rebuild both interventions and the diagnostic without any private inputs."""
from collections import Counter
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0,str(ROOT))
from arb_policy import sha,require
from arb_decide import admit
from results.arb_replay import scores as old
from results.arbitration.scores import SIZES, delta

LABELS = {'baseline':'Original V+P','control':'Guarded arbitration',
          'promotion':'Promote proved alternatives without a counterexample',
          'fresh1':'New RTL, up to 1 call','fresh3':'New RTL, up to 3 calls',
          'fresh5':'New RTL, up to 5 calls','combined5':'Both changes, up to 5 calls',
          'fresh10':'New RTL with detailed feedback, up to 10 calls',
          'combined10':'Both changes with detailed feedback'}


def check_history(history,t,earlier=None):
    require(1<=len(history)<=5)
    seen = {t['baseline'],*(c['digest'] for c in t['candidates'])}
    seen.update(h['digest'] for h in earlier or [] if h['digest'])
    for i,h in enumerate(history,1):
        require(h['finish'] in ('length','stop') and 0<=h['tokens']<=8192)
        if h['status']=='repeat':
            require(h['digest'] in seen)
        elif h['digest'] and h['finish']=='stop':
            require(h['digest'] not in seen)
            seen.add(h['digest'])
        expected = False
        if h['status']=='proved':
            require(h['finish']=='stop' and h['digest'] and bool(h['replays']) and
                    h['replayed']==all(h['replays']) and
                    len(h['replays'])==1+sum(x['status']=='counterexample' for x in history[:i-1]))
            expected = admit(t,h,h.get('stress'),'guarded_step')
            if earlier is not None and expected:
                require(len(h['prior_replays'])==sum(x['status']=='counterexample' for x in earlier))
                expected = all(h['prior_replays'])
        require(h['accepted']==expected and (not expected or i==len(history)))
    require(len(history)==5 or history[-1]['accepted'] or 'prior_replays' in history[-1])


def analyze():
    evidence,_,decisions,previous = old.collect()
    record = json.loads((HERE/'choices.json').read_bytes())
    follow = json.loads((HERE/'trace.json').read_bytes())
    report = json.loads((HERE/'outcomes.json').read_bytes())
    require(report['choices']==sha(HERE/'choices.json') and report['grader']==sha(ROOT/'arb_fresh_grade.py'))
    require(report['continuation']==sha(HERE/'trace.json') and
            follow['config']['parent']==report['choices'] and
            follow['config']['script']==sha(ROOT/'arb_trace.py'))
    grades = {(g['task'],g['digest']):g['result'] for g in report['grades']}
    require(len(grades)==len(report['grades']))
    cfg = record['config']
    require(cfg['control']==old.FILES['exploratory.json'] and cfg['attempts']==5 and
            cfg['params']['max_tokens']==8192 and cfg['model'][0]=='ChipMATE-V-9B')
    for filename,h in cfg['scripts'].items():
        require(Path(filename).name==filename and sha(ROOT/filename)==h,'Changed protocol')
    tasks,extra = record['tasks'],follow['tasks']
    require(tasks.keys()==decisions.keys() and len(tasks)==297)
    require(extra.keys()=={k for k,r in tasks.items() if r['action']=='generate'
                           and not any(h['status']=='proved' for h in r['attempts'])})
    _,slots = old.controls()
    rows,used,diagnostic = [],set(),[]
    histories = {}
    for prev in previous:
        k = prev['task']
        r = tasks[k]
        require(r['control']==decisions[k]['guarded_step'])
        control = prev['guarded_step']
        new = dict.fromkeys(LABELS,control)
        new.update(task=k,baseline=prev['baseline'])
        if r['action']=='promote':
            require(r['status'] in ('unsupported','invalid','unknown','bounded','unreplayed')
                    and k not in evidence and not r['attempts'] and r['control']=='original')
            if r['promotion']:
                offer = r['promotion'][0]
                require(all(c['method'] in ('induction','direct') and c['certificate']
                            for c in r['promotion']))
                d = offer['digest']
                result = grades[k,d]
                require(result==slots[k]['outcomes'].split('|')[offer['slot']],'Regrade differs')
                new.update(promotion=result,combined5=result,combined10=result)
                used.add((k,d))
        elif r['action']=='generate':
            require(k in evidence and evidence[k]['law']!='conflict' and r['control']=='original'
                    and r['status']=='counterexample' and not r['promotion'])
            first = r['attempts']
            check_history(first,evidence[k])
            if k in extra:
                check_history(extra[k],evidence[k],first)
            history = first+extra.get(k,[])
            histories[k] = history
            for i,h in enumerate(history,1):
                if h['status']!='proved' or not h['replayed'] or not all(h.get('prior_replays',[])):
                    continue
                d = h['digest']
                used.add((k,d))
                result = grades[k,d]
                if not h['accepted']:
                    diagnostic.append(dict(task=k,round=i,control=control,alternative=result))
                    continue
                require(i==len(history))
                for budget in (1,3,5,10):
                    if i<=budget:
                        new[f'fresh{budget}'] = result
                        if budget>=5:
                            new[f'combined{budget}'] = result
        else:
            require(r['action']=='keep' and not r['attempts'] and not r['promotion'])
        rows.append(new)
    require(set(grades)==used)
    passed = {}
    for suite in [*SIZES,'all']:
        group = [r for r in rows if suite=='all' or r['task'].startswith(suite+'/')]
        passed[suite] = totals = {p:sum(r[p]=='pass' for r in group) for p in LABELS}
        for n in [5,10]:
            require(totals[f'combined{n}']==totals['promotion']+totals[f'fresh{n}']-totals['control'])
    def profile(attempts):
        return dict(calls=len(attempts),tokens=sum(h['tokens'] for h in attempts),
                    stages=dict(Counter(h['status'] for h in attempts)),
                    accepted=sum(h['accepted'] for h in attempts))
    triggers = {k:dict(control=r['control'],calls=len(histories[k]),
                       proved=sum(h['status']=='proved' for h in histories[k]))
                for r in rows if (k:=r['task']) in histories}
    return dict(passed=passed,vs_control={p:delta(rows,'control',p) for p in LABELS},
                repair_tasks=triggers, original_passes_on_repairs=sum(x['control']=='pass'
                                                                    for x in triggers.values()),
                actions=dict(Counter(r['action'] for r in tasks.values())),
                promoted=sum(bool(r['promotion']) for r in tasks.values()),
                offers=sum(len(r['promotion']) for r in tasks.values()),
                continued=len(extra),diagnostic=diagnostic,
                checkpoints={str(n):profile([h for hist in histories.values() for h in hist[:n]])
                             for n in [1,3,5,10]})


def table(s):
    lines = ['| Selection | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP | Overall |',
             '|---|---:|---:|---:|---:|---:|']
    for p,label in LABELS.items():
        rates = [s['passed'][k][p]/n for k,n in (SIZES|{'all':sum(SIZES.values())}).items()]
        lines.append('| '+' | '.join([label]+[f'{v:.2%}' for v in rates])+' |')
    return '\n'.join(lines)


if __name__=='__main__':
    s = analyze()
    summary = HERE/'summary.json'
    if sys.argv[1:]==['--write'] and not summary.exists():
        summary.write_text(json.dumps(s,indent=2)+'\n')
    require(json.loads(summary.read_text())==s)
    if (HERE/'README.md').exists():
        require(table(s) in (HERE/'README.md').read_text())
    print(table(s))
