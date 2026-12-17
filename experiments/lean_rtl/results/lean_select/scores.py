"""Recompute the two fixed-pool selection comparisons using only tasks.csv."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
FIELDS = ('task', 'vp', 'lean', 'native', 'native_lean', 'outcomes', 'kind', 'full',
          'abi', 'reset', 'reason', 'reason_native')
SIZES = {'vev2': 156, 'rtllm': 33, 'chipbench': 30, 'cvdp': 78}
LABELS = {'vev2': 'VerilogEval V2', 'rtllm': 'RTLLM V2', 'chipbench': 'ChipBench-SC',
          'cvdp': 'CVDP', 'other141': 'Other three suites', 'combined': 'All suites'}
PICKS = {'primary': ('vp', 'lean', 'reason'), 'native': ('native', 'native_lean', 'reason_native')}
FULL = ('proved', 'counterexample', 'no_spec', 'untranslated', 'unknown', 'missing', 'unsupported')
PARTIAL = {'proved', 'refuted', 'unknown'}
SHARED = {'pass', 'mismatch', 'compile_fail', 'no_submission'}
VE = SHARED | {'compile_timeout', 'run_timeout', 'run_fail', 'bad_output'}
OTHER = SHARED | {'compiler_crash', 'timeout', 'tb_incompat', 'simulation_error', 'simulation_fail'}
REASONS = {'abi': 'refuted', 'reset': 'refuted', 'full': 'counterexample'}


def visible_reason(row, old, new):
    """Mirror the evidence gates visible in the CSV. Startup and votes stay private."""
    if (row['abi'][new] != 'proved' or row['reset'][new] == 'refuted'
            or row['full'][new] == 'counterexample' or row['full'][old] == 'proved'):
        return None
    for reason, failure in REASONS.items():
        if reason == 'full' and row['kind'] in {'single', 'unresolved', 'conflicting'}:
            continue
        if row[reason][old] == failure and row[reason][new] == 'proved':
            return reason
    return None


def validated(raw):
    if (set(raw) != set(FIELDS) or not all(isinstance(v, str) for v in raw.values())
            or not re.fullmatch(r'\w+/[\w-]+', raw['task'])
            or not re.fullmatch(r'[a-z][a-z0-9_]*', raw['kind'])):
        raise ValueError('Invalid CSV row, task ID or specification kind')
    task = raw['task']
    suite, name = task.split('/')
    if suite not in SIZES or (suite == 'vev2' and not re.fullmatch(r'Prob[0-9]{3}_\w+', name)):
        raise ValueError('Invalid suite or VerilogEval task ID at '+task)
    row = dict(raw, suite=suite)
    allowed = {'outcomes': VE if suite == 'vev2' else OTHER,
               'full': FULL, 'abi': PARTIAL, 'reset': PARTIAL}
    for k, valid in allowed.items():
        row[k] = raw[k].split('|')
        if (len(row[k]) not in (3, 6, 9) or len(row[k]) != len(row['outcomes'])
                or any(value not in valid for value in row[k])):
            raise ValueError(f'Invalid {k} evidence or length at {task}')
    for i, verdict in enumerate(row['outcomes']):
        if verdict == 'no_submission' and any(row[k][i] == 'proved' for k in REASONS):
            raise ValueError('Proof on missing submission at '+task)
    for mode, (before, after, why) in PICKS.items():
        limit = 3 if mode == 'primary' else len(row['outcomes'])
        for k in (before, after):
            if not re.fullmatch('[0-8]', raw[k]) or int(raw[k]) >= limit:
                raise ValueError(f'Invalid {k} selection at {task}')
            row[k] = int(raw[k])
        i, j, reason = row[before], row[after], row[why]
        if 'compiler_crash' in row['outcomes'] and (suite!='cvdp' or any(
                row['outcomes'][n]=='compiler_crash' for n in (i,j))):
            raise ValueError('Unresolved candidate in paired comparison')
        if i == j:
            if reason != 'unchanged':
                raise ValueError('Unexpected reason for unchanged selection at '+task)
        elif visible_reason(row, i, j) != reason:
            raise ValueError(f'Insufficient evidence for {why} at {task}')
    return row


def metrics(group, mode):
    """Selection misses are baseline failures with at least one passing candidate."""
    before, after, why = PICKS[mode]
    counts = Counter(misses_with_proved_alternative=0, misses_with_proved_passing_alternative=0)
    reasons = Counter()
    failed_status = Counter()
    coverage = {name: dict(tasks=len(group), proved=0, official_pass=0)
                for name in ('baseline', 'overlay', 'any')}
    for row in group:
        limit = 3 if mode == 'primary' else len(row['outcomes'])
        i, j = row[before], row[after]
        passed = {n for n in range(limit) if row['outcomes'][n] == 'pass'}
        proved = {n for n in range(limit) if row['full'][n] == 'proved'}
        counts['baseline'] += i in passed
        counts['overlay'] += j in passed
        counts['oracle'] += bool(passed)
        counts['oracle_ungraded'] += not passed and 'compiler_crash' in row['outcomes'][:limit]
        counts['gained'] += i not in passed and j in passed
        counts['lost'] += i in passed and j not in passed
        if i != j:
            reasons[row[why]] += 1
        if passed and i not in passed:
            failed_status[row['full'][i]] += 1
            counts['misses_with_proved_alternative'] += bool(proved - {i})
            counts['misses_with_proved_passing_alternative'] += bool(proved & passed)
        # Each denominator is tasks. For "any", the same candidate must meet
        # both criteria to count as an official pass with a certificate.
        for name, choices in [('baseline', {i}), ('overlay', {j}), ('any', proved)]:
            coverage[name]['proved'] += bool(choices & proved)
            coverage[name]['official_pass'] += bool(choices & proved & passed)
    return dict(tasks=len(group), **counts, changed=sum(reasons.values()),
                changes_by_reason={k:reasons[k] for k in REASONS},
                missing_correct=len(group)-counts['oracle']-counts['oracle_ungraded'],
                selection_misses=counts['oracle']-counts['baseline'],
                overlay_misses=counts['oracle']-counts['overlay'],
                miss_full_status={k:failed_status[k] for k in FULL}, full_coverage=coverage)


def summarize(rows):
    """Accept the unmodified list of DictReader records and return integer counts."""
    items = [validated(r) for r in rows]
    if (Counter(r['suite'] for r in items) != SIZES
            or len({r['task'] for r in items}) != len(items)
            or {int(r['task'].split('/')[1][4:7]) for r in items if r['suite']=='vev2'} != set(range(1,157))):
        raise ValueError('Expected all 297 distinct tasks in the four suites')
    groups = {s:[r for r in items if r['suite']==s] for s in SIZES}
    groups['other141'] = [r for r in items if r['suite']!='vev2']
    groups['combined'] = items
    return {mode:{s:metrics(group, mode) for s,group in groups.items()} for mode in PICKS}


def markdown(summary):
    lines = ['| Candidates | Suite | V+P | V+P with Lean | Any passing candidate | Full proof | Proof and pass |',
             '|---|---|---:|---:|---:|---:|---:|']
    for mode, name in [('primary', 'First three'), ('native', 'Native pool')]:
        for suite, label in LABELS.items():
            m = summary[mode][suite]
            overlay = m['full_coverage']['overlay']
            rates = [m['baseline'], m['overlay'], m['oracle'], overlay['proved'], overlay['official_pass']]
            cells = ' | '.join(f"{v/m['tasks']:.2%}" for v in rates)
            lines.append(f'| {name} | {label} | {cells} |')
    return '\n'.join(lines)


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    args = parser.parse_args(argv)
    data = (root/'tasks.csv').read_bytes()
    digest = sha256(data).hexdigest()
    if json.loads((root/'manifest.json').read_text())['csv_sha256'] != digest:
        raise ValueError('CSV digest differs from manifest')
    reader = csv.DictReader(StringIO(data.decode('utf-8'), newline=''), strict=True)
    if tuple(reader.fieldnames or ()) != FIELDS:
        raise ValueError('Unexpected CSV header')
    report = summarize(reader)
    encoded = (json.dumps(dict(csv_sha256=digest, **report), sort_keys=True, indent=2)+'\n').encode()
    path = root/'summary.json'
    if args.write:
        path.write_bytes(encoded)
    elif args.check and path.read_bytes() != encoded:
        raise ValueError('Archived summary differs from recomputed counts')
    print(markdown(report))


if __name__ == '__main__':
    main()
