"""Offline paired scoring for the VerilogEval proof-feedback pilot."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from agent_a import ARCHIVE, ROOT, sha
from batch import digest
from mate_sim import prepare_dut
import plan_review_score as ve
from property_all_score import check_space
from property_pilot import seal
import study_score
import study_summary

HISTORY = ROOT/'runs/paired_agents/lean'
ARMS = ('historical', 'control', 'proof')
SIZE = 24


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'Duplicate JSON key {key}')
        result[key] = value
    return result


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def frozen_designs(out):
    """Check both new arms in full before any historical scores or test data are read."""
    raw = (out/'frozen.json').read_bytes()
    freeze = json.loads(raw, object_pairs_hook=unique)
    manifest = (out/'manifest.json').read_bytes()
    ids = json.loads(manifest, object_pairs_hook=unique)['ids']
    names = read(ARCHIVE/'manifest.json')['prompts']['vev2']
    if (not isinstance(ids, list) or len(ids) != SIZE or len(set(ids)) != SIZE
            or len(names) != 156 or any(not re.fullmatch(r'vev2/Prob\d{3}_\w+', key)
                                      or key[5:] not in names for key in ids)
            or freeze['manifest_sha256'] != digest(manifest)
            or freeze['tasks'].keys() != set(ids)):
        raise ValueError('Missing, duplicate or unexpected tasks, or changed manifest')
    designs = {}
    for key, arms in sorted(freeze['tasks'].items()):
        if set(arms) != set(ARMS[1:]):
            raise ValueError(f'Invalid arm list for {key}')
        for arm, expected in arms.items():
            path = out/key/(arm+'.sv')
            if expected is None:
                if os.path.lexists(path):
                    raise ValueError(f'Unexpected unselected RTL at {path}')
                designs[key, arm] = None
            else:
                if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(out):
                    raise ValueError(f'Missing or indirect RTL at {path}')
                designs[key, arm] = study_score.checked_design(path, expected)
    return digest(raw), tuple(sorted(ids)), designs


def historical(keys):
    """Verify the previous Lean workflow's raw RTL and both independently archived grades."""
    frozen, rows, codes = study_score.frozen_designs(HISTORY, single=True)
    archive = read(HISTORY/'scores.json')
    if (read(HISTORY/'manifest.json')['arm'] != 'lean' or archive['frozen_sha256'] != frozen
            or not set(keys) <= rows.keys()):
        raise ValueError('Historical freeze does not match requested tasks')
    chip, nv = study_summary.scored(HISTORY, rows.keys())
    expected = {}
    for key in keys:
        if archive['tasks'][key]['design_sha256'] != rows[key]['design_sha256']:
            raise ValueError(f'Historical design disagrees with archived grade at {key}')
        expected[key] = dict(chipmate=chip[key], verilogeval=nv[key],
                             design_sha256=rows[key]['design_sha256'])
    return sha(HISTORY/'scores.json'), expected, {(key, 'historical'): codes.get(key) for key in keys}


def protocol(frozen, history):
    tools = {}
    for name in ('iverilog', 'vvp'):
        version = subprocess.check_output([name, '-V'], stderr=subprocess.STDOUT)
        tools[name] = dict(sha256=sha(Path(shutil.which(name))),
                           version=version.splitlines()[0].decode())
    scripts = ('proof_score.py', 'plan_review_score.py', 'property_all_vev2.py',
               'property_all_score.py', 'study_score.py', 'study_summary.py',
               'mate_sim.py', 'bench_vev2.py', 'data/lock.json')
    return dict(frozen_sha256=frozen, historical_scores_sha256=history,
                tools=tools, scripts={name: sha(ROOT/name) for name in scripts},
                upstream_revision=ve.REVISION, upstream_sha256=ve.DATA_SHA)


def simulate(out, code, setup):
    if code is None:
        return dict(chipmate='no_submission', verilogeval='no_submission', design_sha256=None)
    check_space(out)
    ref, tb, upstream_ref, upstream_tb = setup
    text = code.decode()
    # The same RTL guard used at generation must hold before the offline compiler runs.
    # Syntax errors in admissible modules are classified by the original two scorers.
    if prepare_dut(text, 'TopModule') != text.strip():
        raise ValueError('Expected a cleaned standalone TopModule')
    chip, chip_log = ve.chipmate_sim(text, ref, tb)
    nv, nv_log = ve.upstream_sim(code, upstream_ref, upstream_tb)
    check_space(out)
    for name, verdict, log in [('chipmate', chip, chip_log), ('verilogeval', nv, nv_log)]:
        if (verdict not in ve.STATUSES[name] or
                (verdict == 'compile_fail' and not log.strip()) or
                re.search(r'error while loading shared libraries|cannot execute|command not found|'
                          r'segmentation fault|killed by signal', log, re.I)):
            raise RuntimeError(f'Inspect simulator startup for {name}: {verdict}, {log[:200]!r}')
    return dict(chipmate=chip, verilogeval=nv, design_sha256=digest(code))


def aggregate(rows, arm, bench):
    counts = Counter(row[arm][bench] for row in rows.values())
    return dict(tasks=len(rows), outcomes=dict(counts), passed=counts['pass'],
                pass_rate=counts['pass']/len(rows))


def score(out, dataset, workers):
    frozen, keys, new = frozen_designs(out)
    hist_hash, expected, old = historical(keys)
    check_space(out)
    cfg = protocol(frozen, hist_hash)
    seal(out/'scoring.json', cfg)
    names = read(ARCHIVE/'manifest.json')['prompts']['vev2']
    # The underlying routine checks the full 156-task corpus and its NVlabs digest.
    jobs = ve.inputs(dataset, names.keys())
    rows = {key: {} for key in keys}
    with ThreadPoolExecutor(workers) as pool:
        # Deliberately re-run identical RTL in different arms rather than reuse verdicts.
        pending = {pool.submit(simulate, out, code, jobs[key[5:]]): (key, arm)
                   for (key, arm), code in (old | new).items()}
        for f in as_completed(pending):
            key, arm = pending[f]
            try:
                rows[key][arm] = f.result()
            except Exception as exc:
                raise RuntimeError(f'Error during {key}/{arm} simulation') from exc
    for key, row in rows.items():
        if row['historical'] != expected[key]:
            raise ValueError(f'Historical replay differs for {key}: {row["historical"]} vs {expected[key]}')
        seen = {}
        for arm in ARMS:
            result = row[arm]
            if seen.setdefault(result['design_sha256'], result) != result:
                raise ValueError(f'Identical submissions have different grades at {key}')
        rows[key] = {arm: row[arm] for arm in ARMS}
    if (frozen_designs(out) != (frozen, keys, new)
            or historical(keys) != (hist_hash, expected, old)
            or read(out/'scoring.json') != cfg or protocol(frozen, hist_hash) != cfg):
        raise ValueError('Inputs changed during scoring')
    summary = {bench: {arm: aggregate(rows, arm, bench) for arm in ARMS}
               for bench in ve.STATUSES}
    report = dict(frozen_sha256=frozen, scoring_sha256=sha(out/'scoring.json'),
                  summary=summary, tasks=rows)
    if (out/'scores.json').exists() and read(out/'scores.json') != report:
        raise ValueError('Different existing scores.json')
    seal(out/'scores.json', report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT/'runs/proof_pilot')
    parser.add_argument('--dataset', type=Path, required=True,
                        help=f'NVlabs dataset_spec-to-rtl at {ve.REVISION}')
    parser.add_argument('--workers', type=int, default=12)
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
        report = score(out, args.dataset.resolve(), args.workers)
    print(json.dumps(report['summary'], indent=2))


if __name__ == '__main__':
    main()
