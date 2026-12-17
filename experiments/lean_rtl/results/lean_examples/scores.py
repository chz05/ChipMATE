"""Recompute matched Lean example comparisons using only the public CSV."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parent
FIELDS = (
    'task', 'baseline', 'baseline_first', 'original', 'original_first',
    'A', 'A_first', 'B', 'B_first', 'C', 'C_first',
    'spec_A', 'spec_B', 'spec_C', 'agreement_A', 'agreement_B', 'agreement_C',
    'proof_A', 'proof_B', 'proof_C', 'bounded_C', 'clocked',
    'changed_A', 'changed_B', 'changed_C',
)
SIZES = {'vev2': 156, 'rtllm': 33, 'chipbench': 30, 'cvdp': 78}
LABELS = {'vev2': 'VerilogEval V2', 'rtllm': 'RTLLM V2', 'chipbench': 'ChipBench-SC',
          'cvdp': 'CVDP', 'combined': 'All suites', 'other141': 'Other three suites',
          'clocked109': 'Clocked in other three'}
ARMS = ('A', 'B', 'C')
POLICIES = ('baseline', 'original', *ARMS)
PAIRS = (('B', 'A'), ('C', 'B'), ('C', 'baseline'))


def validated(raw):
    if (set(raw) != set(FIELDS) or not isinstance(raw['task'], str)
            or not re.fullmatch(r'[a-z0-9]+/[A-Za-z0-9_-]+', raw['task'])
            or any(raw[k] not in ('0', '1') for k in FIELDS[1:])):
        raise ValueError('Expected one task ID and binary strings for all other fields')
    task = raw['task']
    suite = task.split('/')[0]
    if suite not in SIZES:
        raise ValueError('Unexpected suite in '+task)
    row = {k: int(raw[k]) for k in FIELDS[1:]}
    for a in ARMS:
        if max(row['agreement_'+a], row['proof_'+a]) > row['spec_'+a]:
            raise ValueError('Missing formal specification in '+task)
        if not row['changed_'+a] and row[a] != row['baseline']:
            raise ValueError('Unchanged selection changed the verdict in '+task)
    if row['bounded_C'] + row['proof_C'] > row['spec_C']:
        raise ValueError('Inconsistent bounded evidence in '+task)
    if not row['clocked'] and (row['bounded_C'] or any(row[b] != row[c] for b, c in (
            ('B', 'C'), ('B_first', 'C_first'), ('spec_B', 'spec_C'),
            ('agreement_B', 'agreement_C'), ('proof_B', 'proof_C'), ('changed_B', 'changed_C')))):
        raise ValueError('C must reuse B on unclocked tasks in '+task)
    return dict(task=task, suite=suite, **row)


def _counts(rows):
    def passes(suffix):
        return {a: sum(r[a+suffix] for r in rows) for a in POLICIES}

    def changes(suffix):
        result = {}
        for after, before in PAIRS:
            delta = Counter(r[after+suffix] - r[before+suffix] for r in rows)
            result[after+'_vs_'+before] = dict(gained=delta[1], lost=delta[-1])
        return result

    diagnostic = {}
    for a in ARMS:
        d = {k: sum(r[k+'_'+a] for r in rows) for k in ('spec', 'agreement', 'proof', 'changed')}
        d['proof_and_pass'] = sum(r['proof_'+a] * r[a] for r in rows)
        d['bounded'] = sum(r.get('bounded_'+a, 0) for r in rows)
        d['bounded_and_pass'] = sum(r.get('bounded_'+a, 0) * r[a] for r in rows)
        diagnostic[a] = d
    return dict(tasks=len(rows), clocked=sum(r['clocked'] for r in rows),
                native=passes(''), first=passes('_first'),
                pairs=changes(''), pairs_first=changes('_first'), diagnostics=diagnostic)


def summarize(rows):
    """Accept DictReader records and return task counts, with paired deltas."""
    items = [validated(r) for r in rows]
    if (Counter(r['suite'] for r in items) != SIZES
            or len({r['task'] for r in items}) != len(items)):
        raise ValueError('Expected exactly 297 distinct tasks across the four suites')
    groups = {s: [r for r in items if r['suite'] == s] for s in SIZES}
    groups['combined'] = items
    groups['other141'] = [r for r in items if r['suite'] != 'vev2']
    groups['clocked109'] = [r for r in groups['other141'] if r['clocked']]
    if len(groups['clocked109']) != 109:
        raise ValueError('Expected 109 clocked tasks outside VerilogEval')
    return {s: _counts(group) for s, group in groups.items()}


def markdown(summary):
    """Both tables use every task in the indicated group as the denominator."""
    lines = ['| Suite | V+P | Original Lean | A | B | C |',
             '|---|---:|---:|---:|---:|---:|']
    for group, label in LABELS.items():
        r = summary[group]
        rates = ' | '.join(f"{r['native'][a]/r['tasks']:.2%}" for a in POLICIES)
        lines.append(f'| {label} | {rates} |')
    lines += ['', '| Suite | Arm | Specification | Agreement | Full proof | Full proof and pass | '
              'Bounded only | Changed |', '|---|---|---:|---:|---:|---:|---:|---:|']
    for group in ('combined', 'other141', 'clocked109'):
        r = summary[group]
        for a in ARMS:
            d = r['diagnostics'][a]
            rates = ' | '.join(f"{d[k]/r['tasks']:.2%}" for k in
                               ('spec', 'agreement', 'proof', 'proof_and_pass', 'bounded', 'changed'))
            lines.append(f'| {LABELS[group]} | {a} | {rates} |')
    return '\n'.join(lines)


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__)
    opt = parser.add_mutually_exclusive_group()
    opt.add_argument('--check', action='store_true')
    opt.add_argument('--write', action='store_true')
    args = parser.parse_args(argv)
    data = (root/'tasks.csv').read_bytes()
    digest = sha256(data).hexdigest()
    if json.loads((root/'manifest.json').read_text(encoding='utf-8'))['csv_sha256'] != digest:
        raise ValueError('CSV digest differs from manifest')
    reader = csv.DictReader(StringIO(data.decode('utf-8'), newline=''), strict=True)
    if tuple(reader.fieldnames or ()) != FIELDS:
        raise ValueError('Unexpected CSV header')
    summary = summarize(reader)
    encoded = (json.dumps(dict(csv_sha256=digest, **summary), sort_keys=True, indent=2)+'\n').encode()
    path = root/'summary.json'
    if args.write:
        path.write_bytes(encoded)
    elif args.check and path.read_bytes() != encoded:
        raise ValueError('Published summary differs from recomputed counts')
    print(markdown(summary))


if __name__=='__main__':
    main()
