"""Offline ChipMATE functional grading for frozen original and proof-assisted agents."""
import argparse
from collections import Counter
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile

from agent_a import ROOT, sha
from batch import SIZES, digest
import proof_more_score as previous
from proof_more_score import read, seal, unique

ARMS = ('baseline', 'proof')
OUT = ROOT/'runs/legacy_proof'


def _checked(path, expected):
    if path.resolve() != path or not path.is_file():
        raise ValueError(f'Missing or indirect file at {path}')
    raw = path.read_bytes()
    if not raw.strip() or digest(raw) != expected:
        raise ValueError(f'Empty or changed file at {path}')
    return raw


def frozen_designs(out):
    """Verify both submissions and every trace before opening grades or testbenches."""
    out = out.resolve()
    raw = (out/'frozen.json').read_bytes()
    freeze = json.loads(raw, object_pairs_hook=unique)
    cfg = json.loads(_checked(out/'manifest.json', freeze['manifest_sha256']),
                     object_pairs_hook=unique)
    traces = json.loads(_checked(out/'traces.json', freeze['traces_sha256']),
                        object_pairs_hook=unique)
    ids = cfg['ids']
    if (not isinstance(ids, list) or any(not isinstance(k, str) or not re.fullmatch(
            r'\w+/[\w-]+', k) for k in ids)
            or Counter(k.split('/')[0] for k in ids) != SIZES or len(set(ids)) != len(ids)
            or set(ids) != freeze['tasks'].keys() or set(ids) != traces.keys()):
        raise ValueError('Incomplete freeze or unexpected task IDs')
    keys = tuple(sorted(ids))
    designs = {}
    for key in keys:
        arms = freeze['tasks'][key]
        if set(arms) != set(ARMS):
            raise ValueError(f'Incorrect arm names at {key}')
        _checked(out/key/'trace.json', traces[key])
        for arm, root in (('proof', out), ('baseline', previous.HISTORY)):
            path = root/key/'Design.sv'
            expected = arms[arm]
            if expected is None and os.path.lexists(path):
                raise ValueError(f'Unexpected unselected RTL at {path}')
            designs[key, arm] = None if expected is None else _checked(path, expected)

    # Pin the task identities and public inputs to the old generation run. That
    # archive's private scores and benchmark data are still unopened here.
    past = read(previous.HISTORY/'frozen.json')
    manifest = json.loads(_checked(previous.HISTORY/'manifest.json', past['manifest_sha256']),
                          object_pairs_hook=unique)
    if (past['tasks'].keys() != set(keys) or cfg['public_sha256'] != manifest['public_sha256']
            or any(past['tasks'][k]['design'] != freeze['tasks'][k]['baseline'] for k in keys)):
        raise ValueError('Baseline does not match historical freeze')
    return digest(raw), keys, designs


def protocol(frozen, history):
    import study_score

    cfg = study_score.protocol(frozen, single=True, dataset=None)
    cfg['history'] = history
    for name in ('legacy_proof_score.py', 'proof_more_score.py', 'proof_score.py',
                 'study_summary.py', 'mate_sim.py', 'rtlflow.py'):
        cfg['scripts'][name] = sha(ROOT/name)
    return cfg


def inputs(keys, out):
    import study_score

    tasks, _ = study_score.inputs(True, set(keys), None)
    public = {k: dict(question=t['question'], header=t['header']) for k, (t, _) in tasks.items()}
    if digest(json.dumps(public, sort_keys=True).encode()) != read(out/'manifest.json')['public_sha256']:
        raise ValueError('Benchmark inputs differ from generation')
    return tasks


def scoring_config(frozen, history, resimulate):
    cfg = protocol(frozen, history)
    if resimulate:
        cfg['resimulate'] = True
    return cfg


def score(out, workers=24, *, resimulate=False):
    frozen, keys, designs = frozen_designs(out)
    from proof_score import aggregate
    from property_all_score import check_space

    check_space(out)
    history, expected, old = previous.historical(keys)
    if any(old[k, 'historical'] != designs[k, 'baseline'] for k in keys):
        raise ValueError('Baseline changed while checking archived verdicts')
    cfg = scoring_config(frozen, history, resimulate)
    tasks = inputs(keys, out)
    seal(out/'scoring.json', cfg)
    scoring = sha(out/'scoring.json')
    # The shared evaluator keys each verdict by both task ID and RTL hash.
    # Historical reuse also requires matching simulator and harness versions.
    jobs = old | {(k, 'proof'): designs[k, 'proof'] for k in keys}
    reuse = expected if history['reuse_verdicts'] and not resimulate else {}
    outcomes = previous.simulate(out, tasks, jobs, reuse, scoring, workers)
    rows = {k: {} for k in keys}
    for (key, arm), code in designs.items():
        hashed = digest(code) if code else None
        status = outcomes[key, hashed] if hashed else 'no_submission'
        rows[key][arm] = dict(chipmate=status, design_sha256=hashed)

    if (frozen_designs(out) != (frozen, keys, designs)
            or previous.historical(keys) != (history, expected, old)
            or scoring_config(frozen, history, resimulate) != cfg or sha(out/'scoring.json') != scoring):
        raise ValueError('Inputs changed during scoring')
    inputs(keys, out)
    groups = {s: {k: rows[k] for k in keys if k.startswith(s+'/')} for s in SIZES}
    groups['combined'] = rows
    summary = {s: {a: aggregate(group, a, 'chipmate') for a in ARMS} for s, group in groups.items()}
    result = dict(frozen_sha256=frozen, scoring_sha256=scoring, tasks=rows,
                  summary={'chipmate': summary})
    seal(out/'scores.json', result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=OUT)
    parser.add_argument('--workers', type=int, default=24)
    parser.add_argument('--resimulate', action='store_true',
                        help='Grade every submitted task from scratch, ignoring historical grades')
    args = parser.parse_args()
    out = args.out.resolve()
    if not 1 <= args.workers <= 64 or out.is_relative_to(ROOT/'results'):
        parser.error('Use a private run directory and 1 to 64 workers')
    os.umask(0o077)
    tmp = str(Path(os.environ.get('TMPDIR') or out).resolve())
    tempfile.tempdir = tmp
    os.environ.update(TMPDIR=tmp, TMP=tmp, TEMP=tmp)
    with (out/'.score.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = score(out, args.workers, resimulate=args.resimulate)
    print(json.dumps(result['summary'], indent=2))


if __name__ == '__main__':
    main()
