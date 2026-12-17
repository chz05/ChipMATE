"""Offline NVlabs VerilogEval V2 scoring of frozen native Verilog.

Only Icarus receives the reference path. No reference bytes, vectors or simulator
logs enter the Python reports. Run this process after generation has closed.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import isolated

ARMS = ('first', 'verified')
TASKS = 156
TIMEOUT = 30
INFRA = re.compile(rb'no space left|disk quota exceeded|cannot allocate memory|out of memory|'
                   rb'opening temporary file|resource temporarily unavailable|permission denied|'
                   rb'error while loading shared libraries|segmentation fault|killed by signal', re.I)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('Duplicate key in freeze')
    return obj


def seal(path, value):
    data = (json.dumps(value, sort_keys=True, indent=2) + '\n').encode()
    if path.is_symlink():
        raise ValueError('Unexpected symlink for ' + path.name)
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError('Changed ' + path.name)
    else:
        with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
            tmp.write(data)
            tmp.flush()
            os.link(tmp.name, path)
    return digest(data)


def frozen(out):
    raw = (out/'frozen.json').read_bytes()
    tasks = json.loads(raw, object_pairs_hook=unique)['tasks']
    if (len(tasks) != TASKS or any(not re.fullmatch(r'Prob[0-9]{3}_[a-zA-Z0-9_]+', k) for k in tasks)
            or {int(k[4:7]) for k in tasks} != set(range(1, TASKS+1))):
        raise ValueError('Expected all 156 distinct VerilogEval task numbers')
    designs = {}
    for task, row in tasks.items():
        if (not isinstance(row['status'], str)
                or (row['status'] == 'proved') != (row['verified'] is not None)):
            raise ValueError('Proof status and submission disagree for ' + task)
        for arm in ARMS:
            p = out/'submissions'/task/(arm+'.sv')
            key = row[arm]
            if p.resolve() != p or (key is None and p.exists()):
                raise ValueError('Unexpected submission path for ' + task)
            if key is None:
                continue
            data = p.read_bytes()
            if not data or digest(data) != key:
                raise ValueError('Changed RTL for ' + task)
            # Apply the same standalone-module guard as at generation. Submit
            # the original bytes, never the result of a rewrite.
            from mate_sim import prepare_dut
            code = data.decode()
            if prepare_dut(code, 'TopModule') != code.strip():
                raise ValueError('Expected sanitized TopModule for ' + task)
            designs[task, key] = data
    return digest(raw), tasks, designs


def sources(dataset, task):
    return dataset/(task+'_ref.sv'), dataset/(task+'_test.sv')


def identity(dataset, tasks):
    """Check filenames and filesystem metadata only. This is not a content hash."""
    expected = {p.name for task in tasks for p in sources(dataset, task)}
    paths = sorted(p for p in dataset.iterdir() if p.name.endswith(('_ref.sv', '_test.sv')))
    if {p.name for p in paths} != expected:
        raise ValueError('Dataset and frozen IDs differ')
    meta = []
    for p in paths:
        if p.is_symlink() or not p.is_file():
            raise ValueError('Expected ordinary simulator input paths')
        st = p.stat()
        meta.append((p.name, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns))
    return digest(json.dumps(meta).encode())


def protocol(freeze, dataset, tasks):
    tools = {}
    for name in ('iverilog', 'vvp'):
        version = subprocess.check_output([name, '-V'], stderr=subprocess.STDOUT)
        tools[name] = dict(version=version.splitlines()[0].decode(),
                           sha256=digest(Path(shutil.which(name)).read_bytes()))
    return dict(frozen_sha256=freeze, script_sha256=digest(Path(__file__).read_bytes()),
                dataset_metadata_sha256=identity(dataset, tasks), tools=tools,
                timeout_seconds=TIMEOUT, waveforms=False)


def run(work, ref, tb):
    """Return a verdict and whether Icarus rejected the tb_mismatch waveform argument."""
    for stage, cmd in (
            ('compile', ['iverilog', '-g2012', '-o', 'sim.vvp', ref, 'design.sv', tb]),
            ('run', ['vvp', '-n', 'sim.vvp', '-none'])):
        try:
            if stage == 'compile':
                env = dict.fromkeys(('HOME', 'TMPDIR', 'TMP', 'TEMP'), str(work))
                env.update(PATH=os.environ['PATH'], LANG='C')
                proc = subprocess.run(cmd, cwd=work, timeout=TIMEOUT, env=env,
                                      stdin=subprocess.DEVNULL, capture_output=True)
            else:
                proc = isolated.run(cmd, cwd=work, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            return stage+'_timeout', False
        output = proc.stdout + proc.stderr
        if proc.returncode < 0 or INFRA.search(output) or (proc.returncode and not output.strip()):
            raise RuntimeError(f'Icarus {stage} infrastructure failure, exit {proc.returncode}')
        if proc.returncode:
            retry = stage == 'compile' and bool(re.search(
                rb'Unable to bind [^\n]*\btb_mismatch\b', output, re.I))
            return stage+'_fail', retry
    matches = re.findall(rb'Mismatches:\s*(\d+)\s+in\s+(\d+)\s+samples\b', output)
    if len(matches) != 1 or int(matches[0][1]) == 0:
        return 'bad_output', False
    return ('mismatch' if int(matches[0][0]) else 'pass'), False


def simulate(dataset, task, data):
    ref, tb = sources(dataset, task)
    with tempfile.TemporaryDirectory(prefix='dual-ve-') as tmp:
        work = Path(tmp)
        (work/'design.sv').write_bytes(data)
        verdict, retry = run(work, ref, tb)
        if retry:
            # Some Icarus versions bind this unused probe during elaboration
            # even with dumping disabled. Never edit a comparison or the source.
            patched, n = re.subn(rb'(\$dumpvars\s*\([^;()]*?,\s*)tb_mismatch\s*,',
                                 rb'\1', tb.read_bytes())
            if n:
                (work/'waveform.sv').write_bytes(patched)
                return run(work, ref, work/'waveform.sv')[0], True
        return verdict, False


def score(out, dataset, workers=12):
    out, dataset = out.resolve(), dataset.resolve()
    freeze, tasks, designs = frozen(out)
    config = protocol(freeze, dataset, tasks)
    scoring = seal(out/'scoring.json', config)
    with ThreadPoolExecutor(workers) as pool:
        jobs = {k: pool.submit(simulate, dataset, k[0], code) for k, code in designs.items()}
        results = {k: job.result() for k, job in jobs.items()}
    if (frozen(out) != (freeze, tasks, designs) or protocol(freeze, dataset, tasks) != config
            or seal(out/'scoring.json', config) != scoring):
        raise ValueError('Frozen evaluation changed during simulation')
    rows = {task: {a: results[task, row[a]][0] if row[a] else 'no_submission'
                   for a in ARMS} for task, row in tasks.items()}
    summary = {}
    for a in ARMS:
        counts = Counter(row[a] for row in rows.values())
        summary[a] = dict(tasks=len(rows), passed=counts['pass'], pass_rate=counts['pass']/len(rows),
                          outcomes=dict(counts))
    report = dict(frozen_sha256=freeze, scoring_sha256=scoring, tasks=rows, summary=summary,
                  simulations=len(results), waveform_compatibility=sorted(
                      {task for (task, _), (_, changed) in results.items() if changed}))
    seal(out/'scores.json', report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--dataset', type=Path, required=True, help='NVlabs dataset_spec-to-rtl')
    parser.add_argument('--workers', type=int, default=12)
    args = parser.parse_args()
    if not 1 <= args.workers <= 64:
        parser.error('Use 1 to 64 workers')
    os.umask(0o077)
    with (args.out/'.score.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        report = score(args.out, args.dataset, args.workers)
    print(json.dumps(report['summary'], indent=2))


if __name__ == '__main__':
    main()
