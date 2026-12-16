"""Score the four frozen model runs offline. No generation or candidate selection by score."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import fcntl
import gzip
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

from agent_a import MODELS, ROOT, read, sha
import batch
import property_all
from property_pilot import seal
from property_score import choices, verify_calls


VERDICTS = {'pass', 'mismatch', 'timeout', 'compile_fail', 'tb_incompat',
            'simulation_error', 'simulation_fail'}
INFRA = (b'no space left', b'disk quota exceeded', b'out of memory', b'cannot allocate memory',
         b'resource temporarily unavailable', b'too many open files', b'permission denied',
         b'error opening temporary file', b'please check tmp')


def frozen_designs(out):
    """Verify all four freezes before loading any benchmark data. Keep seed zero valid."""
    inputs = read(out/'inputs.json')
    if (Counter(k.partition('/')[0] for k in inputs) != batch.SIZES or
            any(not re.fullmatch(r'[^/]+/[^./][^/]*', k) for k in inputs)):
        raise ValueError('Invalid benchmark task list')
    freezes, pairs, designs = {}, {}, {}
    for model in MODELS:
        root = out/model
        manifest = read(root/'manifest.json')
        freeze = read(root/'frozen.json')
        if (manifest != property_all.manifest(out, model) or
                freeze['manifest_sha256'] != sha(root/'manifest.json') or
                freeze['tasks'].keys() != inputs.keys()):
            raise ValueError(f'Invalid or incomplete freeze for {model}')
        freezes[model] = sha(root/'frozen.json')
        for key, row in freeze['tasks'].items():
            folder = root/key
            if row != read(folder/'choice.json'):
                raise ValueError(f'Changed task selection at {folder}')
            for label, subdir, options in [('contract', 'structure', ([9],)),
                                           ('claims', 'properties', ([7], [7, 8]))]:
                calls = row[label]['calls']
                if [c['seed'] for c in calls] not in options:
                    raise ValueError(f'Invalid {label} calls for {folder}')
                verify_calls(folder/subdir, calls)
            path = folder/'structured'
            first, verified = choices(path, 'structured', row['trace'])
            selected = verified if verified is not None else first
            if row['selected'] != selected:
                raise ValueError(f'Incorrect fallback at {folder}')
            pairs[model, key] = (first, selected)
            for seed in {first, selected} - {None}:
                designs[model, key, seed] = (path/str(seed)/'Design.sv').read_bytes().decode('utf-8')
    return inputs, freezes, pairs, designs


def environment():
    lock = read(ROOT/'data/lock.json')
    for directory, section in [(ROOT.parents[1], 'chipmate'), (ROOT/'data', 'metadata')]:
        for name, expected in lock[section].items():
            if sha(directory/name) != expected:
                raise ValueError(f'Changed benchmark file {name}')
    versions = subprocess.check_output([os.environ.get('CVDP_PYTHON', sys.executable), '-B', '-c',
                                        'import cocotb, pytest; print(cocotb.__version__, pytest.__version__)'],
                                       text=True).split()
    scripts = ['property_all_score.py', 'property_score.py', 'data/lock.json',
               *[f'bench_{suite}.py' for suite in batch.SIZES]]
    return dict(scripts={name: sha(ROOT/name) for name in scripts},
                tools={name: sha(Path(shutil.which(name))) for name in ('iverilog', 'vvp')},
                cocotb=versions[0], pytest=versions[1])


def check_space(dest):
    for target in (dest, tempfile.gettempdir()):
        if shutil.disk_usage(target).free < 256 * 1024**2:
            raise RuntimeError(f'Too little temporary space at {target}')


def check_logs(dest):
    for log in dest.glob('*.log'):
        with log.open('rb') as stream:
            prev = b''
            while chunk := stream.read(1024 * 1024):
                block = prev + chunk.lower()
                if any(message in block for message in INFRA):
                    raise RuntimeError(f'Inspect simulator environment in {log}')
                prev = block[-64:]
        if log.stat().st_size > 8 * 1024**2:
            # Preserve every byte of large timeout logs without keeping them uncompressed.
            with log.open('rb') as src, gzip.open(log.with_suffix('.log.gz'), 'wb', compresslevel=1) as dst:
                shutil.copyfileobj(src, dst)
            log.unlink()


def evaluate(dest, task, fn, design, scoring_hash):
    dest.mkdir(parents=True, exist_ok=True)
    verdict = dest/'verdict.json'
    identity = dict(scoring_sha256=scoring_hash, design_sha256=batch.digest(design.encode()),
                    task_id=task['id'])
    if verdict.exists():
        cached = read(verdict)
        if cached['outcome'] not in VERDICTS or any(cached[k] != v for k, v in identity.items()):
            raise ValueError(f'Stale verdict in {dest}')
        return cached['outcome']
    check_space(dest)
    start = time.monotonic()
    result = fn(task, design, dest)
    seconds = time.monotonic() - start
    check_space(dest)
    check_logs(dest)
    if result not in VERDICTS:
        raise RuntimeError(f'Inspect {dest}: {result}')
    batch.write_json(verdict, dict(identity, outcome=result, seconds=seconds))
    return result


def score(out, workers):
    inputs, freezes, pairs, designs = frozen_designs(out)
    seal(out/'scoring.json', dict(frozen_sha256=freezes, **environment()))
    scoring_hash = sha(out/'scoring.json')
    tasks = {s + '/' + t['id']: (t, fn) for group in batch.collect().values()
             for s, t, _, _, fn in group}
    public = {k: dict(question=t['question'], header=t['header']) for k, (t, _) in tasks.items()}
    if public != inputs:
        raise ValueError('Scoring inputs differ from the public generation inputs')

    # Prioritize long CVDP simulations across all models. Identical choices run once.
    jobs = sorted(designs, key=lambda job: not job[1].startswith('cvdp/'))
    outcomes = {}
    with ThreadPoolExecutor(workers) as pool:
        futures = {}
        for job in jobs:
            model, key, seed = job
            dest = out/model/'evaluation'/key/str(seed)
            futures[pool.submit(evaluate, dest, *tasks[key], designs[job], scoring_hash)] = job
        for n, future in enumerate(as_completed(futures), 1):
            try:
                outcomes[futures[future]] = future.result()
            except Exception:
                print('Scoring interrupted at', futures[future], file=sys.stderr, flush=True)
                raise
            if n % 50 == 0 or n == len(jobs):
                print(f'Scored {n}/{len(jobs)} distinct model/task/seed designs', flush=True)

    for model in MODELS:
        rows = {}
        for key in inputs:
            rows[key] = {label: 'no_submission' if seed is None else outcomes[model, key, seed]
                         for label, seed in zip(('first', 'selected'), pairs[model, key], strict=True)}
        seal(out/model/'scores.json', dict(frozen_sha256=freezes[model], tasks=rows))
        print(model, Counter(row['selected'] for row in rows.values()))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out', type=Path, default=ROOT/'runs/property_all')
    p.add_argument('--workers', type=int, default=32)
    args = p.parse_args()
    out = args.out.resolve()
    if not 1 <= args.workers <= 64 or out.is_relative_to(ROOT/'results'):
        p.error('Use a private run directory and 1 to 64 workers')
    os.umask(0o077)
    # Python and Icarus can give precedence to different temporary directory variables.
    directory = tempfile.gettempdir()
    os.environ.update(TMPDIR=directory, TMP=directory, TEMP=directory)
    with (out/'.score.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        score(out, args.workers)


if __name__ == '__main__':
    main()
