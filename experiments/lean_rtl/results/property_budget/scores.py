"""Replay model call limits from archived task trajectories, without a model or simulator."""
import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from results.property_all import scores as base
from results.property_all.scores import MODELS, digest, read, require

EXTENDED = {k: MODELS[k] for k in ('goedel', 'pythagoras', 'seed_coder')}
BUILDS = (0, 1, 2, 10, 11, 12, 13, 14)
REPAIRS = (3, 4, 5, 6, 15, 16, 17, 18, 19)
LIMIT = 20
MARKERS = {'original': '<!-- property-budget-original -->',
           'extended': '<!-- property-budget-extended -->'}


def validate_extension(row, extension):
    """Check the extended stopping rule from stage and check metadata before reading verdicts."""
    base.validate(row)
    key = row['model'] + '/' + row['task']
    require(set(extension) == {'model', 'task', 'extra', 'first', 'verified', 'selected', 'verdicts'}
            and (extension['model'], extension['task']) == (row['model'], row['task'])
            and row['model'] in EXTENDED and isinstance(extension['extra'], list), key)
    design = row['design'] + extension['extra']
    require(len(row['claims']) + 1 + len(design) <= LIMIT, f'Call budget exceeded at {key}')

    builds, repairs = iter(BUILDS), iter(REPAIRS)
    first = verified = None
    expected = next(builds)
    for c in design:
        stage = c['stage']
        require(all(type(c[f]) is int for f in ('seed', 'tokens', 'prompt_tokens')) and
                c['seed'] == expected, f'Wrong seed or call after stop at {key}')
        require(c['finish'] in ('stop', 'length', 'tool_calls') and 0 <= c['tokens'] <= 8192
                and 0 < c['prompt_tokens'] <= 24576, key)
        require(stage in base.STAGES | {'lint_fail', 'keep'} and
                (stage == 'generation_limit') == (c['finish'] == 'length') and
                (stage != 'generation_limit' or c['tokens'] == 8192), key)
        if stage != 'rtl':
            require(set(c) == base.FIELDS | {'stage'}, key)
            if stage == 'keep':
                require(first is not None and c['finish'] == 'stop', key)
                expected = None
            else:
                expected = next(builds if first is None else repairs, None)
            continue

        require(set(c) == base.FIELDS | {'stage', 'check', 'mismatches'} and c['finish'] == 'stop', key)
        if first is None:
            first = c['seed']
        check, errors = c['check'], c['mismatches']
        require(check in ('pass', 'fail', 'unknown', 'no_claims')
                and (check == 'no_claims') == (row['assertions'] == 0), key)
        require(type(errors) is int and 0 <= errors <= row['assertions']
                and (errors > 0) == (check == 'fail'), key)
        if check == 'pass':
            verified = c['seed']
        expected = next(repairs, None) if check == 'fail' else None

    require(expected is None, f'Incomplete extension at {key}')
    selected = verified if verified is not None else first
    for field, value in [('first', first), ('verified', verified), ('selected', selected)]:
        require(type(extension[field]) is type(value) and extension[field] == value, f'Wrong {field} at {key}')
    verdicts = extension['verdicts']
    allowed = {'no_submission'} if first is None else base.VERDICTS
    require(set(verdicts) == {'first', 'selected'} and set(verdicts.values()) <= allowed, key)
    require(first != selected or verdicts['first'] == verdicts['selected'], f'Inconsistent fallback at {key}')
    for field in ('first', 'selected'):
        if row[field] == extension[field]:
            require(row['verdicts'][field] == verdicts[field], f'Changed original verdict at {key}')


def trajectory(row, extension=None):
    """The order of model requests differs from the numeric order of their seeds."""
    calls = [*row['claims'], row['rewrite'], *row['design']]
    if extension is None:
        base.validate(row)
    else:
        validate_extension(row, extension)
        calls.extend(extension['extra'])
    return calls, (row if extension is None else extension)['verdicts']


def snapshot(traces, cap):
    """Use the first build until a passing check selects the final candidate."""
    passed = set()
    calls = inputs = outputs = submitted = 0
    for task, (requests, verdicts) in traces.items():
        prefix = requests[:cap]
        calls += len(prefix)
        inputs += sum(c['prompt_tokens'] for c in prefix)
        outputs += sum(c['tokens'] for c in prefix)
        if any(c.get('stage') == 'rtl' for c in prefix):
            submitted += 1
            choice = 'selected' if prefix[-1].get('check') == 'pass' else 'first'
            if verdicts[choice] == 'pass':
                passed.add(task)
    return dict(tasks=len(traces), submitted=submitted, calls=calls, input_tokens=inputs,
                output_tokens=outputs, passed=len(passed), rate=len(passed)/len(traces)), passed


def curve(traces, limit, original=None):
    result = {}
    previous = set()  # The claims and rewrite alone consume at least two calls.
    for cap in range(3, limit+1):
        metrics, passed = snapshot(traces, cap)
        metrics.update(gained=len(passed-previous), lost=len(previous-passed))
        if original is not None:
            reference_cap = min(cap, base.LIMIT)
            control, old = snapshot(original, reference_cap)
            metrics['vs_original'] = dict(cap=reference_cap, gained=len(passed-old), lost=len(old-passed),
                                          calls=metrics['calls']-control['calls'],
                                          input_tokens=metrics['input_tokens']-control['input_tokens'],
                                          output_tokens=metrics['output_tokens']-control['output_tokens'])
        result[str(cap)] = metrics
        previous = passed
    return result


def index(rows, models, task_ids):
    keyed = {(r['model'], r['task']): r for r in rows}
    require(len(keyed) == len(rows) and keyed.keys() == {(m, k) for m in models for k in task_ids},
            'Duplicate, missing or unexpected model/task')
    return keyed


def compute(baseline_records, extra_records):
    ids, _ = base.baseline()
    rows = index(baseline_records, MODELS, ids)
    extra = index(extra_records, EXTENDED, ids)
    data = dict(original={}, extended={})
    for model in MODELS:
        original = {k: trajectory(rows[model, k]) for k in ids}
        data['original'][model] = curve(original, base.LIMIT)
        if model in EXTENDED:
            expanded = {k: trajectory(rows[model, k], extra[model, k]) for k in ids}
            data['extended'][model] = curve(expanded, LIMIT, original)
    return data


def table(curves):
    lines = ['| Call cap | ' + ' | '.join(MODELS[k] for k in curves) + ' |', '|' + '---:|'*(len(curves)+1)]
    for cap in sorted(next(iter(curves.values())), key=int):
        rates = ['{:.2%}'.format(row[cap]['rate']) for row in curves.values()]
        lines.append('| ' + ' | '.join([cap, *rates]) + ' |')
    return '\n'.join(lines)


def report(write=False, check=False):
    original = base.HERE/'tasks.json'
    rows, meta = read(original), read(base.HERE/'manifest.json')
    require(meta['tasks_sha256'] == digest(original), 'Baseline task archive changed')
    require(base.compute(rows, meta) == read(base.HERE/'summary.json'), 'Baseline summary changed')
    manifest = read(HERE/'manifest.json')
    require(manifest['baseline_tasks_sha256'] == meta['tasks_sha256'] and
            manifest['tasks_sha256'] == digest(HERE/'tasks.json'), 'Budget archive changed')
    data = compute(rows, read(HERE/'tasks.json'))
    summary = dict(baseline_sha256=meta['tasks_sha256'], tasks_sha256=manifest['tasks_sha256'], **data)
    tables = {policy: table(data[policy]) for policy in MARKERS}
    if write or check:
        path = HERE/'README.md'
        text = path.read_text(encoding='utf-8')
        for policy, marker in MARKERS.items():
            parts = text.split(marker)
            require(len(parts) == 3, f'Expected two {marker} markers')
            if check:
                require(parts[1].strip() == tables[policy], f'Stale {policy} table')
            parts[1] = '\n\n' + tables[policy] + '\n\n'
            text = marker.join(parts)
        if write:
            (HERE/'summary.json').write_text(json.dumps(summary, indent=2)+'\n', encoding='utf-8')
            path.write_text(text, encoding='utf-8')
        if check:
            require(summary == read(HERE/'summary.json'), 'Budget summary changed')
    return tables


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    args = parser.parse_args()
    print(*report(args.write, args.check).values(), sep='\n\n')
