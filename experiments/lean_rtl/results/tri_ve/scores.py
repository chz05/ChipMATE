"""Recompute the ten VerilogEval V2 arms from tasks.csv without model or simulator access."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
FIELDS = ('task', 'arm', 'verdict', 'proof', 'method', 'changed', 'route', 'typed', 'action')
ARMS = ('first', 'vp', 'g_select', 'g_repair', 'g_import', 'g_trace', 'i_select', 'i_repair', 'i_import', 'i_trace')
PARENT = dict(zip(ARMS, (None, 'first', 'vp', 'g_select', 'g_repair', 'g_import',
                        'vp', 'i_select', 'i_repair', 'i_import'), strict=True))
VERDICTS = {'pass', 'mismatch', 'compile_fail', 'run_fail', 'compile_timeout',
            'run_timeout', 'bad_output', 'no_submission'}
METHODS = ('agent', 'solver', 'kernel')
ROUTES = ('livehd', 'livehd_step', 'sparkle', 'sparkle_step')


def read_rows(raw):
    reader = csv.DictReader(StringIO(raw.decode('utf-8'), newline=''), strict=True)
    if reader.fieldnames != list(FIELDS):
        raise ValueError('Unexpected tasks.csv columns')
    rows = {arm: {} for arm in ARMS}
    for row in reader:
        task, arm = row['task'], row['arm']
        if (None in row or None in row.values() or arm not in rows
                or not re.fullmatch(r'Prob[0-9]{3}_[a-zA-Z0-9_]+', task)
                or task in rows[arm] or row['verdict'] not in VERDICTS
                or any(row[k] not in ('0', '1') for k in ('proof', 'changed', 'typed'))):
            raise ValueError(f'Invalid or duplicate record at CSV line {reader.line_num}')
        if row['proof'] == '1':
            if (row['method'] not in METHODS or row['route'] not in ROUTES
                    or row['typed'] != '1' or row['verdict'] == 'no_submission'):
                raise ValueError(f'Invalid proof evidence for {task}/{arm}')
        elif row['method'] or row['route']:
            raise ValueError(f'Proof metadata without a proof for {task}/{arm}')
        if arm in ('first', 'vp') and row['typed'] != '0':
            raise ValueError(f'Unexpected Lean result for {task}/{arm}')
        rows[arm][task] = row
    tasks = rows['first'].keys()
    if (len(tasks) != 156 or {int(t[4:7]) for t in tasks} != set(range(1, 157))
            or any(group.keys() != tasks for group in rows.values())):
        raise ValueError('All ten arms must cover the same 156 distinct task numbers')
    return rows


def summarize(raw):
    rows = read_rows(raw)
    summary = {}
    for arm, group in rows.items():
        parent = PARENT[arm]
        before = rows[parent] if parent else group
        passed = {t for t, r in group.items() if r['verdict'] == 'pass'}
        proved = {t for t, r in group.items() if r['proof'] == '1'}
        previous = {t for t, r in before.items() if r['verdict'] == 'pass'}
        changed = {t for t, r in group.items() if r['changed'] == '1'}
        for t, row in group.items():
            old, current = before[t]['verdict'], row['verdict']
            if ((t not in changed and old != current)
                    or (t in changed and (parent is None or old == current == 'no_submission'))):
                raise ValueError(f'Inconsistent submission change for {t}/{arm}')
        summary[arm] = dict(
            parent=parent, tasks=len(group), passed=len(passed), proved=len(proved),
            both=len(passed & proved), proved_unpassed=len(proved - passed),
            typed=sum(r['typed'] == '1' for r in group.values()),
            changed=len(changed), gained=len(passed - previous), lost=len(previous - passed),
            by_method=dict(Counter(group[t]['method'] for t in proved)),
            by_route=dict(Counter(group[t]['route'] for t in proved)),
            outcomes=dict(Counter(r['verdict'] for r in group.values())))
    return dict(tasks_sha256=sha256(raw).hexdigest(), arms=summary)


def markdown(summary):
    lines = ['| Arm | Functional pass | Proved | Both |', '|---|---:|---:|---:|']
    for arm in ARMS:
        r = summary['arms'][arm]
        rates = [f"{r[k]/r['tasks']:.2%}" for k in ('passed', 'proved', 'both')]
        if arm in ('first', 'vp'):
            rates[1:] = ['n/a', 'n/a']
        lines.append('| ' + ' | '.join([arm, *rates]) + ' |')
    return '\n'.join(lines)


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--write', action='store_true', help='Write summary.json')
    mode.add_argument('--check', action='store_true', help='Verify summary.json and CSV digest')
    args = parser.parse_args(argv)
    summary = summarize((root / 'tasks.csv').read_bytes())
    path = root / 'summary.json'
    encoded = (json.dumps(summary, sort_keys=True, indent=2) + '\n').encode()
    if args.write:
        path.write_bytes(encoded)
    elif args.check and path.read_bytes() != encoded:
        raise ValueError('summary.json differs from the recomputed results')
    print(markdown(summary))


if __name__ == '__main__':
    main()
