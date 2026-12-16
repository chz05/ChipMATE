"""Score only new, frozen designs from the extended call budget. Export metadata only."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import batch
import property_all_score as original
from agent_a import ROOT, sha
from property_pilot import seal
from results.property_budget import scores
from results.property_budget.scores import EXTENDED, read, require

BASE = ROOT/'runs/property_all'
OUT = ROOT/'runs/property_budget'
PUBLIC = ROOT/'results/property_budget'
CONTROL = ROOT/'results/property_all'
LABELS = ('first', 'selected')


def freezes(out):
    """Require all extended selections before reading baseline verdicts or benchmark records."""
    manifests, rows, hashes = {}, {}, {}
    for model in EXTENDED:
        root = out/model
        run = read(root/'manifest.json')
        frozen = read(root/'frozen.json')
        hashes[model] = {k: sha(root/(k+'.json')) for k in ('manifest', 'frozen')}
        require(run['model'] == model and run['script_sha256'] == sha(ROOT/'property_budget.py')
                and frozen['manifest_sha256'] == hashes[model]['manifest'], f'Changed freeze for {model}')
        manifests[model] = run
        rows[model] = frozen['tasks']
    return manifests, rows, hashes


def baseline(base):
    # The original exporter rechecks every response, selection, RTL and stored verdict
    # against its exact published bytes. Reuse it without importing its script-local modules.
    inputs, frozen, _, _ = original.frozen_designs(base)
    subprocess.run([sys.executable, '-BS', str(CONTROL/'export.py'), '--out', str(base), '--check'],
                   stdout=subprocess.DEVNULL, check=True)
    settings = original.environment()
    require(read(base/'scoring.json') == dict(frozen_sha256=frozen, **settings),
            'Changed scoring environment')
    records = read(CONTROL/'tasks.json')
    public = read(CONTROL/'manifest.json')
    require(public['tasks_sha256'] == sha(CONTROL/'tasks.json'), 'Changed baseline archive')
    return inputs, frozen, settings, records, public


def clean_calls(folder, calls, model, expected):
    """Validate private files and project each reply onto bounded fields only."""
    cached = {p.parent.name for p in folder.glob('*/response.json')}
    require(cached == {str(c['seed']) for c in calls}, f'Wrong set of responses in {folder}')
    result = []
    for c in calls:
        seed = c['seed']
        require(type(seed) is int and 0 <= seed < 20, 'Invalid seed')
        path = folder/str(seed)
        require(sha(path/'prompt.txt') == c['prompt'] and sha(path/'response.json') == c['answer'],
                f'Changed extra prompt or response at {path}')
        ans = read(path/'response.json')
        require(ans['seed'] == seed and ans['model'] == EXTENDED[model] and ans['temperature'] == 1.0
                and ans['usage']['completion_tokens'] == c['tokens']
                and ans['usage']['prompt_tokens'] == c['prompt_tokens'] and ans['finish'] == c['finish'],
                f'Wrong response metadata at {path}')
        item = {k: c[k] for k in ('seed', 'tokens', 'prompt_tokens', 'finish', 'stage')}
        if item['stage'] == 'keep':
            require(ans['content'].strip() == 'KEEP', f'Incorrect early stop at {path}')
        if item['stage'] == 'rtl':
            require(sha(path/'Design.sv') == c['design'], f'Changed extra RTL at {path}')
            item.update(check=c['check'], mismatches=c['mismatches'])
            if expected:
                check = read(path/'check.json')
                require(check['status'] == c['check'], f'Changed Lean check at {path}')
                if check['status'] != 'unknown':
                    errors = sum(ys[-1] != y for ys, y in zip(check['actual'], expected, strict=True))
                    require(errors == c['mismatches'], f'Changed Lean observations at {path}')
        result.append(item)
    return result


def prepare(out, base):
    manifests, rows, hashes = freezes(out)
    inputs, controls, settings, records, public = baseline(base)
    reference = scores.index(records, scores.MODELS, inputs)
    protocol = public['protocol']
    jobs, exported = {}, []
    for model, run in manifests.items():
        require(run['base_sha256'] == controls[model] and run['checkpoint'] == protocol['models'][model]
                and run['params'] == protocol['params'] and run['temperature'] == protocol['temperature']
                and run['build'] == list(scores.BUILDS) and run['repair'] == list(scores.REPAIRS)
                and run['limit'] == scores.LIMIT and rows[model].keys() == inputs.keys(),
                f'Inconsistent model, settings or task set: {model}')
        old = read(base/model/'frozen.json')['tasks']
        for key in sorted(inputs):
            path = out/model/key
            r, prior = rows[model][key], reference[model, key]
            require(read(path/'choice.json') == r, f'Changed choice at {path}')
            expected = [y for c in old[key]['claims']['cases'] for y in c['expected'] if y is not None]
            require(len(expected) == prior['assertions'], f'Changed assertion count at {path}')
            extra = clean_calls(path/'extra', r['extra'], model, expected)
            item = dict(model=model, task=key, extra=extra, first=r['first'], verified=r['verified'],
                        selected=r['selected'], verdicts={})
            for label in LABELS:
                seed = item[label]
                if seed == prior[label]:
                    item['verdicts'][label] = prior['verdicts'][label]
                else:
                    # Only for structural validation. Every new verdict is replaced below.
                    item['verdicts'][label] = 'mismatch'
            scores.validate_extension(prior, item)
            for label in LABELS:
                seed = item[label]
                if seed != prior[label]:
                    code = (path/'extra'/str(seed)/'Design.sv').read_bytes()
                    digest = next(c['design'] for c in r['extra'] if c['seed'] == seed)
                    require(batch.digest(code) == digest, f'Changed selected design at {path}')
                    jobs[model, key, seed] = code.decode('utf-8')
                    del item['verdicts'][label]
            exported.append(item)
    meta = dict(frozen_sha256={m: h['frozen'] for m, h in hashes.items()},
                baseline_tasks_sha256=public['tasks_sha256'], baseline_scoring_sha256=sha(base/'scoring.json'),
                **settings)
    return inputs, records, exported, jobs, meta, hashes


def evaluate(out, inputs, jobs, scoring_hash, workers, check):
    if not jobs:
        return {}
    if check:
        for model, key, seed in jobs:
            require((out/model/'evaluation'/key/str(seed)/'verdict.json').is_file(), 'Missing cached verdict')
    tasks = {} if check else {s+'/'+t['id']: (t, fn) for group in batch.collect().values()
                              for s, t, _, _, fn in group}
    if not check:
        require({k: dict(question=t['question'], header=t['header']) for k, (t, _) in tasks.items()} == inputs,
                'Different benchmark inputs')
    outcomes = {}
    with ThreadPoolExecutor(workers) as pool:
        futures = {}
        for job in sorted(jobs, key=lambda j: not j[1].startswith('cvdp/')):
            model, key, seed = job
            dest = out/model/'evaluation'/key/str(seed)
            task, fn = (dict(id=key.split('/')[1]), None) if check else tasks[key]
            futures[pool.submit(original.evaluate, dest, task, fn, jobs[job], scoring_hash)] = job
        for n, f in enumerate(as_completed(futures), 1):
            outcomes[futures[f]] = f.result()
            if n % 25 == 0 or n == len(jobs):
                print(f'Checked {n}/{len(jobs)} new designs', flush=True)
    return outcomes


def score(out, base, workers, check=False):
    inputs, records, exported, jobs, settings, hashes = prepare(out, base)
    scoring = out/'scoring.json'
    if check:
        require(read(scoring) == settings, 'Different scoring configuration')
    else:
        seal(scoring, settings)
    scoring_hash = sha(scoring)
    outcomes = evaluate(out, inputs, jobs, scoring_hash, workers, check)
    for item in exported:
        for label in LABELS:
            if label not in item['verdicts']:
                item['verdicts'][label] = outcomes[item['model'], item['task'], item[label]]
    scores.compute(records, exported)
    for model in EXTENDED:
        tasks = {r['task']: r['verdicts'] for r in exported if r['model'] == model}
        path = out/model/'scores.json'
        value = dict(frozen_sha256=hashes[model]['frozen'], scoring_sha256=scoring_hash, tasks=tasks)
        if check:
            require(read(path) == value, f'Changed results for {model}')
        else:
            seal(path, value)
        hashes[model]['scores'] = sha(path)
    content = '[\n' + ',\n'.join(json.dumps(r, separators=(',', ':')) for r in exported) + '\n]\n'
    scripts = ('property_budget.py', 'property_budget_score.py', 'property_all_score.py',
               'results/property_budget/scores.py')
    manifest = dict(hashes=hashes, tasks_sha256=batch.digest(content.encode()),
                    baseline_tasks_sha256=settings['baseline_tasks_sha256'],
                    baseline_manifest_sha256=sha(CONTROL/'manifest.json'), scoring_sha256=scoring_hash,
                    scripts={k: sha(ROOT/k) for k in scripts})
    files = {'tasks.json': content, 'manifest.json': json.dumps(manifest, indent=2)+'\n'}
    for name, text in files.items():
        target = PUBLIC/name
        if check or target.exists():
            require(target.read_bytes() == text.encode(), f'Changed archive at {target}')
    if not check:
        for name, text in files.items():
            if not (PUBLIC/name).exists():
                with (PUBLIC/name).open('x', encoding='utf-8') as f:
                    f.write(text)
    print(f'Validated {len(exported)} extensions, {len(jobs)} distinct new designs')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--base', type=Path, default=BASE)
    p.add_argument('--out', type=Path, default=OUT)
    p.add_argument('--check', action='store_true', help='Verify the saved run and archive without simulation')
    p.add_argument('--workers', type=int, default=32)
    args = p.parse_args()
    out, base = args.out.resolve(), args.base.resolve()
    if not 1 <= args.workers <= 64 or out.is_relative_to(ROOT/'results') or out == base:
        p.error('Use separate private run directories and 1 to 64 workers')
    os.umask(0o077)
    tmp = tempfile.gettempdir()
    os.environ.update(TMP=tmp, TEMP=tmp, TMPDIR=tmp)
    with (out/'.score.lock').open('a') as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        score(out, base, args.workers, args.check)


if __name__ == '__main__':
    main()
