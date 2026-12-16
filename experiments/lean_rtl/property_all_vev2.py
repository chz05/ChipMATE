"""Independently repeat VerilogEval simulations with visible Icarus errors after scoring."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import subprocess
import tempfile

from property_all import DEFAULT, agent_a, read, sha
from property_all_score import INFRA


def simulate(design, ref, tb):
    def rename(code, name):
        return re.sub(r'\bmodule\s+\w+', 'module '+name, code, count=1)
    with tempfile.TemporaryDirectory(prefix='check-vev2-') as tmp:
        work = Path(tmp)
        (work/'dut.sv').write_text(rename(design, 'DUTModule'))
        (work/'ref.sv').write_text(rename(ref, 'RefModule'))
        (work/'tb.sv').write_text(tb)
        for step, cmd in enumerate((['iverilog', '-g2012', '-o', 's.vvp', '-s', 'tb',
                                     'dut.sv', 'ref.sv', 'tb.sv'], ['vvp', 's.vvp'])):
            try:
                run = subprocess.run(cmd, cwd=work, capture_output=True, timeout=30)
            except subprocess.TimeoutExpired:
                return 'timeout', 'wall clock timeout'
            log = run.stdout + run.stderr
            if run.returncode < 0 or any(error in log.lower() for error in INFRA) or (run.returncode and (step or not log.strip())):
                raise RuntimeError(f'Inspect {cmd[0]} (exit {run.returncode}): {log[:300]!r}')
            if run.returncode:
                return 'compile_fail', log.decode(errors='replace')[:400]
        counts = re.findall(rb'Mismatches:\s*(\d+)\s+in\s+(\d+) samples', run.stdout)
        if len(counts) != 1 or counts[0][1] != b'200':
            raise ValueError(f'Incomplete stimulus run: {run.stdout[:300]!r}')
        passed = int(counts[0][0]) == 0
        if passed != (b'STRICT_PASS' in run.stdout):
            raise ValueError('Inconsistent VEv2 simulation output')
        return ('pass' if passed else 'mismatch'), ''


def audit(out, workers):
    jobs = {}
    for model in agent_a.MODELS:
        root = out/model
        results = read(root/'scores.json')
        if sha(root/'frozen.json') != results['frozen_sha256']:
            raise ValueError('Selection changed')
        tasks = read(root/'frozen.json')['tasks']
        for task, row in tasks.items():
            if not task.startswith('vev2/'):
                continue
            for label, seed in [('first', row['trace']['first']), ('selected', row['selected'])]:
                expected = results['tasks'][task][label]
                if seed is None:
                    if expected != 'no_submission':
                        raise ValueError('Missing submission')
                    continue
                jobs[model, task, seed] = expected

    def check(job):
        model, task, seed = job
        dest = out/model/'evaluation'/task/str(seed)
        sv = out/model/task/'structured'/str(seed)/'Design.sv'
        if sha(sv) != read(dest/'verdict.json')['design_sha256']:
            raise ValueError(f'Changed circuit for {job}')
        verdict, detail = simulate(sv.read_text(), (dest/'RefModule.sv').read_text(),
                                   (dest/'chipmate_tb.sv').read_text())
        if verdict != jobs[job]:
            raise ValueError(f'Disagreement at {job}: {verdict} vs {jobs[job]} {detail}')
        if detail:
            print(job, detail, flush=True)
        return verdict

    with ThreadPoolExecutor(workers) as pool:
        print('Reproduced', len(jobs), 'designs', Counter(pool.map(check, jobs)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=DEFAULT)
    parser.add_argument('--workers', type=int, default=12)
    args = parser.parse_args()
    os.umask(0o077)
    audit(args.out.resolve(), args.workers)
