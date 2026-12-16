"""Offline replay of first and submitted circuits on both VerilogEval V2 testbenches."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from agent_a import ARCHIVE, ROOT, read, sha
from batch import digest, write_json
from property_all_score import INFRA, check_space
from property_all_vev2 import simulate as chipmate_sim
from property_pilot import seal

DEFAULT = ROOT / 'runs/plan_review_ve/goedel'
REVISION = 'c498220d0a52248f8e3fdffe279075215bde2da6'
# Sorted filenames and SHA-256 digests of the 312 *_ref.sv and *_test.sv files.
DATA_SHA = 'f6af045a2c08b9fe60ac8f32f26c9b2bffd6369c21e75490e8bbdd7bf670c9e2'
LABELS = ('first', 'selected')
STATUSES = {
    'chipmate': {'pass', 'mismatch', 'timeout', 'compile_fail'},
    'verilogeval': {'pass', 'mismatch', 'compile_timeout', 'run_timeout',
                    'compile_fail', 'run_fail', 'bad_output'},
}


def frozen_designs(out):
    """Validate every recorded RTL hash before loading either set of simulation inputs."""
    raw = (out/'frozen.json').read_bytes()
    freeze = json.loads(raw)
    ids = read(ARCHIVE/'manifest.json')['prompts']['vev2']
    if (freeze['manifest_sha256'] != sha(out/'manifest.json')
            or len(ids) != 156 or freeze['tasks'].keys() != ids.keys()):
        raise ValueError('Incomplete freeze, wrong task IDs or changed manifest')
    rows, designs = {}, {}
    for task, row in sorted(freeze['tasks'].items()):
        if not re.fullmatch(r'Prob\d{3}_\w+', task) or not 1 <= len(row['calls']) <= 20:
            raise ValueError(f'Invalid task or call count at {task}')
        rtl = {}
        for i, call in enumerate(row['calls'], 1):
            if type(call['round']) is not int or call['round'] != i:
                raise ValueError(f'Invalid round at {task}/{i}')
            if call['stage'] == 'rtl':
                code = (out/task/f'round_{i}'/'Design.sv').read_bytes()
                if digest(code) != call['design'] or not re.search(rb'\bmodule\s+TopModule\b', code):
                    raise ValueError(f'Changed RTL at {task}/{i}')
                rtl[i] = (call['design'], code)
        if row['first'] != next(iter(rtl), None) or bool(rtl) != (row['selected'] is not None):
            raise ValueError(f'Invalid first build or missing selection at {task}')
        rows[task] = {}
        for label in LABELS:
            i = row[label]
            if i is not None and (type(i) is not int or i not in rtl):
                raise ValueError(f'Invalid {label} selection at {task}')
            key = None
            if i is not None:
                key, code = rtl[i]
                designs[task, key] = code
            rows[task][label + '_round'] = i
            rows[task][label + '_sha256'] = key
    return digest(raw), rows, designs


def inputs(dataset, ids):
    from bench_vev2 import CHIP, synth_tb, tasks
    lock = read(ROOT/'data/lock.json')['chipmate']
    for name in ('examples/verilogeval_v2.jsonl', 'paper_repro/vev2/spec_reword.py',
                 'paper_repro/vev2/vev2_framework.py'):
        if sha(CHIP/name) != lock[name]:
            raise ValueError(f'Changed ChipMATE dependency {name}')
    references = {t['id']: t['ref'] for t in tasks()}
    if references.keys() != ids:
        raise ValueError('ChipMATE task IDs changed')
    files = {p.name: p.read_bytes() for pattern in ('*_ref.sv', '*_test.sv')
             for p in dataset.glob(pattern)}
    listing = b''.join(name.encode() + b'\0' + hashlib.sha256(data).digest()
                       for name, data in sorted(files.items()))
    if digest(listing) != DATA_SHA:
        raise ValueError(f'Expected dataset_spec-to-rtl from NVlabs/verilog-eval {REVISION}')
    jobs = {}
    for task, ref in references.items():
        tb = synth_tb(ref)
        if not tb or ' !== ' not in tb:
            raise ValueError(f'Failed to construct ChipMATE testbench for {task}')
        jobs[task] = (ref, tb, files[task+'_ref.sv'], files[task+'_test.sv'])
    return jobs


def upstream_sim(code, ref, tb):
    """Use the same NVlabs tests and NL2Chip waveform-only edit as the earlier rerun."""
    with tempfile.TemporaryDirectory(prefix='score-ve-') as tmp:
        work = Path(tmp)
        (work/'ref.sv').write_bytes(ref)
        (work/'design.sv').write_bytes(code)
        (work/'test.sv').write_bytes(re.sub(rb'\btb_mismatch\s*,\s*', b'', tb))
        for stage, command in (
            ('compile', ['iverilog', '-g2012', '-o', 'sim.vvp', 'ref.sv', 'design.sv', 'test.sv']),
            ('run', ['vvp', 'sim.vvp']),
        ):
            try:
                proc = subprocess.run(command, cwd=work, timeout=30, capture_output=True)
            except subprocess.TimeoutExpired:
                return stage+'_timeout', 'wall clock timeout'
            log = proc.stdout + proc.stderr
            if (proc.returncode < 0 or any(err in log.lower() for err in INFRA)
                    or (proc.returncode and not log.strip())):
                raise RuntimeError(f'Inspect {command[0]} (exit {proc.returncode}): {log[:300]!r}')
            if proc.returncode:
                return stage+'_fail', log[-1500:].decode(errors='replace')
        match = re.search(rb'Mismatches:\s*(\d+)\s+in\s+(\d+)\s+samples', log)
        if not match:
            return 'bad_output', log[-1500:].decode(errors='replace')
        if not int(match[2]):
            raise RuntimeError('Empty VerilogEval simulation')
        return ('mismatch' if int(match[1]) else 'pass'), match[0].decode()


def evaluate(out, scoring, task, key, code, setup, bench):
    dest = out/'evaluation'/task/key
    dest.mkdir(parents=True, exist_ok=True)
    path = dest/(bench+'.json')
    identity = dict(scoring_sha256=scoring, task=task, design_sha256=key, benchmark=bench)
    if path.exists():
        cached = read(path)
        if (any(cached[k] != v for k, v in identity.items())
                or cached['outcome'] not in STATUSES[bench]):
            raise ValueError(f'Stale verdict in {path}')
        return cached['outcome']
    check_space(out)
    ref, tb, upstream_ref, upstream_tb = setup
    if bench == 'chipmate':
        verdict, detail = chipmate_sim(code.decode(), ref, tb)
    else:
        verdict, detail = upstream_sim(code, upstream_ref, upstream_tb)
    check_space(out)
    if verdict not in STATUSES[bench]:
        raise ValueError(f'Unexpected {bench} verdict {verdict}')
    write_json(path, dict(identity, outcome=verdict, detail=detail))
    return verdict


def score(out, dataset, workers):
    frozen, rows, designs = frozen_designs(out)
    check_space(out)
    jobs = inputs(dataset, rows.keys())
    tools = {}
    for name in ('iverilog', 'vvp'):
        version = subprocess.check_output([name, '-V'], stderr=subprocess.STDOUT)
        tools[name] = dict(sha256=sha(Path(shutil.which(name))),
                           version=version.splitlines()[0].decode())
    scripts = ('plan_review_score.py', 'property_all_vev2.py', 'property_all_score.py',
               'bench_vev2.py', 'data/lock.json')
    seal(out/'scoring.json', dict(frozen_sha256=frozen, tools=tools,
                                  scripts={name: sha(ROOT/name) for name in scripts},
                                  verilogeval_revision=REVISION, dataset_sha256=DATA_SHA))
    scoring = sha(out/'scoring.json')
    results = {}
    with ThreadPoolExecutor(workers) as pool:
        pending = {pool.submit(evaluate, out, scoring, task, key, code, jobs[task], bench):
                   (task, key, bench) for (task, key), code in designs.items() for bench in STATUSES}
        for n, future in enumerate(as_completed(pending), 1):
            results[pending[future]] = future.result()
            if n % 50 == 0 or n == len(pending):
                print(f'Checked {n}/{len(pending)} distinct simulations', flush=True)
    if frozen_designs(out) != (frozen, rows, designs):
        raise ValueError('Frozen run changed while scoring')
    summary = {}
    for bench in STATUSES:
        for label in LABELS:
            column = bench+'_'+label
            for task, row in rows.items():
                key = row[label+'_sha256']
                row[column] = results[task, key, bench] if key else 'no_submission'
            counts = Counter(row[column] for row in rows.values())
            summary[column] = dict(outcomes=dict(counts), pass_rate=counts['pass']/len(rows))

    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=['task', *next(iter(rows.values()))], lineterminator='\n')
    writer.writeheader()
    for task, row in rows.items():
        writer.writerow(dict(task=task, **row))
    data = stream.getvalue().encode()
    report = dict(frozen_sha256=frozen, scoring_sha256=scoring, csv_sha256=digest(data),
                  summary=summary, tasks=rows)
    csv_path = out/'scores.csv'
    if csv_path.exists() and csv_path.read_bytes() != data:
        raise ValueError('Different scores.csv already exists')
    seal(out/'scores.json', report)
    if not csv_path.exists():
        tmp = out/'scores.csv.tmp'
        tmp.write_bytes(data)
        tmp.replace(csv_path)
    print(json.dumps(summary, indent=2))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=DEFAULT)
    parser.add_argument('--dataset', type=Path, required=True,
                        help=f'NVlabs/verilog-eval dataset_spec-to-rtl at {REVISION}')
    parser.add_argument('--workers', type=int, default=12)
    args = parser.parse_args()
    out = args.out.resolve()
    if not 1 <= args.workers <= 64 or out.is_relative_to(ROOT/'results'):
        parser.error('Use a private run directory and 1 to 64 workers')
    os.umask(0o077)
    tmp = tempfile.gettempdir()
    os.environ.update(TMPDIR=tmp, TMP=tmp, TEMP=tmp)
    with (out/'.score.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        score(out, args.dataset.resolve(), args.workers)


if __name__ == '__main__':
    main()
