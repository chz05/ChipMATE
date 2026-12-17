"""Freeze replacements without a Python veto. Does not import any score readers."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import fcntl
from hashlib import sha256
from io import StringIO
import os
from pathlib import Path
import tempfile

import arbitration_run as parent
from arbitration_run import base, pair, require, select
from specfirst_equiv import check_pair

FROZEN = '97aaa38a447bc830a7969ecc07af341f621350409a334f0f99ef2e787a5dc415'
AUDIT = 'f400602f8b89cae3ea4c99f6831cadc1edce527073b0ff1e3ac9e83ac1160219'
OUT = base.ROOT/'runs/proof_priority'
PUBLIC = base.ROOT/'results/proof_priority'
HEAD = ('task', 'native', 'original_status', 'witness', 'eligible', 'witness_pick',
        'relaxed_pick', 'first_pick')


def alternatives(row):
    """Only an original with evidence, a trusted spec pair and a full alternative."""
    if row['gate'] != 'proved' or row['law'] == 'conflict':
        return []
    history = row['history']
    original = next((h for h in history if h['digest'] == row['baseline']), None)
    if not original or original['status'] == 'proved':
        return []
    candidates = [h for h in history if h['status'] == 'proved'
                  and h['method'] in ('direct', 'induction') and h.get('replayed') is True]
    # Keep the original partner only for ranking among full proofs.
    return sorted(candidates, key=lambda h: (-(h['after'] if h['after'] is not None else -1),
                                             h['index']))


def picks(native, witness, indices):
    """The first-slot sensitivity check ignores even the Python tie-break."""
    best = indices[0] if indices else native
    witnessed = bool(indices and witness != 'none')
    return (best if witnessed else native, best, min(indices) if witnessed else native)


def witness_kind(original, item, model):
    w = original.get('witness')
    if original['status'] != 'counterexample':
        require(w is None, 'Unexpected witness')
        return 'none'
    require(w and w['rtl'] != w['spec'] and (('rows' in w) != ('inputs' in w)),
            'Missing or vacuous counterexample')
    if 'rows' in w:
        require(isinstance(model, dict) and w['rows'] and model['reset'], 'Invalid state witness')
        pin, level = model['reset']
        require(w['rows'][0][pin] == level, 'Trace does not start in reset')
        return 'trace'
    return 'step' if select.signature(item).clock else 'comb'


def recheck(k, item, row, ctrl, origin, eligible):
    """Regenerate each relevant theorem and replay the native designs in isolation."""
    specs = pair.read(parent.evidence.ROOT/'checks'/(k+'.json'))['models']
    codes = base.pool_codes(k, item, ctrl['turns'])
    require([base.digest(c) for c in codes] == ctrl['pool'], 'Changed native pool')
    evidence = parent.evidence.ROOT/'items'/k
    kind = witness_kind(origin, item, specs[0])
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        require(check_pair(path, item, specs)['status'] == 'proved' and
                pair.sha(path/'Agreement.lean') == pair.sha(evidence/'Agreement.lean'),
                'Specification agreement failed')
        properties = list(evidence.glob('*/Properties.lean'))
        require(row['law'] not in ('partial','proved') or properties, 'Property missing')
        for prop in properties:
            require(select.check.check_lean(prop.read_text())[0], 'Property proof failed')
        for entry in [origin, *eligible]:
            i = entry['index']
            result = select.verify_candidate(path/f'v{i}', k, item, codes[i], specs[0], i)
            require(all(result.get(f) == entry.get(f) for f in
                        ('index', 'digest', 'status', 'method', 'certificate', 'witness')),
                    'Changed circuit proof or refutation')
            if kind != 'none':
                w = origin['witness']
                target = w['rtl'] if entry is origin else w['spec']
                require(select.old.reproduce(item, codes[i], dict(w, spec=target), specs[0]),
                        'Native output does not reproduce the claimed witness')
    return kind


def decision(k, item, ctrl, row):
    native = ctrl['native']
    require(ctrl['pool'][native] == row['baseline'], 'Changed original')
    origin = next((h for h in row['history'] if h['digest'] == row['baseline']), None)
    eligible = alternatives(row)
    kind = recheck(k, item, row, ctrl, origin, eligible) if eligible else 'none'
    indices = [h['index'] for h in eligible]
    choices = picks(native, kind, indices)
    order = '|'.join(f"{h['index']}:{h['method']}" for h in eligible)
    return (k, native, origin['status'] if origin else 'unchecked', kind, order, *choices)


def pinned():
    require(pair.sha(parent.OUT/'frozen.json') == FROZEN and
            pair.sha(parent.OUT/'audited.json') == AUDIT, 'Wrong arbitration archive')
    return dict(parent=FROZEN, audit=AUDIT, selector=pair.sha(Path(__file__)))


def run(replay):
    cfg = pinned()
    frozen, data, controls, tasks = parent.validated()
    require(frozen == FROZEN and len(tasks) == 297, 'Wrong parent choices')
    buf = StringIO(newline='')
    writer = csv.writer(buf, lineterminator='\n')
    writer.writerow(HEAD)
    with ThreadPoolExecutor(6) as pool:
        def one(k):
            return decision(k, data[k], controls[k], tasks[k])
        rows = list(pool.map(one, sorted(tasks)))
        writer.writerows(rows)
    content = buf.getvalue().encode()
    require(pinned() == cfg, 'Source changed')
    record = dict(**cfg, choices=sha256(content).hexdigest(), tasks=len(rows))
    if replay:
        require(pair.read(OUT/'frozen.json') == record, 'Replay diverged')
        for name, raw in [('choices.csv', content), ('freeze.json', (OUT/'frozen.json').read_bytes())]:
            target = PUBLIC/name
            if target.exists():
                require(target.read_bytes() == raw, 'Published choices differ')
            else:
                with target.open('xb') as f:
                    f.write(raw)
    else:
        pair.seal(OUT/'frozen.json', record)
    print('Replayed' if replay else 'Frozen', len(rows), 'selections')
    print('Replacements by policy:', [sum(r[i] != r[1] for r in rows) for i in (5, 6, 7)])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replay', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT/'run.lock').open('a') as lock, parent.readings.locked(True):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(args.replay)
