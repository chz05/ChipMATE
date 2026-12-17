"""Rebuild the arbitration comparison offline from sanitized records only."""
from collections import Counter
import json
from math import comb
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[1]))
from arb_policy import POLICIES, ROOT, sha, require, validated
import arb_decide
from results.arbitration.scores import SIZES, controls, delta
from results.proof_priority import scores as earlier

FILES = {
    'freeze.json':'434bda8b607be3cd9901c47dd54a057eac09aaaf68e678d1c74691386e46b1f0',
    'outcomes.json':'1a006ea499f53aa7254469d0ac09f115feac291ea9891c99fcce660a89dd0997',
    'stress.json':'34fb65346997d262302a2ab18145efef733cdc7eecaf65d7871dda90e432b14a',
    'exploratory.json':'02deae6892ec76faa7c5248169e274b805654648d54b8297f5bce0023da25fd3'}
LABELS = {'baseline':'Original V+P', 'pool':'Original pool + proof priority',
          'published':'Previous combined system', 'extend':'Extend previous system',
          'extend_reachable':'Extend + first prefix search',
          'extend_plural':'Extend + one supporting program or law',
          'extend_corroborated':'Extend + two supporting programs or law',
          'uniform':'Recheck every repair', 'reachable':'Recheck + first prefix search',
          'nondecreasing':'Require Python rate to hold',
          'paired':'Require paired Python support',
          'majority':'Require two Python programs',
          'unanimous_veto':'Reject unanimous Python objections',
          'plural':'One supporting program or law',
          'corroborated':'Two supporting programs or law',
          'pool_reachable':'Original pool + first prefix search',
          'wider_search':'Allow either prefix search*',
          'reset_or_comb':'Combinational or reset trace only*',
          'guarded_step':'Require corroboration for a supplied state*'}


def exact(gains,losses):
    n = gains+losses
    return min(1.,2*sum(comb(n,j) for j in range(min(gains,losses)+1))/(2**n))


def collect():
    for f,h in FILES.items():
        require(sha(HERE/f)==h,'Changed '+f)
    tasks, choices = validated()
    report = json.loads((HERE/'outcomes.json').read_bytes())
    require(report['freeze']==FILES['freeze.json'] and report['scorer']==sha(ROOT/'arb_grade.py'))
    grades = {(r['task'],r['digest']):r['result'] for r in report['grades']}
    expected = {(k,d) for k,picks in choices.items() for d in picks.values() if d!='original'}
    require(len(grades)==len(report['grades']) and set(grades)==expected)
    post = json.loads((HERE/'exploratory.json').read_bytes())
    require(post==arb_decide.build())
    references,slots = controls()
    require(choices.keys()==references.keys() and Counter(k.split('/')[0] for k in choices)==SIZES)
    rows = []
    for k,picks in choices.items():
        original = references[k]['baseline']
        require(original==slots[k]['outcomes'].split('|')[int(slots[k]['native'])])
        results = {'task':k,'baseline':original}
        for p,d in (picks | post['selections'][k]).items():
            results[p] = original if d=='original' else grades[k,d]
        if k in tasks:
            t = tasks[k]
            for c in t['candidates']:
                d = c['digest']
                if (k,d) in grades and c['source']=='pool':
                    require(grades[k,d]==slots[k]['outcomes'].split('|')[int(c['slot'])],
                            'Pool regrade differs')
            inherited = t['inherited']!=t['baseline']
            require(inherited==(references[k]['replaced']=='1'))
            require(results['published']==(references[k]['final'] if inherited else results['pool']),
                    'Combined control changed')
        else:
            require(references[k]['replaced']=='0')
        rows.append(results)
    return tasks,choices,post['selections'],rows


def analyze():
    tasks,choices,post,rows = collect()
    prior = earlier.analyze()
    require(set(LABELS)=={'baseline',*POLICIES,*arb_decide.MODES})
    counts = {}
    for suite in [*SIZES,'all']:
        group = [r for r in rows if suite=='all' or r['task'].startswith(suite+'/')]
        counts[suite] = {p:sum(r[p]=='pass' for r in group) for p in LABELS}
        for p,old in [('baseline','baseline'),('pool','witness'),('published','new')]:
            require(counts[suite][p]==prior[suite]['passed'][old], 'Different historical result')
    changes = {}
    for p in LABELS:
        picks = {k: (r|post[k]).get(p,'original') for k,r in choices.items()}
        diff = delta(rows,'published',p)
        changes[p] = dict(swaps=sum(v!='original' for v in picks.values()),vs_previous=diff,
                          vs_original=delta(rows,'baseline',p),
                          paired_p_vs_previous=exact(len(diff['gained']),len(diff['lost'])))
    stages = {source:dict(Counter(c['status'] for t in tasks.values() for c in t['candidates']
                                 if (c['source']=='pool')==is_pool))
              for source,is_pool in [('pool',True),('repairs',False)]}
    stages.update(refuted=len(tasks),with_proof=sum(any(c['status']=='proved' for c in t['candidates'])
                                                     for t in tasks.values()))
    return dict(passed=counts,changes=changes,verification=stages)


def table(obj):
    lines = ['| Policy | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP | Overall |',
             '|---|---:|---:|---:|---:|---:|']
    for p,name in LABELS.items():
        values = [obj['passed'][k][p]/n for k,n in (SIZES|{'all':sum(SIZES.values())}).items()]
        lines.append('| '+' | '.join([name]+[f'{v:.2%}' for v in values])+' |')
    return '\n'.join(lines)


if __name__=='__main__':
    result = analyze()
    summary = HERE/'summary.json'
    if sys.argv[1:]==['--write'] and not summary.exists():
        summary.write_text(json.dumps(result,indent=2)+'\n')
    require(json.loads(summary.read_text())==result)
    doc = HERE/'README.md'
    if doc.exists():
        require(table(result) in doc.read_text(),'Changed rate table')
    print(table(result))
