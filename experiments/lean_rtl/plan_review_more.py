"""Run the unchanged Goedel plan/review policy on the other three ChipMATE suites."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import fcntl
import os
from pathlib import Path
import shutil
import tempfile
from threading import BoundedSemaphore
import time

import plan_review as pr
from plan_review import batch, read, rtl, seal, sha

OUT = rtl.ROOT / 'runs/plan_review_more/goedel'
SUITES = ('cvdp', 'rtllm', 'chipbench')


def prepare(out):
    import importlib
    inputs = {}
    for suite in SUITES:
        for t in importlib.import_module('bench_' + suite).tasks():
            inputs[suite+'/'+t['id']] = dict(question=t['question'], header=t['header'])
    jobs(inputs)
    seal(out/'inputs.json', inputs)


def jobs(inputs):
    archive = read(pr.ARCHIVE)['prompts']
    expected = {s+'/'+k: v for s in SUITES for k, v in archive[s].items()}
    if len(expected) != 141 or expected.keys() != inputs.keys():
        raise ValueError('Expected the 141 archived non-VerilogEval tasks')
    result = {}
    for key, row in inputs.items():
        if set(row) != {'question', 'header'} or row['header'].count(';') != 1:
            raise ValueError(f'Unexpected input at {key}')
        q, io = row['question'], rtl.interface(row['header'])
        if batch.digest(rtl.prompt(q, io).encode()) != expected[key]:
            raise ValueError(f'Changed public specification at {key}')
        result[key] = (q, io)
    return result


def configuration(out):
    m = pr.manifest(out)
    m['scripts']['plan_review_more'] = sha(Path(__file__))
    return m


def ordered(tasks):
    # Round robin over decreasing prompt lengths across independent servers.
    return sorted(tasks, key=lambda k: (-len(tasks[k][0]), k))


def check_record(path, row):
    calls = row['calls']
    if not 3 <= len(calls) <= 20 or [c['round'] for c in calls] != list(range(1,len(calls)+1)):
        raise ValueError(f'Invalid rounds at {path}')
    if {p.parent.name for p in path.glob('round_*/response.json')} != {f"round_{c['round']}" for c in calls}:
        raise ValueError(f'Unrecorded call at {path}')
    for c in calls:
        sub = path/f"round_{c['round']}"
        if sha(sub/'prompt.txt') != c['prompt'] or sha(sub/'response.json') != c['response']:
            raise ValueError(f'Changed call at {sub}')
        if c['stage']=='rtl' and (sha(sub/'Design.sv') != c['design'] or sha(sub/'Design.lean') != c['lean']):
            raise ValueError(f'Changed circuit at {sub}')


def execute(out, tasks, workers, parts, rank, replay):
    config = configuration(out)
    if read(out/'manifest.json') != config:
        raise ValueError('Different inputs or policy')
    frozen = out/'frozen.json'
    if not replay:
        if any((out/name).exists() for name in ('frozen.json','scoring.json','evaluation','scores.json')):
            raise ValueError('Generation closed')
        batch.verify_service('bf16', model=pr.MODEL.model)
    for place in [out, tempfile.gettempdir()]:
        if shutil.disk_usage(place).free < 2**30:
            raise OSError('Need free space for compilation')
    rtl.toolchain('sparkle')
    batch.COMPILE = BoundedSemaphore(min(16, workers))
    ids = ordered(tasks)[rank::parts]
    started = time.monotonic()

    def process(k):
        path = out/k
        record = path/'choice.json'
        if replay:
            expected = read(record)
            check_record(path, expected)
            with tempfile.TemporaryDirectory() as tmp:
                row = pr.trajectory(*tasks[k], Path(tmp), replay=path)
            if row != expected:
                raise ValueError(f'Replay diverged at {path}')
        elif record.is_file():
            row = read(record)
        else:
            row = pr.trajectory(*tasks[k], path)
            seal(record,row)
        check_record(path,row)
        return row

    results = {}
    errors = []
    with ThreadPoolExecutor(workers) as pool:
        pending = {pool.submit(process,k):k for k in ids}
        for f in as_completed(pending):
            k = pending[f]
            try:
                row = results[k] = f.result()
            except Exception as exc:
                print('Failed',k,repr(exc),flush=True)
                errors.append(exc)
                continue
            print(f'{len(results)}/{len(ids)}', k, len(row['calls']), row['stop'],
                  round(time.monotonic()-started), flush=True)
    if errors:
        raise errors[0]
    if config != configuration(out) or set(results)!=set(ids):
        raise RuntimeError('Incomplete or changed run')
    if replay:
        if results.keys() != tasks.keys():
            raise ValueError('Replay must cover all targets')
        seal(frozen,dict(manifest_sha256=sha(out/'manifest.json'),tasks=dict(sorted(results.items()))))
        print('Replayed and frozen',sha(frozen))
    else:
        batch.verify_service('bf16', model=pr.MODEL.model)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('phase',choices=['prepare','generate','replay'])
    p.add_argument('--out',type=Path,default=OUT)
    p.add_argument('--workers',type=int,default=24)
    p.add_argument('--parts',type=int,default=1)
    p.add_argument('--rank',type=int,default=0)
    args=p.parse_args()
    os.umask(0o077)
    out=args.out.resolve()
    if (not 1 <= args.workers <= 96 or not 0 <= args.rank < args.parts <= 141 or
            (args.phase!='generate' and args.parts!=1) or out.is_relative_to(rtl.ROOT/'results')):
        p.error('Invalid output, partition, or worker count')
    out.mkdir(exist_ok=True,parents=True)
    with (out/'run.lock').open('a') as lock:
        shared=args.phase=='generate'
        fcntl.flock(lock,(fcntl.LOCK_SH if shared else fcntl.LOCK_EX)|fcntl.LOCK_NB)
        if args.phase=='prepare':
            prepare(out)
            if not (out/'manifest.json').exists() and any(out.glob('*/*/round_*')):
                raise ValueError('Existing calls without a manifest')
            seal(out/'manifest.json',configuration(out))
            print('Prepared 141 public tasks')
            return
        if shared:
            with (out/'partition.lock').open('a') as allocation:
                fcntl.flock(allocation, fcntl.LOCK_EX)
                seal(out/'parts.json', dict(parts=args.parts))
        tasks=jobs(read(out/'inputs.json'))
        with (out/f'part-{args.rank}.lock').open('a') as part:
            fcntl.flock(part,fcntl.LOCK_EX|fcntl.LOCK_NB)
            execute(out,tasks,args.workers,args.parts,args.rank,args.phase=='replay')


if __name__=='__main__':
    main()
