"""Verify all rates offline using only three sanitized, task-indexed CSV files."""
from collections import Counter
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
POOL_SHA = 'f4d905c2651af4e69f0f3a4582875820acd29c05ee30976c60914c8ae91f5ba5'
PREVIOUS_SHA = '6293ed76a5ced65c5295ee4663a2c2a4d44496c3568352fff3ec4c13f0e89a0f'
PRIOR_MANIFEST = 'f264413f695b77dcf50e16fd1fe8a10c5ecdf1663c1a32c8ae6ac3f3a3eaa332'
SIZES = {'vev2': 156, 'rtllm': 33, 'chipbench': 30, 'cvdp': 78}
ARMS = {'baseline': 'Original V+P', 'previous': 'Previous specification-first repair',
        'strict': 'Pool without overrides', 'pool': 'Pool with arbitration',
        'combined': 'Previous repairs plus pool arbitration'}
COUNTS = ('slots', 'unique', 'checked', 'proved', 'spec_calls', 'property_calls')
LABELS = ('initial', 'gate', 'law', 'law_kind', 'reason')
HEAD = ('task', *ARMS, 'native', 'strict_index', 'pool_index', 'override', *COUNTS, *LABELS)
GATES = {'proved', 'unknown', 'missing', 'conflict', 'reset_conflict'}
LAWS = {'proved', 'partial', 'unknown', 'conflict', 'absent'}


def require(ok, message='Invalid arbitration archive'):
    if not ok:
        raise ValueError(message)


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def load_csv(path, digest):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == digest, 'Changed CSV')
    return list(csv.DictReader(StringIO(raw.decode())))


def controls():
    previous = load_csv(ROOT.parent/'specfirst/tasks.csv', PREVIOUS_SHA)
    pool = load_csv(ROOT.parent/'lean_select/tasks.csv', POOL_SHA)
    old = {r['task']: r for r in previous}
    slots = {r['task']: r for r in pool}
    require(len(previous) == len(pool) == len(old) == len(slots) == sum(SIZES.values())
            and old.keys() == slots.keys())
    return old, slots


def validate(row, old, slots):
    require(tuple(row) == HEAD and all(isinstance(v, str) for v in row.values()))
    outcomes = slots['outcomes'].split('|')
    require(all(re.fullmatch(r'(?:0|[1-9][0-9]{0,8})', row[n])
                for n in (*COUNTS, 'native', 'strict_index', 'pool_index')))
    require(row['slots'] == str(len(outcomes)) and len(outcomes) in (3, 6, 9)
            and row['native'] == slots['native'])
    require(row['previous'] == old['final'] and row['baseline'] == old['baseline'])
    for arm, index in [('baseline', 'native'), ('strict', 'strict_index'), ('pool', 'pool_index')]:
        i = int(row[index])
        require(i < len(outcomes) and row[arm] == outcomes[i])
    require(row['override'] == str(int(row['strict_index'] != row['pool_index'])))
    require(row['combined'] == (row['previous'] if old['replaced'] == '1' else row['pool']))
    require(row['initial'] == old['gate'] and row['initial'] in GATES
            and row['gate'] in GATES and row['law'] in LAWS)
    for n in ('reason', 'law_kind'):
        require(re.fullmatch('[a-z][a-z0-9_]{0,63}', row[n]))
    require(int(row['proved']) <= int(row['checked']) <= int(row['unique'])
            <= len(outcomes) - outcomes.count('no_submission'))
    require(int(row['checked']) == (int(row['unique']) if row['gate'] == 'proved' else 0))
    if row['pool_index'] != row['native'] or row['strict_index'] != row['native']:
        require(int(row['proved']) > 0)


def delta(group, control, arm):
    return dict(gained=[r['task'] for r in group if r[control] != 'pass' and r[arm] == 'pass'],
                lost=[r['task'] for r in group if r[control] == 'pass' and r[arm] != 'pass'])


def analyze(rows):
    history, slots = controls()
    require(len(rows) == len(history) == sum(SIZES.values()) and
            {r['task'] for r in rows} == history.keys() == slots.keys() and
            Counter(r['task'].partition('/')[0] for r in rows) == SIZES)
    available = {k for k, r in slots.items() if 'pass' in r['outcomes'].split('|')}
    for r in rows:
        validate(r, history[r['task']], slots[r['task']])
    result = {}
    for suite in [*SIZES, 'all']:
        group = [r for r in rows if suite == 'all' or r['task'].startswith(suite+'/')]
        n = len(group)
        result[suite] = summary = dict(n=n, any_pool=sum(r['task'] in available for r in group))
        for arm in ARMS:
            count = sum(r[arm] == 'pass' for r in group)
            summary[arm] = dict(passed=count, rate=count/n, **delta(group, 'baseline', arm),
                                vs_previous=delta(group, 'previous', arm),
                                missed_pool=[r['task'] for r in group
                                             if r[arm] != 'pass' and r['task'] in available])
        summary['vs_strict'] = delta(group, 'strict', 'pool')
        summary['recovered_pairs'] = sum(r['initial'] != 'proved' and r['gate'] == 'proved'
                                         for r in group)
        for label in LABELS:
            summary[label] = dict(Counter(r[label] for r in group))
        for field in (*COUNTS, 'override'):
            summary[field] = sum(int(r[field]) for r in group)
        summary['combined']['replaced'] = sum(history[r['task']]['replaced'] == '1' or
                                              r['pool_index'] != r['native'] for r in group)
        for arm in ('strict', 'pool'):
            summary[arm]['replaced'] = sum(r[arm+'_index'] != r['native'] for r in group)
    return result


def table(stats):
    lines = ['| Method | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP | Overall |',
             '|---|---:|---:|---:|---:|---:|']
    for arm, label in ARMS.items():
        rates = [f"{stats[s][arm]['rate']:.2%}" for s in [*SIZES, 'all']]
        lines.append('| '+' | '.join([label, *rates])+' |')
    return '\n'.join(lines)


if __name__ == '__main__':
    manifest = json.loads((ROOT/'manifest.json').read_text())
    require(manifest['pool_csv'] == POOL_SHA and manifest['previous_csv'] == PREVIOUS_SHA
            and manifest['previous_manifest'] == PRIOR_MANIFEST
            and sha(ROOT.parent/'specfirst/manifest.json') == PRIOR_MANIFEST)
    stats = analyze(load_csv(ROOT/'tasks.csv', manifest['csv']))
    require(stats == json.loads((ROOT/'summary.json').read_text()))
    if (ROOT/'README.md').exists():
        require(table(stats) in (ROOT/'README.md').read_text())
    print(table(stats))
