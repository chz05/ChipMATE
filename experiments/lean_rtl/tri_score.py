"""Score frozen three-agent submissions with the NVlabs VerilogEval V2 black box.

Only the manifest digest, freeze and submitted Verilog enter this process. All
evaluation files stay in a separate directory. Never send results to an agent.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
from pathlib import Path
import re

import dual_score as ve
from mate_sim import prepare_dut

ARMS = ('first', 'vp', 'g_select', 'g_repair', 'g_import', 'g_trace', 'i_select', 'i_repair', 'i_import', 'i_trace')
VERDICTS = {'pass', 'mismatch', 'compile_fail', 'run_fail', 'compile_timeout',
            'run_timeout', 'bad_output'}


def read_file(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Expected regular file: ' + path.name)
    return path.read_bytes()


def inventory(path, names):
    if (path.is_symlink() or not path.is_dir()
            or {p.name for p in path.iterdir()} != set(names)):
        raise ValueError('Unexpected submission directory or inventory: ' + path.name)


def frozen(out):
    raw = read_file(out / 'frozen.json')
    record = json.loads(raw, object_pairs_hook=ve.unique)
    if (not isinstance(record, dict) or set(record) != {'manifest_sha256', 'tasks'}
            or record['manifest_sha256'] != ve.digest(read_file(out / 'manifest.json'))):
        raise ValueError('Invalid freeze or changed manifest')
    tasks = record['tasks']
    if (not isinstance(tasks, dict) or len(tasks) != ve.TASKS
            or any(not re.fullmatch(r'Prob[0-9]{3}_[a-zA-Z0-9_]+', k) for k in tasks)
            or {int(k[4:7]) for k in tasks} != set(range(1, ve.TASKS+1))):
        raise ValueError('Expected all 156 distinct VerilogEval task numbers')
    root = out / 'submissions'
    inventory(root, tasks)
    designs = {}
    for task, row in tasks.items():
        if not isinstance(row, dict) or set(row) != set(ARMS):
            raise ValueError('Incorrect arms for ' + task)
        folder = root / task
        inventory(folder, (a+'.sv' for a in ARMS if row[a] is not None))
        for arm, key in row.items():
            if key is None:
                continue
            data = read_file(folder / (arm+'.sv'))
            if ve.digest(data) != key or not data.strip():
                raise ValueError(f'Invalid RTL digest or empty file for {task}/{arm}')
            code = data.decode()
            if prepare_dut(code, 'TopModule') != code.strip():
                raise ValueError(f'Expected sanitized TopModule for {task}/{arm}')
            designs[task, key] = data
    return ve.digest(raw), tasks, designs


def protocol(freeze, dataset, tasks):
    config = ve.protocol(freeze, dataset, tasks)
    files = ('tri_score.py', 'mate_sim.py', 'isolated.py', 'isolated_exec.c')
    return dict(config, benchmark='NVlabs VerilogEval V2', arms=list(ARMS),
                scripts={f: ve.digest(Path(__file__).with_name(f).read_bytes()) for f in files})


def score(out, dataset, workers=16):
    if not 1 <= workers <= 64:
        raise ValueError('Use 1 to 64 workers')
    out, dataset = out.resolve(), dataset.resolve()
    freeze, tasks, designs = frozen(out)
    dest = out / 'evaluation'
    if dest.is_symlink() or dest.is_relative_to(dataset):
        raise ValueError('Invalid evaluation directory')
    dest.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(dest, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        config = protocol(freeze, dataset, tasks)
        scoring = ve.seal(dest / 'scoring.json', config)
        with ThreadPoolExecutor(workers) as pool:
            jobs = {k: pool.submit(ve.simulate, dataset, k[0], code)
                    for k, code in designs.items()}
            results = {k: job.result() for k, job in jobs.items()}
        if any(status not in VERDICTS or type(changed) is not bool
               for status, changed in results.values()):
            raise ValueError('Unknown simulator result')
        if (frozen(out) != (freeze, tasks, designs) or protocol(freeze, dataset, tasks) != config
                or ve.digest(read_file(dest / 'scoring.json')) != scoring):
            raise ValueError('Frozen submissions or protocol changed during evaluation')
        rows = {task: {a: results[task, key][0] if key is not None else 'no_submission'
                       for a, key in row.items()} for task, row in tasks.items()}
        summary = {}
        for arm in ARMS:
            counts = Counter(row[arm] for row in rows.values())
            summary[arm] = dict(tasks=len(rows), passed=counts['pass'],
                                pass_rate=counts['pass']/len(rows), outcomes=dict(counts))
        report = dict(frozen_sha256=freeze, scoring_sha256=scoring, protocol=config,
                      tasks=rows, summary=summary, simulations=len(results),
                      waveform_compatibility=sorted({k for (k, _), (_, c) in results.items() if c}))
        ve.seal(dest / 'scores.json', report)
        return report
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--dataset', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=16)
    args = parser.parse_args()
    os.umask(0o077)
    result = score(args.out, args.dataset, args.workers)
    print(json.dumps(result['summary'], indent=2))


if __name__ == '__main__':
    main()
