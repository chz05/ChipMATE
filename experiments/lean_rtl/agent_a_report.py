"""Compare first RTL export with and without compiler feedback, offline."""
import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BASE = ROOT/'results/sparkle_tutorial_8192/goedel.csv'
REPORT = ROOT/'results/agent_a_vev2'
FIELDS = ['task', 'round', 'stage', 'tokens', 'prompt_tokens', 'verdict']
STAGES = {'rtl', 'generation_limit', 'invalid_dsl', 'lean_compile_fail', 'interface_fail', 'no_code', 'lean_timeout'}
VERDICTS = {'pass', 'mismatch', 'compile_fail', 'timeout'}
LIMIT = 5


def require(value, label):
    if not value:
        raise ValueError(label)


def control():
    groups = defaultdict(dict)
    with BASE.open() as f:
        for row in csv.DictReader(f):
            if row['suite'] != 'vev2':
                continue
            task, n = row['task'], int(row['sample']) + 1
            require(n not in groups[task], task)
            groups[task][n] = row
    require(len(groups) == 156, 'VerilogEval task count')
    traces = {}
    for task, rows in groups.items():
        require(sorted(rows) == list(range(1, LIMIT + 1)), task)
        traces[task] = []
        for n in sorted(rows):
            row = rows[n]
            emitted = row['emitted_rtl'] == '1'
            traces[task].append(dict(task=task, round=n, tokens=int(row['tokens']),
                                     stage='rtl' if emitted else row['functional'],
                                     verdict=row['functional'] if emitted else ''))
            if emitted:
                break
    return traces


def flatten(source):
    private = json.loads((source/'frozen.json').read_text())
    verdicts = json.loads((source/'verdicts.json').read_text())
    require(set(verdicts) == {k for k, v in private.items() if v[-1]['stage'] == 'rtl'}, 'Verdict coverage')
    for task, trace in sorted(private.items()):
        for row in trace:
            yield dict(task=task, round=row['round'], stage=row['stage'], tokens=row['tokens'],
                       prompt_tokens=row['input_tokens'], verdict=verdicts[task] if row['stage'] == 'rtl' else '')


def check(rows, baseline):
    paths = defaultdict(list)
    for row in rows:
        key = row['task']
        require(key in baseline and row['stage'] in STAGES, key)
        require(row['round'] == len(paths[key]) + 1 <= LIMIT, key)
        require(0 <= row['tokens'] <= 8192 and 0 < row['prompt_tokens'] <= 32768 - 8192, key)
        if row['stage'] == 'generation_limit':
            require(row['tokens'] == 8192, key)
        if row['stage'] == 'rtl':
            require(row['verdict'] in VERDICTS, key)
        else:
            require(row['verdict'] == '', key)
        if not paths[key]:
            require(all(row[f] == baseline[key][0][f] for f in baseline[key][0]), 'Round one differs at '+key)
        else:
            require(paths[key][-1]['stage'] != 'rtl', 'Attempt after first RTL at '+key)
        paths[key].append(row)
    require(paths.keys() == baseline.keys(), 'Incomplete task set')
    require(all(len(p) == LIMIT or p[-1]['stage'] == 'rtl' for p in paths.values()), 'Early stop')
    return paths


def stats(paths):
    result = []
    total = len(paths)
    for n in range(1, LIMIT + 1):
        active = [p[n-1] for p in paths.values() if len(p) >= n]
        used = [r for p in paths.values() for r in p[:n]]
        rtl = sum(r['stage'] == 'rtl' for r in used)
        passed = sum(r['verdict'] == 'pass' for r in used)
        result.append(dict(round=n, new_calls=len(active), total_calls=len(used),
                           output_tokens=sum(r['tokens'] for r in used),
                           rtl=rtl, rtl_rate=rtl/total, passed=passed, functional_rate=passed/total))
    return result


def analyze(rows):
    baseline = control()
    paths = check(rows, baseline)
    def passed(p):
        return {task for task, seq in p.items() if seq[-1]['verdict'] == 'pass'}
    a, b = passed(baseline), passed(paths)
    return dict(tasks=len(paths), no_feedback=stats(baseline), agent_a=stats(paths),
                gained=sorted(b-a), lost=sorted(a-b))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--export', type=Path, metavar='PRIVATE_RUN')
    parser.add_argument('--dir', type=Path, default=REPORT)
    args = parser.parse_args()
    samples, summary = args.dir/'attempts.csv', args.dir/'summary.json'
    if args.export:
        rows = list(flatten(args.export))
        report = analyze(rows)
        args.dir.mkdir(parents=True, exist_ok=True)
        if samples.exists() or summary.exists():
            parser.error('Choose an unused archive directory')
        with samples.open('x', newline='') as f:
            w = csv.DictWriter(f, fieldnames=FIELDS, lineterminator='\n')
            w.writeheader()
            w.writerows(rows)
        summary.write_text(json.dumps(report, indent=2)+'\n')
    with samples.open() as f:
        reader = csv.DictReader(f)
        require(reader.fieldnames == FIELDS, 'Columns')
        rows = list(reader)
    for row in rows:
        for field in ('round', 'tokens', 'prompt_tokens'):
            row[field] = int(row[field])
    report = analyze(rows)
    require(report == json.loads(summary.read_text()), 'Summary does not match records')
    print('Round   No feedback (RTL / functional)   Agent A (RTL / functional)')
    for n, (a, b) in enumerate(zip(report['no_feedback'], report['agent_a']), 1):
        print(f"{n:5}   {a['rtl_rate']:7.2%} / {a['functional_rate']:7.2%}                "
              f"{b['rtl_rate']:7.2%} / {b['functional_rate']:7.2%}")


if __name__ == '__main__':
    main()
