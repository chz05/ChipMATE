"""Full mathematical rewrite + independent bounded Lean checks, one BF16 trajectory per task."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
import fcntl
import os
from pathlib import Path
import shutil
import tempfile
from threading import BoundedSemaphore

import agent_a
import batch
import property_pilot as pilot
import rtlflow as rtl
from property_pilot import read, seal, sha
from spec_variants import clean_spec

DEFAULT = rtl.ROOT / 'runs/property_all'
ARCHIVE = agent_a.ARCHIVE / 'manifest.json'


def prepare(root):
    """This separate process strips the source records down to public inputs."""
    groups = batch.collect()
    public = {suite + '/' + t['id']: dict(question=t['question'], header=t['header'])
              for suite, tasks in groups.items() for _, t, _, _, _ in tasks}
    current = batch.manifest(groups)
    old = read(ARCHIVE)
    for key in ('prompts', 'chipbench_subset', 'chipbench_revision', 'params', 'tutorial'):
        if current[key] != old[key]:
            raise ValueError(f'Changed benchmark or sampling settings: {key}')
    public_jobs(public)
    seal(root/'inputs.json', public)
    print('Sealed', len(public), 'public tasks', sha(root/'inputs.json'))


def public_jobs(public):
    expected = {s+'/'+k: digest for s, tasks in read(ARCHIVE)['prompts'].items()
                for k, digest in tasks.items()}
    if set(expected) != set(public) or len(public) != sum(batch.SIZES.values()):
        raise ValueError('Wrong task set')
    jobs = {}
    for key, item in public.items():
        if set(item) != {'question', 'header'}:
            raise ValueError(f'Unexpected private field in {key}')
        q, header = item['question'], item['header']
        if header.count(';') != 1 or not header.rstrip().endswith(';'):
            raise ValueError(f'Expected declaration only: {key}')
        io = rtl.interface(header)
        if batch.digest(rtl.prompt(q, io).encode()) != expected[key]:
            raise ValueError(f'Public prompt changed: {key}')
        jobs[key] = q, io
    return jobs


def held_cases(cases, io):
    """Sample immediately after each edge, before the next stimulus can affect outputs."""
    if not cases or io['clock'] is None:
        return cases
    # The pilot used a single stream for registered outputs. With mixed combinational
    # and registered outputs, restart each prefix and hold the last input through sampling.
    out = []
    for trace in cases:
        xs, ys = trace['inputs'], trace['expected']
        if len(xs) != len(ys) or not ys or ys[0] is not None or xs[-1] != xs[-2]:
            raise ValueError('Invalid edge alignment')
        for t, y in enumerate(ys):
            if y is not None:
                out.append(dict(inputs=xs[:t] + [xs[t-1]], expected=[None]*t + [y]))
    return out


def trajectory(job, folder, offline):
    q, io = job
    # Each request has one user message. Seal the verifier's independent claims
    # before circuit generation. No contract, proposal or feedback goes to that role.
    claims = pilot.claims(q, io, folder/'properties', offline)
    contract = pilot.contract(q, io, folder/'structure', offline)
    trace = pilot.design(contract['text'] or clean_spec(q), io, held_cases(claims['cases'], io),
                         folder/'structured', offline)
    selected = trace['verified'] if trace['verified'] is not None else trace['first']
    result = dict(claims=claims, contract=contract, trace=trace, selected=selected)
    seal(folder/'choice.json', result)
    return result


def manifest(root, key):
    old = read(ARCHIVE)
    checkpoint = asdict(batch.CHECKPOINTS[agent_a.MODELS[key]])
    # The pilot request wrapper uses the VerilogEval temperature for every call.
    if (batch.TEMP != dict.fromkeys(batch.SIZES, old['temperature']) or batch.SETTINGS != old['params']
            or checkpoint != old['models'][key] or checkpoint['precision'] != 'bf16'):
        raise ValueError('Inconsistent request settings or checkpoint')
    return dict(model=key, checkpoint=checkpoint, params=batch.SETTINGS, temperature=old['temperature'],
                compiler=rtl.TOOLCHAINS['sparkle'], inputs_sha256=sha(root/'inputs.json'),
                public_baseline_sha256=sha(ARCHIVE), chipbench_revision=old['chipbench_revision'],
                scripts={n: sha(rtl.ROOT/(n+'.py')) for n in (*pilot.SCRIPTS, 'property_all')},
                iverilog_sha256=sha(Path(shutil.which('iverilog'))),
                design_seeds=[0, 1, 2], repair_seeds=[3, 4, 5, 6], property_seeds=[7, 8], structure_seed=9,
                selection='verified_else_first', timing='hold_each_input_through_edge')


def run(root, key, workers, offline):
    dest = root / key
    frozen = dest/'frozen.json'
    if offline and not frozen.is_file():
        raise ValueError('Replay needs a frozen run')
    if not offline and (frozen.exists() or (root/'scoring.json').exists()
                        or any(root.glob('*/scores.json')) or any(root.glob('*/evaluation'))):
        raise ValueError('Generation closed')
    jobs = public_jobs(read(root/'inputs.json'))
    seal(dest/'manifest.json', manifest(root, key))
    rtl.toolchain('sparkle')
    for folder in (dest, tempfile.gettempdir()):
        if shutil.disk_usage(folder).free < 2**30:
            raise RuntimeError('Need 1 GiB free for artifacts and temporary files')
    # The pilot owns the request adapter. One invocation handles one model only.
    pilot.MODEL = batch.CHECKPOINTS[agent_a.MODELS[key]]
    if not offline:
        batch.verify_service('bf16', model=pilot.MODEL.model)
    batch.COMPILE = BoundedSemaphore(min(16, workers))
    results = {}
    with ThreadPoolExecutor(workers) as pool:
        pending = {}
        for task in sorted(jobs, key=lambda k: -len(jobs[k][0])):
            folder = dest/task
            if not offline and (folder/'choice.json').is_file():
                results[task] = read(folder/'choice.json')
            else:
                pending[pool.submit(trajectory, jobs[task], folder, offline)] = task
        for future in as_completed(pending):
            task = pending[future]
            try:
                record = results[task] = future.result()
            except Exception:
                print('Unfinished task', task, flush=True)
                # Other tasks are independent. Finish checkpointing them for resume.
                raise
            calls = sum(len(record[k]['calls']) for k in ('claims', 'contract', 'trace'))
            print(f'{len(results)}/{len(jobs)}', task, calls, record['trace']['first'],
                  record['trace']['verified'], record['selected'], flush=True)
    if set(results) != set(jobs):
        raise ValueError('Incomplete run')
    if manifest(root, key) != read(dest/'manifest.json'):
        raise ValueError('Run configuration changed')
    seal(frozen, dict(manifest_sha256=sha(dest/'manifest.json'),
                      tasks={t: results[t] for t in sorted(results)}))
    print('Frozen', key, sha(frozen), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['prepare', 'generate', 'replay'])
    parser.add_argument('model', nargs='?', choices=agent_a.MODELS)
    parser.add_argument('--out', type=Path, default=DEFAULT)
    parser.add_argument('--workers', type=int, default=48)
    args = parser.parse_args()
    os.umask(0o077)
    root = args.out.resolve()
    if root.is_relative_to(rtl.ROOT/'results') or not 1 <= args.workers <= 96:
        parser.error('Use a private run directory and 1 to 96 workers')
    if (args.phase == 'prepare') != (args.model is None):
        parser.error('Provide a model only for generate or replay')
    dest = root / args.model if args.model else root
    dest.mkdir(exist_ok=True, parents=True)
    with (dest/'.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.phase == 'prepare':
            prepare(root)
        else:
            run(root, args.model, args.workers, args.phase == 'replay')


if __name__ == '__main__':
    main()
