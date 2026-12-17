"""Score frozen CEGIS decisions against the original iterative V+P control."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
from pathlib import Path
import tempfile

import examples_export as archive
import loop_score as score
import select_base as base
from select_base import pair, require


def frozen(root):
    """Check every decision and submitted byte before opening the verdict cache."""
    raw = score.read_file(root/'frozen.json')
    record = json.loads(raw, object_pairs_hook=score.ve.unique)
    manifest = json.loads(score.read_file(root/'manifest.json'), object_pairs_hook=score.ve.unique)
    require(record['manifest'] == manifest, 'Changed generation manifest')
    if 'control' in manifest:
        require(manifest['control'] == pair.sha(base.CONTROL/'sealed.json'), 'Changed control')
    data = pair.public()
    controls = base.verify(data)
    tasks, selected = record['tasks'], record['selected']
    require(selected.keys() == data.keys() == controls.keys() and tasks.keys() <= data.keys()
            and Counter(k.partition('/')[0] for k in data) == score.study.SIZES,
            'Unexpected task inventory')
    new = {}
    for k, control in controls.items():
        original = control['pool'][control['native']]
        if k not in tasks:
            require(original == selected[k], 'Unrecorded change '+k)
            continue
        row = tasks[k]
        require(row['original'] == original and row['selected'] == selected[k],
                'Wrong frozen choice '+k)
        folder = root/'repairs'/k
        require(folder.resolve() == folder, 'Indirect repair path '+k)
        if 'files' in row:
            require(row['files'] == base.fingerprint(folder), 'Changed trajectory '+k)
        if selected[k] is None:
            require(original is None, 'Dropped submission '+k)
            continue
        code = score.read_file(folder/'Selected.sv')
        require(code.strip() and score.ve.digest(code) == selected[k], 'Changed submission '+k)
        if selected[k] != original:
            require(row['reason'] == 'accepted', 'Unaccepted replacement '+k)
            top = score.mate_sim.rtlflow.interface(data[k]['header'])['top']
            text = code.decode()
            require(score.mate_sim.prepare_dut(text, top) == text.strip(), 'Unsafe submission '+k)
            new[k] = code
    return score.ve.digest(raw), data, controls, selected, new


def plan(data, controls, selected, changes):
    old, cache = archive.outcome_table(data)
    rows, jobs = {}, {}
    for k, c in controls.items():
        require(old[k]['pool'] == c['pool'] and old[k]['native'] == c['native'],
                'Different historical baseline '+k)
        original = c['pool'][c['native']]
        baseline = cache[k, original]
        final = cache.get((k, selected[k]))
        require('compiler_crash' not in (baseline, final), 'Ungraded choice '+k)
        if final is None:
            jobs[k] = changes[k]
        rows[k] = dict(baseline=baseline, final=final)
    return rows, jobs


def summarize(rows):
    result = {}
    for suite in (*score.study.SIZES, 'all'):
        group = [r for k, r in rows.items() if suite == 'all' or k.startswith(suite+'/')]
        n = len(group)
        b = sum(r['baseline'] == 'pass' for r in group)
        f = sum(r['final'] == 'pass' for r in group)
        gained = sum(r['baseline'] != 'pass' and r['final'] == 'pass' for r in group)
        lost = sum(r['baseline'] == 'pass' and r['final'] != 'pass' for r in group)
        result[suite] = dict(n=n, baseline=b, final=f, baseline_rate=b/n, final_rate=f/n,
                             gained=gained, lost=lost)
    return result


def run(root, dataset, workers):
    root, dataset = root.resolve(), dataset.resolve()
    dest = root/'evaluation'
    require(1 <= workers <= 64 and root in [score.ROOT/'runs'/s for s in ('cegis','cegis_all')]
            and not dest.is_symlink() and not dest.is_relative_to(dataset), 'Unsafe output')
    snapshot = frozen(root)
    freeze, data, controls, selected, changes = snapshot
    rows, jobs = plan(data, controls, selected, changes)
    dest.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(dest, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        def protocol():
            return dict(benchmark=score.protocol(freeze, dataset, data) if jobs else None,
                        frozen_sha256=freeze, pool=archive.OLD_CSV, new_tasks=sorted(jobs),
                        scripts=base.versions(['cegis_score.py','examples_export.py']))
        config = protocol()
        scoring = score.ve.seal(dest/'scoring.json', config)
        other = {}
        if any(not k.startswith('vev2/') for k in jobs):
            keys = {k for k in data if not k.startswith('vev2/')}
            other, _ = score.study.inputs(False, keys, None)
        def evaluate(k):
            return score.evaluate(dest, dataset, other, scoring, k, selected[k], jobs[k])
        waveforms = []
        with ThreadPoolExecutor(workers) as pool:
            for k, (verdict, waveform) in zip(jobs, pool.map(evaluate, jobs), strict=True):
                rows[k]['final'] = verdict
                if waveform:
                    waveforms.append(k)
        require(frozen(root) == snapshot and protocol() == config and
                pair.sha(dest/'scoring.json') == scoring, 'Inputs changed during grading')
        report = dict(frozen_sha256=freeze, scoring_sha256=scoring, simulations=len(jobs),
                      tasks=rows, summary=summarize(rows), waveform_compatibility=sorted(waveforms))
        score.ve.seal(dest/'scores.json', report)
        print(json.dumps(report['summary'], indent=2))
        return report
    finally:
        os.close(fd)


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--dataset', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=8)
    args = parser.parse_args()
    temp = str(Path(os.environ.get('TMPDIR') or args.out).resolve())
    tempfile.tempdir = temp
    os.environ.update(TMPDIR=temp, TMP=temp, TEMP=temp)
    run(args.out, args.dataset, args.workers)
