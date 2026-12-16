"""Continue exhausted mathematical-specification trajectories, never sampling a baseline call twice."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import fcntl
import os
from pathlib import Path
import shutil
import tempfile
from threading import BoundedSemaphore

import property_all as main
from property_all import agent_a, batch, pilot, read, rtl, seal, sha
from property_score import choices, verify_calls
from property_vectors import failures, fix_prompt
from spec_variants import clean_spec

DEFAULT = rtl.ROOT/'runs/property_budget'
MODELS = ('goedel', 'pythagoras', 'seed_coder')
BUILD = (0, 1, 2, 10, 11, 12, 13, 14)
REPAIR = (3, 4, 5, 6, 15, 16, 17, 18, 19)


def next_seed(call, first):
    if call['stage'] == 'keep' or (call['stage'] == 'rtl' and call['check'] != 'fail'):
        return None
    if first is not None and first == call['seed']:
        return REPAIR[0]
    seq = BUILD if first is None else REPAIR
    i = seq.index(call['seed']) + 1
    return seq[i] if i < len(seq) else None


def feedback(original, answer, stage, diagnostic, io, first, evidence):
    if stage == 'rtl':
        return fix_prompt(original, answer['content'], io, evidence)
    msg = agent_a.repair_prompt(original, answer['content'], diagnostic)
    if first is not None:
        msg += '\nPreviously observed discrepancies (from last build):\n' + str(evidence[:2])
    return msg


def resume_prompt(original, path, io, first, cases, calls):
    """Restore the last failed check and, if necessary, repeat the last failed build."""
    evidence = []
    if first is not None:
        latest = next(c for c in reversed(calls) if c['stage'] == 'rtl')
        observed = read(path/str(latest['seed'])/'check.json')
        evidence = list(failures(cases, observed['actual']))
        if observed['status'] != 'fail' or not evidence or len(evidence) != latest['mismatches']:
            raise ValueError('Repair requires a measured mismatch')
    last = calls[-1]
    answer = read(path/str(last['seed'])/'response.json')
    diagnostic = ''
    if last['stage'] != 'rtl':
        with tempfile.TemporaryDirectory(prefix='diagnostic-') as tmp:
            stage, diagnostic = pilot.agent_review.build(answer, io, Path(tmp))
        if stage != last['stage']:
            raise ValueError('Original failure did not reproduce')
    return feedback(original, answer, last['stage'], diagnostic, io, first, evidence), evidence


def extend(job, base, row, dest, offline):
    q, io = job
    trace = row['trace']
    path = base/'structured'
    first, verified = choices(path, 'structured', trace)
    if row['selected'] != (verified if verified is not None else first):
        raise ValueError('Invalid original selection')
    verify_calls(base/'properties', row['claims']['calls'])
    verify_calls(base/'structure', row['contract']['calls'])
    previous = trace['calls'][-1]
    seed = next_seed(previous, first)
    extra = []
    if seed is not None:
        if seed not in (10, 15):
            raise ValueError('Baseline stopped before exhausting its budget')
        original = rtl.prompt(row['contract']['text'] or clean_spec(q), io)
        cases = main.held_cases(row['claims']['cases'], io)
        msg, evidence = resume_prompt(original, path, io, first, cases, trace['calls'])
    used = sum(len(row[r]['calls']) for r in ('claims', 'contract', 'trace'))
    while seed is not None:
        if used + len(extra) >= 20:
            raise ValueError('Call budget exhausted')
        where = dest/'extra'/str(seed)
        answer = pilot.ask(where, msg, seed, extra, offline)
        call = extra[-1]
        if first is not None and answer['finish'] == 'stop' and answer['content'].strip() == 'KEEP':
            call['stage'] = 'keep'
            break
        stage, diagnostic = pilot.agent_review.build(answer, io, where)
        call['stage'] = stage
        if stage == 'rtl':
            call['design'] = sha(where/'Design.sv')
            if first is None:
                first = seed
            check, evidence = pilot.inspect_candidate(answer, io, cases, where)
            call.update(check=check, mismatches=len(evidence))
            if check == 'pass':
                verified = seed
        seed = next_seed(call, first)
        if seed is not None:
            msg = feedback(original, answer, stage, diagnostic, io, first, evidence)
    selected = verified if verified is not None else first
    result = dict(extra=extra, first=first, verified=verified, selected=selected)
    dest.mkdir(exist_ok=True, parents=True)
    seal(dest/'choice.json', result)
    return result


def run(source, out, model, workers, offline):
    if not offline and ((out/model/'frozen.json').exists() or (out/'scoring.json').exists()
                        or (source/'scoring.json').exists()):
        raise ValueError('Generation closed')
    dest = out/model
    base = source/model
    old = read(base/'frozen.json')
    baseline = read(base/'manifest.json')
    jobs = main.public_jobs(read(source/'inputs.json'))
    if (baseline != main.manifest(source, model) or old['manifest_sha256'] != sha(base/'manifest.json')
            or set(jobs) != set(old['tasks'])):
        raise ValueError('Invalid source')
    meta = dict(model=model, checkpoint=baseline['checkpoint'], base_sha256=sha(base/'frozen.json'),
                script_sha256=sha(Path(__file__)), params=baseline['params'], temperature=baseline['temperature'],
                build=list(BUILD), repair=list(REPAIR), limit=20)
    seal(dest/'manifest.json', meta)
    pilot.MODEL = batch.CHECKPOINTS[agent_a.MODELS[model]]
    batch.COMPILE = BoundedSemaphore(min(workers, 16))
    if not offline:
        batch.verify_service('bf16', model=pilot.MODEL.model)
    rtl.toolchain('sparkle')
    rows = {}

    def task(k):
        original = old['tasks'][k]
        if original != read(base/k/'choice.json'):
            raise ValueError(f'Changed baseline at {k}')
        if not offline:
            return extend(jobs[k], base/k, original, dest/k, False)
        # In replay, reconstruct the entire extension in a clean directory with cached replies.
        with tempfile.TemporaryDirectory(prefix='extra-') as tmp:
            copy = Path(tmp)
            for f in (dest/k/'extra').glob('*/response.json'):
                folder = copy/'extra'/f.parent.name
                folder.mkdir(parents=True)
                for name in ('prompt.txt', 'response.json'):
                    shutil.copyfile(f.parent/name, folder/name)
            check = extend(jobs[k], base/k, original, copy, True)
            if check != read(dest/k/'choice.json'):
                raise ValueError(f'Replay changed the selection at {k}')
            return check

    with ThreadPoolExecutor(workers) as pool:
        pending = {pool.submit(task, k): k for k in sorted(jobs, key=lambda k: -len(jobs[k][0]))}
        for future in as_completed(pending):
            key = pending[future]
            try:
                rows[key] = future.result()
            except Exception:
                print('Failed at', key, flush=True)
                raise
            if len(rows) % 10 == 0:
                print(len(rows), sum(len(r['extra']) for r in rows.values()), flush=True)
    if (meta['base_sha256'] != sha(base/'frozen.json') or meta['script_sha256'] != sha(Path(__file__))
            or len(list(dest.glob('*/*/extra/*/response.json'))) != sum(len(r['extra']) for r in rows.values())):
        raise ValueError('Source changed or orphaned calls')
    seal(dest/'frozen.json', dict(manifest_sha256=sha(dest/'manifest.json'), tasks={k: rows[k] for k in sorted(rows)}))
    print(model, len(rows), sum(len(r['extra']) for r in rows.values()), sha(dest/'frozen.json'), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=('generate', 'replay'))
    parser.add_argument('model', choices=MODELS)
    parser.add_argument('--workers', type=int, default=56)
    parser.add_argument('--source', type=Path, default=main.DEFAULT)
    parser.add_argument('--out', type=Path, default=DEFAULT)
    args = parser.parse_args()
    os.umask(0o077)
    source, out = args.source.resolve(), args.out.resolve()
    dest = out/args.model
    if (not 1 <= args.workers <= 96 or out.is_relative_to(rtl.ROOT/'results')
            or out.is_relative_to(source) or source.is_relative_to(out)):
        parser.error('Use separate private directories and 1 to 96 workers')
    if args.phase == 'replay' and not (dest/'frozen.json').exists():
        parser.error('Freeze first')
    dest.mkdir(parents=True, exist_ok=True)
    with (dest/'.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(source, out, args.model, args.workers, args.phase == 'replay')
