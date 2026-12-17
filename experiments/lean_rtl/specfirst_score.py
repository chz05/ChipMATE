"""Offline functional scoring of a replayed, immutable specification-first run."""
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
from pathlib import Path

import cegis_score as primary
from cegis_score import base, pair, require, score
from specfirst_run import OUT, validated


def frozen():
    """No cache, archived grades or evaluator inputs before this check returns."""
    snapshot = validated()
    digest, data, controls, native, selected, changes = snapshot
    record = json.loads(score.read_file(OUT/'frozen.json'), object_pairs_hook=score.ve.unique)
    audit = json.loads(score.read_file(OUT/'audited.json'), object_pairs_hook=score.ve.unique)
    require(digest == audit['frozen'] == pair.sha(OUT/'frozen.json')
            and len(data) == 297 and data.keys() == record['tasks'].keys() == selected.keys()
            and record['selected'] == selected and controls.keys() == data.keys()
            and native == {k:c['pool'][c['native']] for k,c in controls.items()},
            'Missing replay or changed frozen decisions')
    require(changes.keys() == {k for k in data if selected[k] != native[k]},
            'Every replacement must be evaluated')
    for k, code in changes.items():
        row = record['tasks'][k]
        require(row['gate'] == 'proved' and row['reason'] == 'accepted'
                and score.ve.digest(code) == selected[k], 'Invalid replacement '+k)
    return snapshot


def grade():
    with (OUT/'run.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        snapshot = frozen()
        digest, data, controls, native, selected, changes = snapshot
        # Key the historical baseline by (task, original RTL digest). Never use its
        # alternate pool grades, or the previous experiment, to grade a change.
        original, missing = primary.plan(data, controls, native, {})
        require(not missing, 'Missing original V+P verdict')
        dest = OUT/'evaluation'
        require(dest.resolve() == dest, 'Indirect scoring path')
        dest.mkdir(mode=0o700, exist_ok=True)
        dataset = Path(os.environ['VE_DATA']).resolve()

        def protocol():
            return dict(frozen=digest, audit=pair.sha(OUT/'audited.json'),
                        settings=pair.sha(OUT/'manifest.json'), control=primary.archive.OLD_CSV,
                        runner=score.protocol(digest, dataset, data) if changes else None,
                        scripts=base.versions(['specfirst_score.py', 'cegis_score.py', 'examples_export.py']))

        cfg = protocol()
        identity = score.ve.seal(dest/'scoring.json', cfg)
        other = {}
        if any(not k.startswith('vev2/') for k in changes):
            keys = {k for k in data if not k.startswith('vev2/')}
            other, _ = score.study.inputs(False, keys, None)

        def evaluate(k):
            return score.evaluate(dest, dataset, other, identity, k, selected[k], changes[k])[0]

        with ThreadPoolExecutor(6) as pool:
            results = dict(zip(changes, pool.map(evaluate, changes), strict=True))
        require(snapshot == frozen() and cfg == protocol() and pair.sha(dest/'scoring.json') == identity,
                'Scoring inputs changed')
        rows = {}
        for k in data:
            old = original[k]['baseline']
            rows[k] = dict(baseline=old, final=results.get(k, old))
        report = dict(frozen=digest, protocol=identity, tasks=rows, simulations=len(changes),
                      summary=primary.summarize(rows))
        score.ve.seal(dest/'scores.json', report)
        print(json.dumps(report['summary'], indent=2))


if __name__ == '__main__':
    os.umask(0o077)
    grade()
