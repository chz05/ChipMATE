"""Validate the four private runs and publish only protocol, digests, and per-task metadata."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

import scores
from scores import HERE, MODELS, read, require

ROOT = HERE.parents[1]
DEFAULT = ROOT / 'runs/property_all'


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def calls(folder, records, model):
    """Do not copy error messages, prompts, responses, or any free-form output."""
    cached = {p.parent.name for p in folder.glob('*/response.json')}
    require(cached == {str(r['seed']) for r in records}, f'Unexpected response set at {folder}')
    clean = []
    for record in records:
        seed = record['seed']
        require(type(seed) is int and 0 <= seed < scores.LIMIT, 'Invalid seed')
        path = folder/str(seed)
        require(sha(path/'prompt.txt') == record['prompt'] and sha(path/'response.json') == record['answer'],
                f'Changed prompt or reply at {path}')
        ans = read(path/'response.json')
        require(ans['model'] == MODELS[model] and ans['temperature'] == 1.0 and ans['seed'] == seed and
                ans['finish'] == record['finish'] and ans['usage']['completion_tokens'] == record['tokens']
                and ans['usage']['prompt_tokens'] == record['prompt_tokens'], f'Wrong request at {path}')
        item = {k: record[k] for k in ('seed', 'tokens', 'prompt_tokens', 'finish')}
        if seed in (7, 8):
            item['valid'] = 'error' not in record
        if seed < 7:
            item['stage'] = record['stage']
            if item['stage'] == 'keep':
                require(ans['content'].strip() == 'KEEP', f'Unexpected early stop at {path}')
            if item['stage'] == 'rtl':
                require(sha(path/'Design.sv') == record['design'], f'Changed RTL at {path}')
                item.update(check=record['check'], mismatches=record['mismatches'])
        clean.append(item)
    return clean


def record(root, key, model, frozen, verdicts, scoring_hash):
    folder = root/key
    trace, claims, spec = frozen['trace'], frozen['claims'], frozen['contract']
    require(read(folder/'choice.json') == frozen and read(folder/'properties/claims.json') == claims
            and read(folder/'structure/contract.json') == spec, f'Changed choice at {folder}')
    rewrite, = calls(folder/'structure', spec['calls'], model)
    expected = [y for case in claims['cases'] for y in case['expected'] if y is not None]
    row = dict(model=model, task=key, rewrite=rewrite, rewritten=bool(spec['text']),
               claims=calls(folder/'properties', claims['calls'], model), assertions=len(expected),
               design=calls(folder/'structured', trace['calls'], model), first=trace['first'],
               verified=trace['verified'], selected=frozen['selected'], verdicts=verdicts)
    scores.validate(row)
    for c in trace['calls']:
        if c['stage'] != 'rtl':
            continue
        seed = c['seed']
        if expected:
            check = read(folder/'structured'/str(seed)/'check.json')
            require(check['status'] == c['check'], f'Changed Lean result at {folder}')
            if c['check'] != 'unknown':
                # One combinational point or held clocked prefix per target.
                errors = sum(ys[-1] != y for ys, y in zip(check['actual'], expected, strict=True))
                require(errors == c['mismatches'], f'Changed observations at {folder}')
        for label in ('first', 'selected'):
            if seed == row[label]:
                result = read(root/'evaluation'/key/str(seed)/'verdict.json')
                require(result['task_id'] == key.split('/')[1] and result['outcome'] == verdicts[label]
                        and result['design_sha256'] == c['design']
                        and result['scoring_sha256'] == scoring_hash, f'Incorrect score at {folder}')
    return row


def export(out):
    ids, protocol = scores.baseline()
    inputs = read(out/'inputs.json')
    require(inputs.keys() == ids and all(set(v) == {'question', 'header'} for v in inputs.values()),
            'Unexpected public inputs')
    scoring = read(out/'scoring.json')
    require(scoring['frozen_sha256'].keys() == MODELS.keys(), 'Missing frozen runs')
    meta = dict(protocol=protocol, inputs_sha256=sha(out/'inputs.json'), scoring_sha256=sha(out/'scoring.json'),
                hashes={}, scripts={}, tools={k: scoring['tools'][k] for k in ('iverilog', 'vvp')})
    records = []
    for model in MODELS:
        root = out/model
        run, frozen, results = (read(root/name) for name in ('manifest.json', 'frozen.json', 'scores.json'))
        hashes = {k: sha(root/(k+'.json')) for k in ('manifest', 'frozen', 'scores')}
        require(hashes['manifest'] == frozen['manifest_sha256'] and
                hashes['frozen'] == results['frozen_sha256'] == scoring['frozen_sha256'][model],
                f'Inconsistent hashes for {model}')
        require(run['inputs_sha256'] == meta['inputs_sha256'] and run['model'] == model and
                run['checkpoint'] == protocol['models'][model] and
                run['public_baseline_sha256'] == protocol['baseline_sha256'] and
                run['iverilog_sha256'] == meta['tools']['iverilog'] and
                all(run[k] == protocol[k] for k in ('params', 'temperature', 'compiler', 'chipbench_revision',
                                                    'structure_seed', 'design_seeds', 'repair_seeds',
                                                    'property_seeds', 'selection', 'timing')),
                f'Protocol mismatch for {model}')
        require(frozen['tasks'].keys() == results['tasks'].keys() == ids, f'Task mismatch for {model}')
        scripts = {k+'.py': v for k, v in run['scripts'].items()}
        require(not meta['scripts'] or scripts == meta['scripts'], 'Inconsistent runner scripts')
        meta['hashes'][model] = hashes
        meta['scripts'] = scripts
        for key in sorted(ids):
            records.append(record(root, key, model, frozen['tasks'][key], results['tasks'][key], meta['scoring_sha256']))
    for name, value in scoring['scripts'].items():
        require(meta['scripts'].get(name, value) == value, f'Script changed before scoring: {name}')
        meta['scripts'][name] = value
    for name, value in meta['scripts'].items():
        require(re.fullmatch(r'[a-z_0-9]+\.py|data/lock\.json', name) and value == sha(ROOT/name),
                f'Changed script or benchmark lock: {name}')
    # Use one line per task so a change is easy to inspect.
    text = '[\n' + ',\n'.join(json.dumps(r, separators=(',', ':')) for r in records) + '\n]\n'
    meta['tasks_sha256'] = sha256(text.encode()).hexdigest()
    summary = scores.compute(records, meta)
    return {'tasks.json': text, 'manifest.json': json.dumps(meta, indent=2) + '\n',
            'summary.json': json.dumps(summary, indent=2) + '\n'}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out', type=Path, default=DEFAULT, help='Private run directory')
    p.add_argument('--check', action='store_true', help='Compare the published files without writing')
    args = p.parse_args()
    files = export(args.out.resolve())
    for name, text in files.items():
        path = HERE/name
        if args.check or path.exists():
            require(path.read_text(encoding='utf-8') == text, f'Different archive at {path}')
    if not args.check:
        for name, text in files.items():
            if not (HERE/name).exists():
                with (HERE/name).open('x', encoding='utf-8') as stream:
                    stream.write(text)
    scores.report(json.loads(files['summary.json']))


if __name__ == '__main__':
    main()
