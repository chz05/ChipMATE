"""Recompute the tutorial run and compare it to the original Sparkle archive offline."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
LEAN = HERE.parents[1]
REPO = LEAN.parents[1]
sys.path.insert(0, str(LEAN))
from audit_results import SEEDS, SIZES, check, index, totals
from results.sparkle import scores as baseline

FIELDS = baseline.FIELDS
MODELS = baseline.MODELS
LIMIT = 8192
MARKER = '<!-- sparkle-tutorial-results -->'


def validate_manifest(meta):
    original = baseline.load(baseline.HERE / 'manifest.json')
    baseline.validate_manifest(original)
    check(meta.get('tutorial') is True, 'Expected Sparkle tutorial prompts')
    digest = hashlib.sha256((LEAN / 'sparkle_tutorial.py').read_bytes()).hexdigest()
    check(meta.get('tutorial_sha256') == digest, 'Tutorial source hash mismatch')
    check(meta['params'] == dict(original['params'], max_tokens=LIMIT), 'Generation settings')
    for field in original.keys() - {'params', 'prompts'}:
        check(meta[field] == original[field], f'Unexpected change to {field}')
    check(set(meta['prompts']) == set(SIZES), 'Suite list')
    old_hashes = {h for tasks in original['prompts'].values() for h in tasks.values()}
    for suite, tasks in meta['prompts'].items():
        check(tasks.keys() == original['prompts'][suite].keys(), f'Task list for {suite}')
        for task, h in tasks.items():
            check(re.fullmatch('[a-f0-9]{64}', h) and h not in old_hashes,
                  f'Expected a new prompt for {suite}/{task}')


def read_samples(key):
    with (HERE / f'{key}.csv').open(encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f)
        check(reader.fieldnames == list(FIELDS), f'Columns in {key}')
        for row in reader:
            check(None not in row and None not in row.values(), f'Malformed row in {key}')
            for field in ('sample', 'tokens', 'header_removed', 'emitted_rtl'):
                row[field] = int(row[field])
            yield row


def check_inputs(meta):
    """Optional check with the four local datasets and the generation dependencies."""
    import batch
    from sparkle_tutorial import TUTORIAL

    original = baseline.load(baseline.HERE / 'manifest.json')
    groups = batch.collect()
    current = batch.manifest(groups)
    plain = batch.collect(tutorial=False)
    previous = batch.manifest(plain, tutorial=False, max_tokens=4096)
    for name, run, archive in [('Tutorial', current, meta), ('Baseline', previous, original)]:
        check(run['temperatures'] == dict.fromkeys(SIZES, archive['temperature']), f'{name} temperatures')
        for field in ('params', 'seeds', 'prompts', 'chipbench_revision', 'chipbench_subset'):
            check(run[field] == archive[field], f'{name} inputs differ at {field}')
    for suite, jobs in groups.items():
        prior = {task['id']: msg for _, task, _, msg, _ in plain[suite]}
        for _, task, _, msg, _ in jobs:
            check(msg.count(TUTORIAL) == 1 and msg.replace('\n\n' + TUTORIAL, '') == prior[task['id']],
                  f'Unexpected prompt change in {suite}/{task["id"]}')


def summarize(rows, prompts):
    expected = {(s, t, i) for s, tasks in prompts.items() for t in tasks for i in SEEDS}
    samples = index(rows, lambda r: (r['suite'], r['task'], r['sample']), expected, 'samples')
    for key, row in samples.items():
        status = row['functional']
        check(status in baseline.PRE_RTL | baseline.RTL, f'Unknown verdict at {key}')
        # Lean compilation and simulation can both time out.
        check(row['emitted_rtl'] in (0, 1) and
              (status == 'timeout' or row['emitted_rtl'] == int(status in baseline.RTL)),
              f'RTL flag disagrees at {key}')
        check(row['header_removed'] in (0, 1), f'Header flag at {key}')
        check(row['strict'] == status or (row['suite'] == 'chipbench' and status == 'pass'
                                         and row['strict'] == 'spec_violation'),
              f'Strict verdict at {key}')
        check(0 <= row['tokens'] <= LIMIT, f'Token count at {key}')
        if status == 'generation_limit':
            check(row['finish'] == 'length' and row['tokens'] == LIMIT, f'Wrong output cap at {key}')
        else:
            check(row['finish'] == 'stop', f'Finish reason at {key}')
    groups = {s: [[samples[s, t, i] for i in SEEDS] for t in prompts[s]] for s in SIZES}
    return {**{s: totals(tasks) for s, tasks in groups.items()},
            'total': totals([g for tasks in groups.values() for g in tasks])}


def suite_records(rows):
    records = {s: set() for s in SIZES}
    for row in rows:
        records[row['suite']].add(tuple(row[f] for f in FIELDS))
    return records


def compute(meta):
    validate_manifest(meta)
    old, new = {}, {}
    for model in MODELS:
        before, after = list(baseline.read_samples(model)), list(read_samples(model))
        old[model] = baseline.summarize(before, meta['prompts'])
        new[model] = summarize(after, meta['prompts'])
        # Compare all columns so two 0% scores alone do not imply copied data.
        previous, current = suite_records(before), suite_records(after)
        for suite in SIZES:
            check(previous[suite] != current[suite], f'Baseline records reused for {model}/{suite}')
    check(old == baseline.load(baseline.HERE / 'summary.json'), 'Baseline summary disagrees with samples')
    return old, new


def comparison(meta, old, new):
    lines = [
        '| Model | Baseline pass@1 | Tutorial pass@1 | Baseline pass@5 | Tutorial pass@5 |',
        '|---|---:|---:|---:|---:|',
    ]
    for key in MODELS:
        name = meta['models'][key]['repository'].split('/')[-1]
        rates = [run[key]['total']['functional'][metric]
                 for metric in ('pass_at_1', 'pass_at_5') for run in (old, new)]
        lines.append(f'| [{name} BF16]({key}.csv) | ' + ' | '.join(f'{v:.2%}' for v in rates) + ' |')
    return '\n'.join(lines)


def marked_table(path, table):
    text = path.read_text(encoding='utf-8')
    check(text.count(MARKER) == 2, f'Expected two tutorial markers in {path}')
    before, current, after = text.split(MARKER)
    check(baseline.MARKER not in current and before.count(baseline.MARKER) % 2 == 0,
          f'Overlapping results sections in {path}')
    return MARKER.join([before, f'\n\n{table}\n\n', after])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--write', action='store_true', help='Update the tutorial summary and both marked tables')
    mode.add_argument('--check', action='store_true', help='Verify the tutorial summary and both marked tables')
    parser.add_argument('--check-inputs', action='store_true',
                        help='Rebuild both prompt sets using the prepared local datasets')
    args = parser.parse_args()
    meta = baseline.load(HERE / 'manifest.json')
    old, new = compute(meta)
    if args.check_inputs:
        check_inputs(meta)
    table = baseline.table(meta, new).replace(baseline.HERE.relative_to(REPO).as_posix() + '/',
                                              HERE.relative_to(REPO).as_posix() + '/')
    if args.write or args.check:
        summary = HERE / 'summary.json'
        top, detail = REPO / 'README.md', HERE / 'README.md'
        pages = {top: marked_table(top, table), detail: marked_table(detail, comparison(meta, old, new))}
        if args.write:
            summary.write_text(json.dumps(new, indent=2) + '\n', encoding='utf-8')
            for path, text in pages.items():
                path.write_text(text, encoding='utf-8')
        else:
            check(baseline.load(summary) == new, 'Tutorial summary differs from samples')
            for path, text in pages.items():
                check(path.read_text(encoding='utf-8') == text, f'Outdated tutorial table in {path}')
    print(table)


if __name__ == '__main__':
    main()
