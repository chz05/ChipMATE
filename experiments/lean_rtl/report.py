"""Read-only progress. At completion, verify full 5-sample coverage and write task-level CSV."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path

LABELS = {'vev2':'VerilogEval V2','rtllm':'RTLLM V2','chipbench':'ChipBench-SC','cvdp':'CVDP cid003'}
EXPECTED = {'vev2':156,'rtllm':33,'chipbench':30,'cvdp':78}


def load(p):
    return json.loads(p.read_text())


def check(cond, problem):
    if not cond:
        raise ValueError(problem)


def audit_metrics(label, summary, tasks):
    # Reconstruct each task's outcome independently from its seed-indexed verdicts.
    total = len(tasks)
    check(summary['total_tasks'] == total, f'{label} task count')
    check(all(set(task) == set(range(5)) for task in tasks), f'{label} seed coverage')
    for mode in ('strict', 'functional'):
        hits = [{seed for seed, row in task.items() if row.get(mode, row['status']) == 'pass'}
                for task in tasks]
        first = sum(0 in passed for passed in hits)
        solved = sum(bool(passed) for passed in hits)
        values = summary[mode]
        for key, expected in [('passed_samples', sum(map(len, hits))),
                              ('first_passed', first), ('solved', solved)]:
            check(values.get(key) == expected, f'{label} {mode} {key} expected {expected}')
        for key, expected in [('pass_at_1', first / total), ('pass_at_5', solved / total)]:
            check(math.isclose(values[key], expected, rel_tol=0, abs_tol=1e-12),
                  f'{label} {mode} {key} expected {expected}')


def audit(root, report):
    manifest = load(root/'manifest.json')
    check(manifest['seeds']==list(range(5)), 'missing seeds')
    records=[]
    all_tasks=[]
    for suite,n in EXPECTED.items():
        suite_tasks=[]
        prompts=manifest['prompts'][suite]
        check(len(prompts)==n, suite)
        for task, expected_hash in prompts.items():
            verdicts={}
            for seed in range(5):
                dest = root/suite/task/f'sample_{seed}'
                r=load(dest/'result.json')
                a=load(dest/'response.json')
                check((r['id'],r['suite'],r['sample'])==(task,suite,seed),dest)
                check(a['seed']==seed and a['model']==manifest['model'],dest)
                check(hashlib.sha256((dest/'prompt.txt').read_bytes()).hexdigest()==expected_hash,dest)
                if r['status']=='pass':
                    check(r.get('rtl') and (dest/'Design.sv').is_file(),dest)
                verdicts[r['sample']] = r
            suite_tasks.append(verdicts)
            strict={i:r.get('strict',r['status']) for i,r in verdicts.items()}
            records.append(dict(suite=suite, task=task,
                                samples_passed=list(strict.values()).count('pass'),
                                functional_passed=sum(r.get('functional',r['status'])=='pass' for r in verdicts.values()),
                                emitted=sum(bool(r.get('rtl')) for r in verdicts.values()),
                                tokens=sum(r['tokens'] for r in verdicts.values()),
                                **{f'sample_{i}':s for i,s in strict.items()}))
        audit_metrics(suite, report['suites'][suite], suite_tasks)
        all_tasks.extend(suite_tasks)
    check(len(records)==sum(EXPECTED.values()), 'unexpected total')
    audit_metrics('combined', report['chipmate_combined'], all_tasks)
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
    print('Suite               Mode          pass@1    pass@5')
    for key,row in [*report['suites'].items(),('all',report['chipmate_combined'])]:
        modes = ('functional','strict') if key in ('chipbench','all') else ('functional',)
        for mode in modes:
            stats = row[mode]
            rates = '   pending' if row['pending'] else f"{stats['pass_at_1']:9.2%} {stats['pass_at_5']:9.2%}"
            print(f"{LABELS.get(key,'Total'):19s} {mode:10s} {rates}")
    if args.audit:
        audit(args.root,report)


if __name__=='__main__':
    main()
