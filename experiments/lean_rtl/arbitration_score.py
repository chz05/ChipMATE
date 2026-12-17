"""After full replay, join decisions to archived functional grades by task and RTL digest."""
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path

from results.arbitration import scores as public
from results.arbitration.scores import require, sha

ROOT = Path(__file__).resolve().parent


def pinned(path, digest):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == digest, 'Changed previous artifact')
    return json.loads(raw)


def previous(root):
    manifest = pinned(ROOT/'results/specfirst/manifest.json', public.PRIOR_MANIFEST)
    require(manifest['csv'] == public.PREVIOUS_SHA)
    snapshot = pinned(root/'frozen.json', manifest['frozen'])
    scores = pinned(root/'evaluation/scores.json', manifest['scores'])
    require(scores['frozen'] == manifest['frozen'] and scores['protocol'] == manifest['protocol']
            and snapshot['selected'].keys() == scores['tasks'].keys())
    for k, digest in snapshot['selected'].items():
        row = snapshot['tasks'][k]
        require(row['selected'] == digest)
        if row['original'] != digest:
            receipt = json.loads((root/'evaluation'/k/(digest+'.json')).read_bytes())
            require(receipt['task'] == k and receipt['design_sha256'] == digest and
                    receipt['scoring_sha256'] == manifest['protocol'] and
                    receipt['outcome'] == scores['tasks'][k]['final'], 'Stale previous verdict')
    return snapshot['tasks'], scores['tasks']


def project(k, decision, ctrl, prior, prior_grade, cache):
    """Only emit numeric evidence, verdicts, bounded labels and a public task key."""
    pool = ctrl['pool']
    native = ctrl['native']
    require(decision['baseline'] == prior['original'] == pool[native] and
            decision['previous'] == prior['selected'], 'Control mismatch')
    retained = prior['selected'] != prior['original']
    require(decision['combined'] == decision['previous' if retained else 'pool'],
            'Unexpected combination')
    require(decision['slots'] == len(pool) and decision['unique'] == len(set(pool) - {None}),
            'Different candidate pool')
    require(type(decision['override']) is bool and
            decision['override'] == (decision['pool'] != decision['strict']))
    result = dict(task=k, baseline=cache[k, pool[native]], previous=prior_grade['final'],
                  native=native, override=int(decision['override']))
    require(prior_grade['baseline'] == result['baseline'])
    if prior['selected'] in pool:
        require(cache[k, prior['selected']] == result['previous'], 'Disagreeing cache entries')
    for arm in ('strict', 'pool'):
        candidate = decision[arm]
        require(candidate in pool and (candidate or candidate == pool[native]),
                'Unseen or empty replacement')
        result[arm] = cache[k, candidate]
        # Identical bytes share a grade. Preserve the native index on ties.
        result[arm+'_index'] = native if candidate == pool[native] else pool.index(candidate)
    result['combined'] = result['previous' if retained else 'pool']
    for key in public.COUNTS:
        require(type(decision[key]) is int and decision[key] >= 0)
    result.update({key: decision[key] for key in (*public.COUNTS, *public.LABELS)})
    return {key: str(result[key]) for key in public.HEAD}


def compute(out, validate):
    # No access to any grades until all submissions and their replay have been checked.
    frozen, data, controls, tasks = validate()
    require(sha(out/'frozen.json') == frozen and data.keys() == controls.keys() == tasks.keys()
            and len(tasks) == sum(public.SIZES.values()), 'Unfrozen or incomplete run')
    from examples_export import OLD_CSV, PREVIOUS, outcome_table, base
    require(public.POOL_SHA == OLD_CSV)

    def protocol():
        return dict(frozen=frozen, audit=sha(out/'audited.json'), pool_csv=OLD_CSV,
                    previous_csv=public.PREVIOUS_SHA, previous_manifest=public.PRIOR_MANIFEST,
                    pool_frozen=PREVIOUS, simulations=0, scripts=base.versions([
                        'arbitration_score.py', 'examples_export.py', 'results/arbitration/scores.py',
                        *sorted(p.name for p in ROOT.glob('arbitration_*.py') if p.name != 'arbitration_score.py')]))

    cfg = protocol()
    old, cache = outcome_table(data)
    prior, prior_grades = previous(out.parent/'specfirst')
    require(prior.keys() == tasks.keys())
    rows = []
    for k in sorted(tasks):
        ctrl = controls[k]
        require(old[k]['native'] == ctrl['native'] and old[k]['pool'] == ctrl['pool'],
                'Historical pool differs')
        rows.append(project(k, tasks[k], ctrl, prior[k], prior_grades[k], cache))
    summary = public.analyze(rows)
    require(cfg == protocol() and sha(out/'frozen.json') == frozen, 'Frozen inputs changed')
    return cfg, dict(frozen=frozen, tasks=rows, summary=summary)


@contextmanager
def locked():
    import arbitration_run as run
    with (run.OUT/'run.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        dest = run.OUT/'evaluation'
        require(dest.resolve() == dest)
        cfg, grades = compute(run.OUT, run.validated)
        yield dest, cfg, grades


def grade():
    with locked() as (dest, cfg, grades):
        from examples_export import pair
        dest.mkdir(mode=0o700, exist_ok=True)
        pair.seal(dest/'scoring.json', cfg)
        pair.seal(dest/'scores.json', dict(grades, protocol=sha(dest/'scoring.json')))
        print(public.table(grades['summary']))


if __name__ == '__main__':
    os.umask(0o077)
    grade()
