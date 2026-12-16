"""Offline functional evaluation of the three remaining paired proof suites."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile

from agent_a import ARCHIVE, ROOT, sha
from batch import digest, write_json
import study_summary

ARMS = ('historical', 'control', 'proof')
SIZES = {'rtllm': 33, 'chipbench': 30, 'cvdp': 78}
HISTORY = ROOT/'runs/paired_agents/lean'
PUBLISHED = ROOT/'results/agent_study/tasks.csv'


def unique(pairs):
    obj = {}
    for name, value in pairs:
        if name in obj:
            raise ValueError(f'Duplicate JSON key {name}')
        obj[name] = value
    return obj


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def seal(path, data):
    if path.exists():
        if read(path) != data:
            raise ValueError(f'Existing {path.name} differs')
    else:
        write_json(path, data)


def frozen_designs(out):
    """Reject incomplete or changed runs before importing scorers or opening previous grades."""
    out = out.resolve()
    raw = (out/'frozen.json').read_bytes()
    frozen = json.loads(raw, object_pairs_hook=unique)
    manifest = (out/'manifest.json').read_bytes()
    ids = json.loads(manifest, object_pairs_hook=unique)['ids']
    names = read(ARCHIVE/'manifest.json')['prompts']
    expected = {s+'/'+name for s in SIZES for name in names[s]}
    if (any(len(names[s]) != n for s, n in SIZES.items()) or not isinstance(ids, list)
            or len(ids) != sum(SIZES.values()) or set(ids) != expected
            or frozen['tasks'].keys() != expected or frozen['manifest_sha256'] != digest(manifest)):
        raise ValueError('Incomplete freeze, unexpected task IDs or changed manifest')
    designs = {}
    for key, arms in sorted(frozen['tasks'].items()):
        if not re.fullmatch(r'\w+/[\w-]+', key) or set(arms) != set(ARMS[1:]):
            raise ValueError(f'Unexpected arm list or task {key}')
        for arm, expected_sha in arms.items():
            path = out/key/(arm+'.sv')
            code = None
            if expected_sha is None:
                if os.path.lexists(path):
                    raise ValueError(f'Unexpected unselected RTL at {path}')
            else:
                if path.resolve() != path or not path.is_file():
                    raise ValueError(f'Missing or indirect design at {path}')
                code = path.read_bytes()
                if not code.strip() or digest(code) != expected_sha:
                    raise ValueError(f'Empty or changed design at {path}')
            designs[key, arm] = code
    return digest(raw), tuple(sorted(expected)), designs


def historical(keys):
    """Validate all 297 prior submissions, private grade files and public verdicts."""
    import study_score

    frozen, rows, codes = study_score.frozen_designs(HISTORY, single=True)
    manifest = read(HISTORY/'manifest.json')
    if (manifest['arm'] != 'lean' or manifest['roles'] != dict(verilog='Q', python='Q', lean='L')
            or manifest['checkpoints'] != {k: study_summary.CHECKPOINTS[k] for k in 'QL'}
            or not set(keys) <= rows.keys()):
        raise ValueError('Unexpected historical generation settings')
    chip, nv = study_summary.scored(HISTORY, rows.keys())
    archive = read(HISTORY/'scores.json')
    if archive['frozen_sha256'] != frozen:
        raise ValueError('Changed historical freeze')
    with PUBLISHED.open(newline='') as stream:
        published = list(csv.DictReader(stream))
    if len(published) != len(rows) or {r['task'] for r in published} != rows.keys():
        raise ValueError('Incorrect public task set')
    for record in published:
        key = record['task']
        if (archive['tasks'][key]['design_sha256'] != rows[key]['design_sha256']
                or record['lean'] != chip[key] or record['lean_nvlabs'] != nv.get(key, '')):
            raise ValueError(f'Different archived submissions or verdicts at {key}')

    # A change in tools or scoring scripts requires a fresh simulation, even for
    # byte-identical submissions. Corrupt archives above are always rejected.
    old = read(HISTORY/'scoring.json')
    current = study_score.protocol(frozen, single=True, dataset=True)
    changed = sorted(k for k in old.keys() | current.keys()
                     if k not in old or k not in current or old[k] != current[k])
    meta = dict(frozen_sha256=frozen, scores_sha256=sha(HISTORY/'scores.json'),
                published_sha256=sha(PUBLISHED), protocol_changes=changed,
                reuse_verdicts=(old == current))
    return meta, {k: chip[k] for k in keys}, {(k, 'historical'): codes.get(k) for k in keys}


def protocol(frozen, history):
    import study_score

    cfg = study_score.protocol(frozen, single=False, dataset=None)
    cfg['history'] = history
    for name in ('proof_more_score.py', 'study_summary.py', 'mate_sim.py', 'rtlflow.py'):
        cfg['scripts'][name] = sha(ROOT/name)
    return cfg


def inputs(keys, out):
    import study_score

    tasks, _ = study_score.inputs(False, set(keys), None)
    data = {k: dict(question=t['question'], header=t['header']) for k, (t, _) in tasks.items()}
    if digest(json.dumps(data, sort_keys=True).encode()) != read(out/'manifest.json')['public_sha256']:
        raise ValueError('Benchmark inputs differ from generation')
    return tasks


def simulate(out, tasks, designs, reuse, scoring_hash, workers):
    from mate_sim import prepare_dut
    from property_all_score import evaluate
    from rtlflow import interface

    jobs, outcomes = {}, {}
    for (key, arm), code in designs.items():
        if code is None:
            continue
        identity = key, digest(code)
        if arm == 'historical' and reuse:
            outcomes[identity] = reuse[key]
        else:
            jobs[identity] = code
    ordered = sorted(jobs.keys() - outcomes.keys(), key=lambda x: (not x[0].startswith('cvdp/'), x))
    print(f'{len(ordered)} distinct simulations, {len(outcomes)} archived submissions', flush=True)

    def run(key, hashed):
        task, fn = tasks[key]
        design = jobs[key, hashed].decode()
        top = interface(task['header'])['top']
        if prepare_dut(design, top) != design.strip():
            raise ValueError(f'Unexpected unfiltered RTL at {key}')
        # Bind the cache to the full suite/task ID, while the unmodified
        # benchmark still receives its original task and local ID.
        def grade(_, text, folder):
            return fn(task, text, folder)

        dest = out/'evaluation'/key/hashed
        return evaluate(dest, {'id': key}, grade, design, scoring_hash)

    with ThreadPoolExecutor(workers) as pool:
        pending = {pool.submit(run, *job): job for job in ordered}
        for count, future in enumerate(as_completed(pending), 1):
            try:
                outcomes[pending[future]] = future.result()
            except Exception:
                for other in pending:
                    other.cancel()
                print('Scoring interrupted at', pending[future], flush=True)
                raise
            if count % 20 == 0 or count == len(ordered):
                print(f'Scored {count}/{len(ordered)}', flush=True)
    return outcomes


def score(out, workers=32):
    frozen, keys, new = frozen_designs(out)
    from proof_score import aggregate
    from property_all_score import check_space

    check_space(out)
    history, expected, old = historical(keys)
    cfg = protocol(frozen, history)
    tasks = inputs(keys, out)
    seal(out/'scoring.json', cfg)
    scoring = sha(out/'scoring.json')
    designs = old | new
    reuse = expected if history['reuse_verdicts'] else {}
    outcomes = simulate(out, tasks, designs, reuse, scoring, workers)
    rows = {k: {} for k in keys}
    for key in keys:
        for arm in ARMS:
            code = designs[key, arm]
            hashed = digest(code) if code else None
            status = outcomes[key, hashed] if hashed else 'no_submission'
            rows[key][arm] = dict(chipmate=status, design_sha256=hashed)
    if (frozen_designs(out) != (frozen, keys, new) or historical(keys) != (history, expected, old)
            or protocol(frozen, history) != cfg or sha(out/'scoring.json') != scoring):
        raise ValueError('Inputs changed during scoring')
    inputs(keys, out)  # Re-check data locks after the last testbench finishes.
    groups = {s: {k: rows[k] for k in keys if k.startswith(s+'/')} for s in SIZES}
    groups['combined'] = rows
    summary = {s: {a: aggregate(group, a, 'chipmate') for a in ARMS} for s, group in groups.items()}
    result = dict(frozen_sha256=frozen, scoring_sha256=scoring, summary={'chipmate': summary}, tasks=rows)
    seal(out/'scores.json', result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT/'runs/proof_more')
    parser.add_argument('--workers', type=int, default=32)
    args = parser.parse_args()
    out = args.out.resolve()
    if not 1 <= args.workers <= 64 or out.is_relative_to(ROOT/'results'):
        parser.error('Use a private run directory and 1 to 64 workers')
    os.umask(0o077)
    temp = str(Path(os.environ.get('TMPDIR') or out).resolve())
    tempfile.tempdir = temp
    os.environ.update(TMPDIR=temp, TMP=temp, TEMP=temp)
    with (out/'.score.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        report = score(out, args.workers)
    print(json.dumps(report['summary'], indent=2))


if __name__ == '__main__':
    main()
