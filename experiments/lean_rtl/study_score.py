"""Offline functional scoring of one frozen submission per task for one study arm."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import fcntl
import importlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from agent_a import ARCHIVE, ROOT, read, sha
from batch import digest
import plan_review_score as ve
import property_all_score as legacy
from property_pilot import seal

SIZES = {'vev2': 156, 'rtllm': 33, 'chipbench': 30, 'cvdp': 78}


def suites(single):
    return tuple(name for name in SIZES if single or name != 'vev2')


def checked_design(path, expected):
    code = path.read_bytes()
    if not code.strip() or digest(code) != expected:
        raise ValueError(f'Empty or changed design at {path}')
    return code


def round_design(folder, row):
    selected = row['selected']
    if selected is not None and type(selected) is not int:
        raise ValueError(f'Invalid selection at {folder}')
    rtl = {}
    last = 0
    for call in row['calls']:
        n = call['round']
        if type(n) is not int or not last < n <= 20:
            raise ValueError(f'Invalid round at {folder}')
        last = n
        if call['stage'] == 'rtl':
            rtl[n] = checked_design(folder/f'round_{n}'/'Design.sv', call['design'])
    if ('first' in row and row['first'] != next(iter(rtl), None)) or (
            selected not in rtl and (rtl or selected is not None)):
        raise ValueError(f'Selection does not correspond to a built circuit at {folder}')
    return selected, rtl.get(selected)


def frozen_designs(out, single):
    """Validate the entire freeze before opening any benchmark files."""
    raw = (out/'frozen.json').read_bytes()
    freeze = json.loads(raw)
    prompts = read(ARCHIVE/'manifest.json')['prompts']
    expected = {s+'/'+name for s in suites(single) for name in prompts[s]}
    if (any(len(prompts[s]) != SIZES[s] for s in suites(single))
            or freeze['tasks'].keys() != expected
            or freeze['manifest_sha256'] != sha(out/'manifest.json')):
        raise ValueError('Incomplete freeze, incorrect task set or changed manifest')
    rows, designs = {}, {}
    for task, row in sorted(freeze['tasks'].items()):
        if not re.fullmatch(r'\w+/[\w-]+', task):
            raise ValueError(f'Invalid task ID {task}')
        folder = out/task
        if single:
            n = None
            code = None if row['design'] is None else checked_design(folder/'Design.sv', row['design'])
        else:
            n, code = round_design(folder, row)
        if code is not None:
            designs[task] = code
        rows[task] = dict(selected_round=n, design_sha256=digest(code) if code else None)
    return digest(raw), rows, designs


def chipmate_ve(task, design, dest):
    """Use the diagnostic version of ChipMATE's 200-stimulus simulation."""
    from bench_vev2 import synth_tb
    tb = synth_tb(task['ref'])
    if not tb or ' !== ' not in tb:
        raise ValueError(f'Failed to build testbench for {task["id"]}')
    status, detail = ve.chipmate_sim(design, task['ref'], tb)
    if detail:
        (dest/'diagnostic.log').write_text(detail)
    return status


def checked_scorer(suite, fn):
    """A missing simulator output file alone is not evidence that RTL failed to compile."""
    log_name = {'rtllm': 'compile.log', 'chipbench': 'chipbench_compile.log', 'cvdp': 'cvdp.log'}[suite]

    def run(task, design, dest):
        status = fn(task, design, dest)
        if status == 'compile_fail':
            log = dest/log_name
            with log.open('rb') as stream:
                start = stream.read(65536)
            if not start.strip() or re.search(
                    rb'ModuleNotFoundError:|ImportError:|FileNotFoundError:|error while loading shared libraries|'
                    rb'cannot execute|command not found|segmentation fault|killed by signal', start, re.I):
                raise RuntimeError(f'Inspect simulator startup at {log}')
        return status

    return run


def inputs(single, ids, dataset):
    tasks = {}
    for suite in suites(single):
        mod = importlib.import_module('bench_'+suite)
        fn = chipmate_ve if suite == 'vev2' else checked_scorer(suite, mod.score)
        for task in mod.tasks():
            key = suite+'/'+task['id']
            if key in tasks:
                raise ValueError(f'Duplicate task {key}')
            tasks[key] = (task, fn)
    if tasks.keys() != ids:
        raise ValueError('Benchmark IDs differ from the frozen set')
    nv = {}
    if dataset is not None:
        names = {key.split('/')[1] for key in ids if key.startswith('vev2/')}
        nv = {'vev2/'+k: data for k, data in ve.inputs(dataset, names).items()}
    return tasks, nv


def protocol(frozen, single, dataset):
    config = legacy.environment()
    for name in ('study_score.py', 'plan_review_score.py', 'property_all_vev2.py'):
        config['scripts'][name] = sha(ROOT/name)
    config['versions'] = {
        name: subprocess.check_output([name, '-V'], stderr=subprocess.STDOUT).splitlines()[0].decode()
        for name in ('iverilog', 'vvp')}
    return dict(frozen_sha256=frozen, single=single, suites=list(suites(single)),
                upstream_revision=ve.REVISION if dataset is not None else None,
                upstream_sha256=ve.DATA_SHA if dataset is not None else None, **config)


def aggregate(rows, column):
    counts = Counter(row[column] for row in rows)
    return dict(pass_rate=counts['pass']/sum(counts.values()), outcomes=dict(counts))


def report(out, rows, single, dataset, frozen, scoring):
    summary = {'chipmate': {}}
    for suite in suites(single):
        group = [row for task, row in rows.items() if task.startswith(suite+'/')]
        summary['chipmate'][suite] = aggregate(group, 'chipmate')
        if suite == 'vev2' and dataset is not None:
            summary['verilogeval'] = {suite: aggregate(group, 'verilogeval')}
    summary['chipmate']['combined'] = aggregate(rows.values(), 'chipmate')
    stream = io.StringIO()
    fields = ['task', 'selected_round', 'design_sha256', 'chipmate', 'verilogeval']
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\n')
    writer.writeheader()
    for task, row in rows.items():
        writer.writerow(dict(task=task, **row))
    data = stream.getvalue().encode()
    result = dict(frozen_sha256=frozen, scoring_sha256=scoring, csv_sha256=digest(data),
                  summary=summary, tasks=rows)
    csv_path = out/'scores.csv'
    if csv_path.exists() and csv_path.read_bytes() != data:
        raise ValueError('Different scores.csv already exists')
    seal(out/'scores.json', result)
    if not csv_path.exists():
        tmp = out/'scores.csv.tmp'
        tmp.write_bytes(data)
        tmp.replace(csv_path)
    print(json.dumps(summary, indent=2))
    return result


def score(out, *, single=False, dataset=None, workers=24):
    if dataset is not None and not single:
        raise ValueError('Only the 297-task --single arm includes VerilogEval')
    frozen, rows, designs = frozen_designs(out, single)
    legacy.check_space(out)
    config = protocol(frozen, single, dataset)
    tasks, nv = inputs(single, rows.keys(), dataset)
    seal(out/'scoring.json', config)
    scoring = sha(out/'scoring.json')
    results = {}
    # CVDP keeps its 300-second wall timeout. Start it first and cache each verdict.
    with ThreadPoolExecutor(workers) as pool:
        pending = {}
        for key in sorted(designs, key=lambda k: not k.startswith('cvdp/')):
            dest = out/'evaluation'/key
            future = pool.submit(legacy.evaluate, dest, *tasks[key], designs[key].decode(), scoring)
            pending[future] = (key, 'chipmate')
        for key in sorted(nv.keys() & designs.keys()):
            future = pool.submit(ve.evaluate, out, scoring, key, rows[key]['design_sha256'],
                                 designs[key], nv[key], 'verilogeval')
            pending[future] = (key, 'verilogeval')
        for n, future in enumerate(as_completed(pending), 1):
            try:
                results[pending[future]] = future.result()
            except Exception:
                for other in pending:
                    other.cancel()
                print('Scoring interrupted at', pending[future], flush=True)
                raise
            if n % 25 == 0 or n == len(pending):
                print(f'Checked {n}/{len(pending)} simulations', flush=True)

    if frozen_designs(out, single) != (frozen, rows, designs):
        raise ValueError('Frozen inputs changed during scoring')
    for key, row in rows.items():
        row['chipmate'] = results[key, 'chipmate'] if key in designs else 'no_submission'
        row['verilogeval'] = None
        if key in nv:
            row['verilogeval'] = results[key, 'verilogeval'] if key in designs else 'no_submission'
    return report(out, rows, single, dataset, frozen, scoring)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True, help='Private directory for one frozen arm')
    parser.add_argument('--single', action='store_true',
                        help='Score 297 task-level Design.sv files instead of 141 selected rounds')
    parser.add_argument('--dataset', type=Path, help=f'Optional dataset_spec-to-rtl at {ve.REVISION}')
    parser.add_argument('--workers', type=int, default=24)
    args = parser.parse_args()
    out = args.out.resolve()
    if not 1 <= args.workers <= 64 or out.is_relative_to(ROOT/'results'):
        parser.error('Use a private run directory and 1 to 64 workers')
    if args.dataset is not None and not args.single:
        parser.error('--dataset requires --single')
    os.umask(0o077)
    # Use the run filesystem if TMPDIR is unset. Never let the tools silently
    # fall back to a full system temporary directory.
    temp = Path(os.environ.get('TMPDIR') or out).resolve()
    tempfile.tempdir = str(temp)
    os.environ.update(TMPDIR=str(temp), TMP=str(temp), TEMP=str(temp))
    with (out/'.score.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        score(out, single=args.single, dataset=args.dataset, workers=args.workers)


if __name__ == '__main__':
    main()
