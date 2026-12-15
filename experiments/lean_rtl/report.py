"""Read-only progress. At completion, verify full 5-sample coverage and write task-level CSV."""
import argparse
import csv
import hashlib
import json
import math
from collections import Counter
from pathlib import Path

LABELS = {'vev2':'VerilogEval V2','rtllm':'RTLLM V2','chipbench':'ChipBench-SC','cvdp':'CVDP cid003'}
EXPECTED = {'vev2':156,'rtllm':33,'chipbench':30,'cvdp':78}


def load(p):
    return json.loads(p.read_text())


def check(cond, problem):
    if not cond:
        raise ValueError(problem)


def audit(root, report):
    manifest = load(root/'manifest.json')
    check(manifest['seeds']==list(range(5)), 'missing seeds')
    records=[]
    for suite,n in EXPECTED.items():
        prompts=manifest['prompts'][suite]
        check(len(prompts)==n, suite)
        for task, expected_hash in prompts.items():
            verdicts=[]
            for seed in range(5):
                dest = root/suite/task/f'sample_{seed}'
                r=load(dest/'result.json')
                a=load(dest/'response.json')
                check((r['id'],r['suite'],r['sample'])==(task,suite,seed),dest)
                check(a['seed']==seed and a['model']==manifest['model'],dest)
                check(hashlib.sha256((dest/'prompt.txt').read_bytes()).hexdigest()==expected_hash,dest)
                if r['status']=='pass':
                    check(r.get('rtl') and (dest/'Design.sv').is_file(),dest)
                verdicts.append(r)
            strict=[r.get('strict',r['status']) for r in verdicts]
            records.append(dict(suite=suite, task=task,
                                samples_passed=strict.count('pass'),
                                functional_passed=sum(r['status']=='pass' for r in verdicts),
                                emitted=sum(bool(r.get('rtl')) for r in verdicts),
                                tokens=sum(r['tokens'] for r in verdicts),
                                **{f'sample_{i}':s for i,s in enumerate(strict)}))
        # Independently evaluate the combinatorial pass@k estimator on each task.
        rows=[r for r in records if r['suite']==suite]
        for mode,col in [('strict','samples_passed'),('functional','functional_passed')]:
            for k in (1,5):
                value=sum(1-math.comb(5-r[col],k)/math.comb(5,k) for r in rows)/n
                check(math.isclose(report['suites'][suite][mode]['pass_at_'+str(k)],value),suite)
    check(len(records)==sum(EXPECTED.values()), 'unexpected total')
    for mode,col in [('strict','samples_passed'),('functional','functional_passed')]:
        check(sum(r[col] for r in records)==report['chipmate_combined'][mode]['passed_samples'],mode)
        check(sum(r[col]>0 for r in records)==report['chipmate_combined'][mode]['solved'],mode)
    with (root/'tasks.csv').open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=records[0].keys())
        writer.writeheader()
        writer.writerows(records)
    chip = [r for r in records if r['suite']=='chipbench']
    check(len(chip)==30 and all(r['task'].startswith('self_contain_') for r in chip),'Expected SC only')
    with (root/'chipbench_sc.csv').open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=chip[0].keys())
        writer.writeheader()
        writer.writerows(chip)
    print('Verified 297 tasks × 5 seeds, SC-only membership, prompt hashes and pass@k. Wrote tasks.csv.')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',nargs='?',type=Path,default=Path(__file__).resolve().parent/'runs/bf16_all')
    parser.add_argument('--audit',action='store_true',help='verify finished run and export tasks.csv')
    args=parser.parse_args()
    report=load(args.root/'summary.json')
    print('Suite              Completed   RTL   Passed   Solved    pass@1     pass@5')
    for key,row in [*report['suites'].items(),('all',report['chipmate_combined'])]:
        count=f"{row['completed']}/{row['samples']}"
        stats=row['strict']
        rates='   pending' if row['pending'] else f"{stats['pass_at_1']:9.2%} {stats['pass_at_5']:9.2%}"
        print(f"{LABELS.get(key,'Total'):17s} {count:>9s} {row['rtl']:5d} {stats['passed_samples']:8d} {stats['solved']:8d} {rates}")
        if key in ('chipbench','all'):
            fun=row['functional']
            rates='   pending' if row['pending'] else f"{fun['pass_at_1']:9.2%} {fun['pass_at_5']:9.2%}"
            print(f"  functional only {count:>9s} {row['rtl']:5d} {fun['passed_samples']:8d} {fun['solved']:8d} {rates}")
    if args.audit:
        audit(args.root,report)


if __name__=='__main__':
    main()
