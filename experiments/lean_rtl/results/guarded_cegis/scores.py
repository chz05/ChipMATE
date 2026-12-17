"""Recompute both locked policies without private model outputs or benchmark inputs."""
from collections import Counter
from pathlib import Path
import csv
import hashlib
import json


ROOT = Path(__file__).resolve().parent
PREVIOUS = ROOT.parent/'cegis'/'full.csv'
SIZES = {'vev2':156, 'rtllm':33, 'chipbench':30, 'cvdp':78}
METHODS = ('baseline','previous','strict','witness')
HEAD = ('task',*METHODS,'strict_replaced','witness_replaced','checked','source',
        'proofs','attempts','spec_count','directed_rows','directed_regressions','reason')


def require(ok):
    if not ok:
        raise ValueError('Inconsistent frozen results')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def analyze(rows):
    with PREVIOUS.open() as f:
        control = {r['task']:r for r in csv.DictReader(f)}
    require(len(rows)==len(control)==297 and {r['task'] for r in rows}==control.keys())
    require(Counter(r['task'].partition('/')[0] for r in rows)==SIZES)
    for r in rows:
        old=control[r['task']]
        require(tuple(r)==HEAD and old['baseline']==r['baseline'] and old['final']==r['previous'])
        require(all(r[m] in ('pass','mismatch','timeout','compile_fail','tb_incompat',
                             'simulation_fail','simulation_error','run_fail','bad_output',
                             'no_submission','compile_timeout','run_timeout') for m in METHODS))
        require(r['source'] in ('','prior','pool','new') and int(r['attempts']) in range(4))
        require(r['reason'] in ('inactive','missing_pair','no_native','no_partner','reset_conflict',
                'no_witness','conflicting_specs','exhausted','context','veto','accepted'))
        require(r['checked'] in ('0','1') and (r['checked']=='1')==(r['reason']!='inactive'))
        require(r['spec_count'] in ('','0','1','2') and (r['spec_count']=='')==(r['checked']=='0'))
        require(0<=int(r['directed_regressions'])<=int(r['directed_rows']))
        require(r['proofs'] in ('','direct+direct','direct+induction','induction+direct',
                                 'induction+induction') and bool(r['source'])==bool(r['proofs']))
        require(r['strict_replaced'] in ('0','1') and r['witness_replaced'] in ('0','1'))
        require((r['strict_replaced']=='1')==(r['reason']=='accepted'))
        if r['witness_replaced']=='1':
            require(r['proofs'] and r['spec_count']=='2' and int(r['directed_regressions'])==0)
        else:
            require(r['witness']==r['baseline'])
        if r['strict_replaced']=='1':
            require(r['witness_replaced']=='1' and r['witness']==r['strict'])
        else:
            require(r['strict']==r['baseline'])
    result={}
    for name in [*SIZES,'all']:
        group=[r for r in rows if name=='all' or r['task'].startswith(name+'/')]
        result[name]={}
        for m in METHODS:
            gains=[r['task'] for r in group if r[m]=='pass' and r['baseline']!='pass']
            losses=[r['task'] for r in group if r[m]!='pass' and r['baseline']=='pass']
            count=sum(r[m]=='pass' for r in group)
            result[name][m]=dict(n=len(group),passed=count,rate=count/len(group),
                                 gained=gains,lost=losses)
    return result


def table(stats):
    header='| Method | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP | Overall |'
    lines=[header,'|---|---:|---:|---:|---:|---:|']
    labels=['Original V+P','Previous Lean repair','Guarded repair','Guarded repair with witness exception']
    for m,label in zip(METHODS,labels):
        rates=[f"{stats[s][m]['rate']:.2%}" for s in [*SIZES,'all']]
        lines.append('| '+' | '.join([label,*rates])+' |')
    return '\n'.join(lines)


if __name__=='__main__':
    manifest=json.loads((ROOT/'manifest.json').read_text())
    require(sha(PREVIOUS)==manifest['previous'] and sha(ROOT/'tasks.csv')==manifest['csv'])
    with (ROOT/'tasks.csv').open() as f:
        stats=analyze(list(csv.DictReader(f)))
    require(json.loads((ROOT/'summary.json').read_text())==stats)
    require(table(stats) in (ROOT/'README.md').read_text())
    print(table(stats))
