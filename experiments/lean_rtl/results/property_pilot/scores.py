"""Summarize a frozen pilot without publishing prompts, responses or test data."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
MARKER = '<!-- bounded-checks -->'
ARMS = ('original', 'clean', 'structured')
LABELS = {
    'original': 'Original',
    'original_gate': 'Original + Lean checks',
    'clean': 'Language instructions removed',
    'structured': 'Mathematical rewrite',
    'structured_gate': 'Mathematical rewrite + Lean checks',
    'original_fallback': 'Original + checks with fallback',
    'structured_fallback': 'Rewrite + checks with fallback',
}


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')


def export(root):
    meta = read(root/'manifest.json')
    props, specs = read(root/'properties.json'), read(root/'contracts.json')
    tests, quality = read(root/'scores.json'), read(root/'reference_check.json')
    feedback = read(root/'feedback.json')
    initial = read(root/'initial_outputs.json')
    meta['offline_code_sha256'] = {f:sha256((HERE.parents[1]/f).read_bytes()).hexdigest()
                                  for f in ('property_score.py', 'property_audit.py',
                                            'property_feedback_audit.py', 'results/property_pilot/scores.py')}
    arms = {**read(root/'pilot.json')['arms'], **read(root/'variants.json')['arms']}
    meta['hashes'] = {name: sha256((root/name).read_bytes()).hexdigest() for name in
                      ('pilot.json', 'variants.json', 'properties.json', 'contracts.json',
                       'scores.json', 'reference_check.json', 'feedback.json', 'initial_outputs.json')}
    records = {}
    for k, results in tests.items():
        checks = props[k]['cases']
        row = records[k] = dict(
            clocked='Implicit clock: none.' not in (root/k/'original/0/prompt.txt').read_text(),
            expected=sum(y is not None for c in checks for y in c['expected']),
            audit={n: quality[k][n] for n in ('matched', 'mismatched', 'unknown')},
            initial_audit={arm: initial[arm].get(k) for arm in ('original', 'structured')},
            feedback={arm: feedback[arm][k] for arm in ('original', 'structured')},
            rewritten=bool(specs[k]['text']))
        for name, calls in [('claims', props[k]['calls']), ('rewrite', specs[k]['calls'])] + [
                (a, arms[a][k]['calls']) for a in ARMS]:
            row[name] = [{f: c[f] for f in ('seed', 'tokens', 'prompt_tokens', 'finish', 'stage',
                                              'check', 'mismatches') if f in c} for c in calls]
        row['verdicts'] = {n:v for n,v in results.items() if n != 'clean_verified'}
    return dict(manifest=meta, tasks=records)


def policies(row):
    results = {}
    for arm in ARMS:
        calls = row[arm]
        initial = [c for c in calls if c['seed'] < 3]
        first = row['verdicts'][arm+'_first']
        if [c['seed'] for c in initial] != list(range(len(initial))) or not initial:
            raise ValueError('Missing or repeated initial attempts')
        if (first == 'no_submission') != (initial[-1]['stage'] != 'rtl'):
            raise ValueError('Initial choice mismatch')
        extra = row['rewrite'] if arm == 'structured' else []
        results[arm] = (first, initial + extra)
        if arm == 'clean':
            continue
        chosen = row['verdicts'][arm+'_verified']
        passed = [c for c in calls if c.get('check') == 'pass']
        if ((chosen == 'no_submission') != (not passed) or
                (passed and passed != [calls[-1]]) or
                (initial[-1].get('check') == 'pass' and first != chosen)):
            raise ValueError('Verified choice mismatch')
        cost = calls + extra + row['claims']
        if len(cost) > 10:
            raise ValueError('Shared budget exceeded')
        results[arm+'_gate'] = (chosen, cost)
        results[arm+'_fallback'] = (chosen if passed else first, cost)
    return results


def summarize(data):
    rows = data['tasks']
    if (len(rows) != 24 or sum(r['clocked'] for r in rows.values()) != 12
            or set(rows) != set(data['manifest']['questions'])):
        raise ValueError('Incomplete paired comparison')
    totals = Counter()
    for row in rows.values():
        if sum(row['audit'].values()) != row['expected']:
            raise ValueError('Incomplete reference audit')
        totals.update(row['audit'])
        totals['usable_tasks'] += row['expected'] > 0
        totals['mistaken_tasks'] += row['audit']['mismatched'] > 0
        totals['rewritten_tasks'] += row['rewritten']
        for part in ('claims', 'rewrite', *ARMS):
            totals['actual_calls'] += len(row[part])
            totals['actual_output_tokens'] += sum(c['tokens'] for c in row[part])
    plans = {k: policies(r) for k, r in rows.items()}
    metrics = {}
    for name in LABELS:
        verdicts = {k:p[name][0] for k,p in plans.items()}
        good = {k for k,v in verdicts.items() if v == 'pass'}
        calls = [c for p in plans.values() for c in p[name][1]]
        base = name.split('_')[0] if '_' in name else 'original'
        previous = {k for k,p in plans.items() if p[base][0] == 'pass'}
        metrics[name] = dict(
            rate=len(good)/len(rows),
            comb=sum(not rows[k]['clocked'] for k in good)/12,
            seq=sum(rows[k]['clocked'] for k in good)/12,
            submitted=sum(v != 'no_submission' for v in verdicts.values()),
            calls=len(calls), output_tokens=sum(c['tokens'] for c in calls),
            gained=sorted(good-previous), lost=sorted(previous-good))
    feedback = {}
    for arm in ('original', 'structured'):
        counts = sum((Counter(r['feedback'][arm]) for r in rows.values()), Counter())
        if (counts['matched'] + counts['mismatched'] + counts['unknown'] !=
                counts['rtl_matched'] + counts['rtl_mismatched'] + counts['rtl_unknown']):
            raise ValueError('Different numbers of observed and predicted values')
        feedback[arm] = dict(counts)
    return dict(totals=dict(totals), metrics=metrics, feedback=feedback)


def table(data):
    lines = ['| Policy | Combinational | Clocked | Overall |', '|---|---:|---:|---:|']
    for name, row in data['metrics'].items():
        lines.append(f"| {LABELS[name]} | {row['comb']:.2%} | {row['seq']:.2%} | {row['rate']:.2%} |")
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    flags = parser.add_mutually_exclusive_group(required=True)
    flags.add_argument('--export', type=Path)
    flags.add_argument('--check', action='store_true')
    args = parser.parse_args()
    data = export(args.export) if args.export else read(HERE/'tasks.json')
    summary = summarize(data)
    result = table(summary)
    if args.export:
        write(HERE/'tasks.json', data)
        write(HERE/'summary.json', summary)
    elif (summary != read(HERE/'summary.json') or
          (HERE/'README.md').read_text().split(MARKER)[1].strip() != result):
        raise ValueError('Results changed')
    print(result)
    print(summary['totals'])


if __name__ == '__main__':
    main()
