"""Recompute the Sparkle public-specification review experiment without model outputs."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from results.agent_a import scores as previous

MODELS, SIZES = previous.MODELS, previous.SIZES
require = previous.require
FIELDS = 'suite task round action stage decision tokens prompt_tokens selected verdict'.split()
MARKER = '<!-- agent-review-results -->'
LIMIT = 10


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def load(key):
    with (HERE / f'{key}.csv').open(encoding='utf-8', newline='') as stream:
        reader = csv.DictReader(stream)
        require(reader.fieldnames == FIELDS, 'Unexpected columns')
        traces = {}
        for row in reader:
            require(None not in row and None not in row.values(), 'Malformed record')
            for name in ('round', 'tokens', 'prompt_tokens', 'selected'):
                row[name] = int(row[name])
            traces.setdefault((row['suite'], row['task']), []).append(row)
    return traces


def validate(rows, baseline):
    require(rows.keys() == baseline.keys(), 'Task mismatch')
    for key, path in rows.items():
        require(1 <= len(path) <= LIMIT, key)
        first = baseline[key][0]
        require(path[0]['tokens'] == first['tokens'] and path[0]['stage'] == first['stage']
                and path[0]['verdict'] == first['verdict'], f'Seed 0 mismatch at {key}')
        selected = None
        for n, row in enumerate(path, 1):
            stage, action, decision = row['stage'], row['action'], row['decision']
            require(row['round'] == n and row['selected'] in (0, 1), key)
            require(stage in previous.STAGES | {'lint_fail', 'retained'}, key)
            require(0 <= row['tokens'] <= 8192 and 0 < row['prompt_tokens'] <= 24576, key)
            require(stage != 'generation_limit' or row['tokens'] == 8192, key)
            require(row['verdict'] in previous.VERDICTS if stage == 'rtl' else not row['verdict'], key)
            if selected is not None:
                require(n == len(path) and action == 'review', f'Review order at {key}')
                require(decision in {'KEEP', 'UNKNOWN', 'FIX', 'INVALID'}, key)
                require((decision == 'FIX') == (stage != 'retained'), key)
            else:
                require(not decision and stage != 'retained', key)
                require(action == 'initial' if n == 1 else action in ('repair', 'restart'), key)
                if action == 'restart':
                    require(n > 2 and path[n-2]['action'] == 'repair', key)
            if stage == 'rtl':
                selected = n
        require(len(path) == LIMIT or path[-1]['action'] == 'review', f'Premature stop at {key}')
        chosen = [r['round'] for r in path if r['selected']]
        require(chosen == ([selected] if selected else []), f'Incorrect rollback at {key}')


def summarize(paths, baseline):
    validate(paths, baseline)
    result = {}
    for suite in (*SIZES, 'total'):
        group = {k: p for k, p in paths.items() if k[0] == suite or suite == 'total'}
        count = len(group)
        calls = [r for p in group.values() for r in p]
        reviews = [r for r in calls if r['action'] == 'review']
        passed = {k for k, p in group.items() if any(r['selected'] and r['verdict'] == 'pass' for r in p)}
        raw = {k for k, p in group.items() if
               next((r['verdict'] for r in p if r['stage'] == 'rtl'), '') == 'pass'}
        old = {k for k in group if baseline[k][-1]['verdict'] == 'pass'}
        result[suite] = dict(tasks=count, passed=len(passed), functional_rate=len(passed)/count,
            before_review=len(raw), before_rate=len(raw)/count,
            previous_passed=len(old), previous_rate=len(old)/count,
            rtl=sum(r['selected'] for r in calls), calls=len(calls), reviews=len(reviews),
            actions=dict(Counter(r['action'] for r in calls)), decisions=dict(Counter(r['decision'] for r in reviews)),
            accepted_fixes=sum(r['selected'] for r in reviews),
            failed_fixes=sum(r['decision']=='FIX' and not r['selected'] for r in reviews),
            gained_in_review=sorted('/'.join(k) for k in passed-raw),
            lost_in_review=sorted('/'.join(k) for k in raw-passed),
            gained_vs_previous=len(passed-old), lost_vs_previous=len(old-passed),
            output_tokens=sum(r['tokens'] for r in calls), input_tokens=sum(r['prompt_tokens'] for r in calls),
            final_outcomes=dict(Counter(next((r['verdict'] for r in p if r['selected']), p[-1]['stage'])
                                        for p in group.values())))
    return result


def compute():
    meta = read(HERE / 'manifest.json')
    require(meta['max_calls'] == LIMIT and meta['suites'] == SIZES, 'Protocol mismatch')
    prior = read(previous.HERE / 'manifest.json')
    for k in ('temperature', 'params', 'models', 'revision', 'chipbench_revision', 'cvdp_sha'):
        require(meta[k] == prior[k], k)
    require(meta['baseline_sha256'] == prior['csv_sha256'], 'Wrong five-call comparison')
    result = {}
    for key in MODELS:
        require(previous.digest(HERE / f'{key}.csv') == meta['csv_sha256'][key], key)
        require(previous.digest(previous.HERE / f'{key}.csv') == prior['csv_sha256'][key], key)
        baseline = previous.check(previous.read_rows(key), previous.control(key))
        result[key] = summarize(load(key), baseline)
        require(result[key]['total']['calls'] - sum(SIZES.values()) ==
                meta['validation'][key]['new_calls'], f'Service request count at {key}')
    return result


def table(data, top=False):
    lines = ['| BF16 model | Policy | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid003 | Combined |',
             '|---|---|---:|---:|---:|---:|---:|']
    policies = [('Agent A · up to 5 calls', 'previous_rate'), ('Before review', 'before_rate'),
                ('After review', 'functional_rate')]
    for key, name in MODELS.items():
        link = f'[{name}]({key}.csv)'
        for label, metric in policies:
            values = [f'{data[key][s][metric]:.2%}' for s in (*SIZES, 'total')]
            lines.append('| ' + ' | '.join([link, label, *values]) + ' |')
            link = ''
    if top:
        lines = ['| BF16 model | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid003 | Combined |',
                 '|---|---:|---:|---:|---:|---:|']
        for key, name in MODELS.items():
            values = [f"{data[key][s]['functional_rate']:.2%}" for s in (*SIZES, 'total')]
            link = f'[{name}](experiments/lean_rtl/results/agent_review/{key}.csv)'
            lines.append('| ' + ' | '.join([link, *values]) + ' |')
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    args = parser.parse_args()
    data = compute()
    summary = HERE / 'summary.json'
    for path in (HERE / 'README.md', previous.TOP):
        sections = path.read_text(encoding='utf-8').split(MARKER)
        require(len(sections) == 3, f'Missing delimiters at {path}')
        content = '\n\n' + table(data, path == previous.TOP) + '\n\n'
        if args.write:
            sections[1] = content
            path.write_text(MARKER.join(sections), encoding='utf-8')
        else:
            require(content == sections[1], f'Incorrect table in {path}')
    if args.write:
        summary.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
    else:
        require(read(summary) == data, 'Summary mismatch')
    print(table(data, True))


if __name__ == '__main__':
    main()
