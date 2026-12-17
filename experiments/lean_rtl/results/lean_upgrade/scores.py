"""Recompute paired coverage and functional accuracy with public records only."""
import argparse
import csv
from collections import Counter
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parent
STAGES=('prior','long','split','import','witness')
CHOICES=('baseline',*STAGES)
FLAGS=('spec','agreement','proved','refuted','bounded')
LAYOUT=('layout_checks','layout_proved','layout_cex','layout_selected','layout_selected_cex')
SIZES={'vev2':156,'rtllm':33,'chipbench':30,'cvdp':78}
LABELS=('V+P','Previous Lean','16k retry','Split state','Extended import','Counterexamples')


def check(ok):
    if not ok:
        raise ValueError('Inconsistent input archive')


def table(data,digest):
    check(sha256(data).hexdigest()==digest)
    return list(csv.DictReader(StringIO(data.decode(),newline=''),strict=True))


def report(info,files,folder=ROOT):
    rows=table(files['tasks.csv'],info['sha256']['tasks.csv'])
    req=table(files['requests.csv'],info['sha256']['requests.csv'])
    old=table((folder.parent/'lean_select/tasks.csv').read_bytes(),info['pool'])
    prior=table((folder.parent/'lean_examples/tasks.csv').read_bytes(),info['prior'])
    ids={r['task'] for r in rows}
    for source in (rows,old,prior):
        check(len(source)==len(ids)==297 and {r['task'] for r in source}==ids)
    check(Counter(k.split('/')[0] for k in ids)==SIZES)
    ds={r['task']:r for r in old}
    history={r['task']:r for r in prior}
    for r in rows:
        k=r['task']
        last=history[k]
        grades=ds[k]['outcomes'].split('|')
        check(r['baseline']==ds[k]['native'] and r['prior_pass']==last['C'])
        for flag,key in [('spec','spec_C'),('agreement','agreement_C'),('proved','proof_C'),
                         ('bounded','bounded_C')]:
            check(r['prior_'+flag]==last[key])
        for a in CHOICES:
            idx=int(r[a])
            check(0<=idx<len(grades) and grades[idx]!='compiler_crash')
            check(r[a+'_pass']==str(int(grades[idx]=='pass')))
        for a in STAGES:
            check(all(r[a+'_'+k] in ('0','1') for k in FLAGS))
            check(int(r[a+'_spec'])>=max(int(r[a+'_agreement']),
                  int(r[a+'_proved'])+int(r[a+'_bounded']),int(r[a+'_refuted'])))
        for a,b in zip(STAGES,STAGES[1:]):
            check(r[a]==r[b] or (r[a+'_proved']=='0' and r[b+'_proved']=='1'
                  and r[b+'_refuted']=='0' and r[b+'_agreement']=='1'))
            check(r[a+'_spec']<=r[b+'_spec'] and r[a+'_proved']<=r[b+'_proved'])
        trials,proofs,cex,selected,refuted=(int(r[field]) for field in LAYOUT)
        check(selected in (0,1) and refuted in (0,1))
        check(selected<=proofs and refuted<=cex and proofs+cex<=trials)
        r['options']=int('pass' in grades)
        r['clocked']=int(last['clocked'])
    seen=set()
    for w in req:
        uid=tuple(w[c] for c in ('task','phase','channel','reading','stage'))
        check(w['task'] in ids and uid not in seen and 0<=int(w['tokens'])<=16384 and
              w['finish'] in ('length','stop') and w['reading'] in ('0','1'))
        seen.add(uid)
    def aggregate(group):
        out={'n':len(group)}
        def count(field):
            return sum(int(x[field]) for x in group)
        for i,a in enumerate(CHOICES):
            prev=CHOICES[max(i-1,0)]
            def changed(yes,no):
                return sum(x[yes+'_pass']=='1' and x[no+'_pass']=='0' for x in group)
            stats=dict(passed=count(a+'_pass'),gained=changed(a,prev),lost=changed(prev,a),
                       switches=sum(x[a]!=x[prev] for x in group))
            if a in STAGES:
                stats.update({key:count(a+'_'+key) for key in FLAGS})
                stats['proved_pass']=sum(x[a+'_proved']==x[a+'_pass']=='1' for x in group)
                stats['proved_baseline_pass']=sum(x[a+'_proved']==x['baseline_pass']=='1' for x in group)
                stats['proof_conflicts']=sum(x[a+'_proved']==x[a+'_refuted']=='1' for x in group)
            out[a]=stats
        out['attribution']=dict(Counter(r['attribution'] for r in group))
        out['repairs']=dict(Counter(r['repair'] for r in group))
        out['additional']={f:count(f) for f in ('recovered','route_attempt','route_proved','reset_proved',
                                                 'route_refuted','long_agreed','decomp_agreed')}
        out['layout']={field:count(field) for field in LAYOUT}
        combined=[r for r in group if r['layout_selected']=='1' or r['witness_proved']=='1']
        out['layout']['combined_proof']=len(combined)
        out['layout']['combined_proof_pass']=sum(r['witness_pass']=='1' for r in combined)
        out['gain_vs_baseline']=changed('witness','baseline')
        out['loss_vs_baseline']=changed('baseline','witness')
        return out
    groups={'all':rows,'other141':[x for x in rows if not x['task'].startswith('vev2/')],
            'clocked':[x for x in rows if x['clocked']]}
    for s in SIZES:
        groups[s]=[x for x in rows if x['task'].startswith(s+'/')]
    for key in ('all','other141'):
        groups[key+'_recoverable']=[x for x in groups[key] if x['baseline_pass']=='0' and x['options']]
    result={k:aggregate(v) for k,v in groups.items()}
    costs={}
    for phase in ['cap','split','repair']:
        selected=[r for r in req if r['phase']==phase]
        costs[phase]=dict(tasks=len({r['task'] for r in selected}),calls=len(selected),
             tokens=sum(int(r['tokens']) for r in selected),
             clipped=sum(r['finish']=='length' for r in selected),
             results=dict(Counter(r['result'] for r in selected)))
    result['requests']=costs
    return result


def markdown(d):
    text=['| Stage | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP | All | Full proof |',
          '|---|---:|---:|---:|---:|---:|---:|']
    for label,stage in zip(LABELS,CHOICES,strict=True):
        rates=[format(d[s][stage]['passed']/d[s]['n'],'.2%') for s in (*SIZES,'all')]
        proof='—' if stage=='baseline' else format(d['all'][stage]['proved']/297,'.2%')
        text.append('| '+' | '.join([label,*rates,proof])+' |')
    return '\n'.join(text)


def main():
    parser=argparse.ArgumentParser()
    opts=parser.add_mutually_exclusive_group()
    opts.add_argument('--write',action='store_true')
    opts.add_argument('--check',action='store_true')
    args=parser.parse_args()
    info=json.loads((ROOT/'manifest.json').read_text())
    d=report(info,{f:(ROOT/f).read_bytes() for f in ['tasks.csv','requests.csv']})
    encoded=(json.dumps(d,indent=2,sort_keys=True)+'\n').encode()
    if args.write:
        (ROOT/'summary.json').write_bytes(encoded)
    elif args.check:
        check((ROOT/'summary.json').read_bytes()==encoded)
    print(markdown(d))


if __name__=='__main__':
    main()
