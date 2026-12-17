"""Offline four-suite scoring of frozen V+P candidate pools and fixed selections.

The only action taken on a candidate is to run its original bytes through the
suite evaluator. All pool members are evaluated for the retrospective ceiling.
No benchmark input is opened before the entire freeze has been validated.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile

import dual_score as ve
import mate_sim
import paired_agents as pair
import property_all_score as legacy
import study_score as study
from tri_score import VERDICTS as VE_VERDICTS, inventory, read_file

ROOT = Path(__file__).resolve().parent
ARMS = ('vp', 'lean', 'native', 'native_lean')
BASELINE = ROOT / 'runs' / 'tri_ve' / 'frozen.json'
BASELINE_SHA256 = '004f191a1e05772c1206dada7f22425cf743e9f0aa43ee902e23f942c112fd5f'


def frozen(root):
    """Return the freeze digest, task records and deduplicated (task, hash) bytes."""
    raw = read_file(root / 'frozen.json')
    record = json.loads(raw, object_pairs_hook=ve.unique)
    if (not isinstance(record, dict) or set(record) != {'manifest_sha256', 'tasks'}
            or record['manifest_sha256'] != ve.digest(read_file(root / 'manifest.json'))):
        raise ValueError('Invalid freeze or changed manifest')
    tasks = record['tasks']
    public = pair.public()
    if (not isinstance(tasks, dict) or tasks.keys() != public.keys()
            or any(not re.fullmatch(r'\w+/[\w-]+', k) for k in tasks)
            or Counter(k.partition('/')[0] for k in tasks) != study.SIZES):
        raise ValueError('Expected all 297 distinct public task IDs')
    baseline = read_file(BASELINE)
    if ve.digest(baseline) != BASELINE_SHA256:
        raise ValueError('Original V+P freeze changed')
    previous = json.loads(baseline, object_pairs_hook=ve.unique)['tasks']
    if {'vev2/'+k for k in previous} != {k for k in tasks if k.startswith('vev2/')}:
        raise ValueError('Task IDs differ from the V+P control')
    submissions = root / 'submissions'
    inventory(submissions, study.SIZES)
    for suite in study.SIZES:
        inventory(submissions/suite, (k.split('/')[1] for k in tasks if k.startswith(suite+'/')))
    designs = {}
    for task, row in tasks.items():
        if (not isinstance(row, dict) or set(row) != {'pool', *ARMS}
                or not isinstance(row['pool'], list) or len(row['pool']) not in (3, 6, 9)):
            raise ValueError('Invalid pool or selection fields for ' + task)
        pool = row['pool']
        for name in ARMS:
            bound = 3 if name in ('vp', 'lean') else len(pool)
            if type(row[name]) is not int or not 0 <= row[name] < bound:
                raise ValueError(f'Invalid {name} selection for {task}')
        if task.startswith('vev2/') and pool[row['vp']] != previous[task.split('/')[1]]['vp']:
            raise ValueError('V+P submission changed for ' + task)
        folder = submissions / task
        inventory(folder, (f'{i}.sv' for i, h in enumerate(pool) if h is not None))
        top = mate_sim.rtlflow.interface(public[task]['header'])['top']
        for i, digest in enumerate(pool):
            if digest is None:
                continue
            data = read_file(folder / f'{i}.sv')
            if not data.strip() or ve.digest(data) != digest:
                raise ValueError(f'Invalid or empty submission for {task}/{i}')
            code = data.decode()
            if mate_sim.prepare_dut(code, top) != code.strip():
                raise ValueError(f'Expected sanitized {top} for {task}/{i}')
            designs[task, digest] = data
    return ve.digest(raw), tasks, designs


def protocol(freeze, dataset, tasks):
    ve_names = {key.split('/')[1] for key in tasks if key.startswith('vev2/')}
    files = ('loop_score.py', 'tri_score.py', 'mate_sim.py', 'rtlflow.py',
             'paired_agents.py', 'isolated.py', 'isolated_exec.c')
    return dict(frozen_sha256=freeze, baseline_frozen_sha256=BASELINE_SHA256,
                arms=list(ARMS), suites=study.SIZES, functional=True,
                scripts={f:ve.digest((ROOT/f).read_bytes()) for f in files},
                nvlabs=ve.protocol(freeze, dataset, ve_names),
                other=study.protocol(freeze, False, None))


def evaluate(dest, dataset, other, scoring, key, digest, data):
    """Keep a small sealed cache. Legacy runners audit logs in private scratch."""
    is_ve = key.startswith('vev2/')
    allowed = VE_VERDICTS if is_ve else legacy.VERDICTS
    identity = dict(scoring_sha256=scoring, task=key, design_sha256=digest)
    parent = dest / key
    if parent.resolve() != parent:
        raise ValueError('Indirect cache path for ' + key)
    parent.mkdir(parents=True, exist_ok=True)
    path = parent / (digest+'.json')
    if path.exists():
        row = json.loads(read_file(path), object_pairs_hook=ve.unique)
        if (not isinstance(row, dict) or set(row) != {*identity, 'outcome', 'waveform'}
                or any(row[k] != v for k, v in identity.items())):
            raise ValueError('Stale verdict for ' + key)
        verdict, waveform = row['outcome'], row['waveform']
    else:
        legacy.check_space(dest)
        if is_ve:
            verdict, waveform = ve.simulate(dataset, key.split('/')[1], data)
        else:
            with tempfile.TemporaryDirectory(prefix='pool-', dir=dest) as tmp:
                verdict = legacy.evaluate(Path(tmp), *other[key], data.decode(), scoring)
            waveform = False
        legacy.check_space(dest)
    if verdict not in allowed or type(waveform) is not bool or (not is_ve and waveform):
        raise ValueError('Invalid simulator outcome for ' + key)
    ve.seal(path, dict(identity, outcome=verdict, waveform=waveform))
    return verdict, waveform


def summarize(tasks, rows):
    counts = {arm:{s:Counter() for s in (*study.SIZES, 'combined')}
              for arm in (*ARMS, 'primary_oracle', 'oracle')}
    for key, outcomes in rows.items():
        suite = key.partition('/')[0]
        values = {arm:outcomes[tasks[key][arm]] for arm in ARMS}
        for name, pool in [('primary_oracle', outcomes[:3]), ('oracle', outcomes)]:
            values[name] = 'pass' if 'pass' in pool else 'no_passing_candidate'
        for name, verdict in values.items():
            counts[name][suite][verdict] += 1
            counts[name]['combined'][verdict] += 1
    return {name:{s:dict(tasks=sum(c.values()), passed=c['pass'], outcomes=dict(c),
                         pass_rate=c['pass']/sum(c.values())) for s,c in suites.items()}
            for name,suites in counts.items()}


def score(out, dataset, workers=36):
    if not 1 <= workers <= 64:
        raise ValueError('Use 1 to 64 workers')
    out, dataset = out.resolve(), dataset.resolve()
    dest = out / 'evaluation'
    if dest.is_symlink() or dest.is_relative_to(dataset) or out.is_relative_to(ROOT/'results'):
        raise ValueError('Use a private evaluation directory')
    freeze, tasks, designs = frozen(out)
    dest.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(dest, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        legacy.check_space(dest)
        config = protocol(freeze, dataset, tasks)
        scoring = ve.seal(dest/'scoring.json', config)
        keys = {k for k in tasks if not k.startswith('vev2/')}
        other, _ = study.inputs(False, keys, None)
        if other.keys() != keys:
            raise ValueError('Benchmark IDs differ from frozen non-VerilogEval IDs')
        outcomes = {}
        jobs = sorted(designs, key=lambda k: not k[0].startswith('cvdp/'))
        with ThreadPoolExecutor(workers) as pool:
            pending = {pool.submit(evaluate, dest, dataset, other, scoring, *k, designs[k]): k
                       for k in jobs}
            for n,future in enumerate(as_completed(pending), 1):
                k = pending[future]
                try:
                    outcomes[k] = future.result()
                except Exception as exc:
                    for f in pending:
                        f.cancel()
                    raise RuntimeError(f'Scoring interrupted at {k[0]} / {k[1]}') from exc
                if n % 25 == 0 or n == len(jobs):
                    print(f'Checked {n}/{len(jobs)} unique frozen candidates', flush=True)
        if (frozen(out) != (freeze, tasks, designs) or protocol(freeze, dataset, tasks) != config
                or ve.digest(read_file(dest/'scoring.json')) != scoring):
            raise ValueError('Frozen pool or scoring environment changed during evaluation')
        rows = {task:[outcomes[task,h][0] if h is not None else 'no_submission'
                      for h in row['pool']] for task,row in tasks.items()}
        report = dict(frozen_sha256=freeze, scoring_sha256=scoring, simulations=len(outcomes),
                      tasks=rows, summary=summarize(tasks, rows),
                      waveform_compatibility=sorted({k for (k,_),(_,c) in outcomes.items() if c}))
        ve.seal(dest/'scores.json', report)
        return report
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--dataset', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=36)
    args = parser.parse_args()
    os.umask(0o077)
    temp = Path(os.environ.get('TMPDIR') or args.out).resolve()
    tempfile.tempdir = str(temp)
    os.environ.update(TMPDIR=str(temp), TMP=str(temp), TEMP=str(temp))
    report = score(args.out, args.dataset, args.workers)
    print(json.dumps(report['summary'], indent=2))


if __name__ == '__main__':
    main()
