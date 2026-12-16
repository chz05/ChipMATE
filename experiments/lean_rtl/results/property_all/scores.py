"""Recompute the mathematical-specification experiment from public metadata only."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from results.agent_a.scores import CONTROL, MODELS, SIZES, STAGES, TOP, VERDICTS, digest, require

MAIN = '<!-- property-all-results -->'
REPAIR = '<!-- property-all-repair -->'
COVERAGE = '<!-- property-all-coverage -->'
BY_SUITE = '<!-- property-all-by-suite -->'
LIMIT = 10
FIELDS = {'seed', 'tokens', 'prompt_tokens', 'finish'}


def read(path):
    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), f'Duplicate key in {path}')
        return result
    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique)


def baseline():
    source = CONTROL / 'manifest.json'
    prior = read(source)
    require({k: len(v) for k, v in prior['prompts'].items()} == SIZES, 'Unexpected suite sizes')
    ids = {f'{suite}/{name}' for suite, group in prior['prompts'].items() for name in group}
    models = prior['models']
    require({k: m['repository'].split('/')[-1] for k, m in models.items()} == MODELS and
            all(m['precision'] == 'bf16' for m in models.values()), 'Unexpected model roster')
    protocol = dict(baseline_sha256=digest(source), models=models, max_calls=LIMIT,
                    params=prior['params'], temperature=prior['temperature'],
                    chipbench_revision=prior['chipbench_revision'], structure_seed=9, property_seeds=[7, 8],
                    design_seeds=[0, 1, 2], repair_seeds=[3, 4, 5, 6], selection='verified_else_first',
                    timing='hold_each_input_through_edge',
                    compiler={k: prior[k] for k in ('compiler', 'compiler_version', 'revision', 'lean',
                                                   'exact_signature')})
    return ids, protocol


def validate(row):
    """Replay the stopping rule using seeds and measured stages, never benchmark outcomes."""
    key = row['task']
    require(set(row) == {'model', 'task', 'rewrite', 'rewritten', 'claims', 'assertions', 'design',
                         'first', 'verified', 'selected', 'verdicts'}, key)
    claims, design = row['claims'], row['design']
    calls = [row['rewrite'], *claims, *design]
    require(design and len(calls) <= LIMIT, key)
    for call in calls:
        require(all(type(call[f]) is int for f in ('seed', 'tokens', 'prompt_tokens')), key)
        require(call['finish'] in ('stop', 'length', 'tool_calls') and 0 <= call['tokens'] <= 8192
                and 0 < call['prompt_tokens'] <= 24576, key)
        require(call['finish'] != 'length' or call['tokens'] == 8192, f'Unexpected output cap at {key}')
    require(set(row['rewrite']) == FIELDS and row['rewrite']['seed'] == 9 and
            type(row['rewritten']) is bool and (not row['rewritten'] or row['rewrite']['finish'] == 'stop'), key)
    count = row['assertions']
    require(type(count) is int and (count == 0 or 3 <= count <= 19), key)
    require([c['seed'] for c in claims] in ([7], [7, 8]), key)
    for c in claims:
        require(set(c) == FIELDS | {'valid'} and type(c['valid']) is bool, key)
        require(not c['valid'] or (c is claims[-1] and c['finish'] == 'stop'), key)
    require(claims[-1]['valid'] == bool(count) and (count or len(claims) == 2), key)

    first = verified = None
    expected_seed = 0
    for call in design:
        n, stage = call['seed'], call['stage']
        require(n == expected_seed and 0 <= n <= 6, f'Wrong seed or early stop for {key}')
        require(stage in STAGES | {'lint_fail', 'keep'}, key)
        require((stage == 'generation_limit') == (call['finish'] == 'length'), key)
        if stage != 'rtl':
            require(set(call) == FIELDS | {'stage'}, key)
            if stage == 'keep':
                require(first is not None and call['finish'] == 'stop', key)
                expected_seed = None
            else:
                last = 2 if first is None else 6
                expected_seed = n + 1 if n < last else None
            continue
        require(set(call) == FIELDS | {'stage', 'check', 'mismatches'} and call['finish'] == 'stop', key)
        if first is None:
            first = n
        check, errors = call['check'], call['mismatches']
        require(check in ('pass', 'fail', 'unknown', 'no_claims') and (check == 'no_claims') == (count == 0), key)
        require(type(errors) is int and 0 <= errors <= count and (errors > 0) == (check == 'fail'), key)
        if check == 'pass':
            verified = n
        expected_seed = max(3, n + 1) if check == 'fail' and n < 6 else None

    selected = verified if verified is not None else first
    require(expected_seed is None, f'Incomplete trajectory for {key}')
    for field, value in [('first', first), ('verified', verified), ('selected', selected)]:
        require(row[field] == value and type(row[field]) is type(value), f'Wrong {field} at {key}')
    verdicts = row['verdicts']
    allowed = {'no_submission'} if first is None else VERDICTS
    require(set(verdicts) == {'first', 'selected'} and set(verdicts.values()) <= allowed, key)
    require(first != selected or verdicts['first'] == verdicts['selected'], f'Inconsistent fallback at {key}')


def summarize(rows):
    """Both rates include tasks with no design. Compare the first and selected RTL on identical tasks."""
    for row in rows:
        validate(row)
    result = {}
    for suite in (*SIZES, 'total'):
        group = [r for r in rows if suite == 'total' or r['task'].startswith(suite + '/')]
        n = len(group)
        if not n:
            continue
        calls = [c for r in group for c in [r['rewrite'], *r['claims'], *r['design']]]
        first, final = [{r['task'] for r in group if r['verdicts'][v] == 'pass'} for v in ('first', 'selected')]
        result[suite] = dict(
            tasks=n, passed=len(final), rate=len(final)/n, first_passed=len(first), first_rate=len(first)/n,
            gained=sorted(final-first), lost=sorted(first-final),
            rewrites=sum(r['rewritten'] for r in group), valid_claims=sum(bool(r['assertions']) for r in group),
            assertions=sum(r['assertions'] for r in group),
            attempted_repair=sum(r['design'][-1]['seed'] >= 3 for r in group),
            repair_calls=sum(3 <= c['seed'] <= 6 for c in calls),
            accepted_repairs=sum(r['first'] != r['selected'] for r in group),
            verified=sum(r['verified'] is not None for r in group),
            fallback=sum(r['verified'] is None and r['first'] is not None for r in group),
            no_submission=sum(r['selected'] is None for r in group),
            first_checks=dict(Counter(next((c['check'] for c in r['design'] if c['stage'] == 'rtl'),
                                            'no_submission') for r in group)),
            outcomes=dict(Counter(r['verdicts']['selected'] for r in group)),
            calls=len(calls), input_tokens=sum(c['prompt_tokens'] for c in calls),
            output_tokens=sum(c['tokens'] for c in calls), truncated=sum(c['finish'] == 'length' for c in calls))
    return result


def compute(records, meta):
    ids, protocol = baseline()
    require(meta['protocol'] == protocol and meta['hashes'].keys() == MODELS.keys(), 'Protocol mismatch')
    hashes = [meta['inputs_sha256'], meta['tasks_sha256'], meta['scoring_sha256'],
              *meta['scripts'].values(), *meta['tools'].values()]
    for files in meta['hashes'].values():
        require(set(files) == {'manifest', 'frozen', 'scores'}, 'Missing run hashes')
        hashes.extend(files.values())
    require(all(re.fullmatch('[0-9a-f]{64}', h) for h in hashes), 'Invalid digest')
    require(len(records) == len(MODELS) * len(ids), 'Incomplete experiment')
    summary = {}
    for model in MODELS:
        rows = [r for r in records if r['model'] == model]
        require(len(rows) == len(ids) and {r['task'] for r in rows} == ids, f'Wrong tasks for {model}')
        summary[model] = summarize(rows)
    return summary


def table(data, repair=False):
    if repair:
        lines = ['| BF16 model | First build | Final selection | Gained | Lost |', '|---|---:|---:|---:|---:|']
    else:
        lines = ['| BF16 model | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid003 | Combined |',
                 '|---|---:|---:|---:|---:|---:|']
    for key, name in MODELS.items():
        row = data[key]['total']
        values = ([row['first_rate'], row['rate'], len(row['gained']) / row['tasks'],
                   len(row['lost']) / row['tasks']] if repair else
                  [data[key][s]['rate'] for s in (*SIZES, 'total')])
        lines.append('| ' + ' | '.join([name, *(f'{v:.2%}' for v in values)]) + ' |')
    return '\n'.join(lines)


def coverage(data):
    lines = ['| BF16 model | Used rewrite | Usable checks | Built RTL | Attempted repair | Accepted repair |',
             '|---|---:|---:|---:|---:|---:|']
    for key, name in MODELS.items():
        row = data[key]['total']
        n = row['tasks']
        values = (row['rewrites'], row['valid_claims'], n - row['no_submission'],
                  row['attempted_repair'], row['accepted_repairs'])
        lines.append('| ' + ' | '.join([name, *(f'{v/n:.2%}' for v in values)]) + ' |')
    return '\n'.join(lines)


def by_suite(data):
    lines = ['| BF16 model | Stage | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid003 |',
             '|---|---|---:|---:|---:|---:|']
    for key, name in MODELS.items():
        for metric, label in [('rewrites', 'Used rewrite'), ('valid_claims', 'Usable checks')]:
            cells = [f"{data[key][s][metric]/data[key][s]['tasks']:.2%}" for s in SIZES]
            lines.append('| ' + ' | '.join([name, label, *cells]) + ' |')
            name = ''
    return '\n'.join(lines)


def report(data):
    print(table(data), table(data, True), coverage(data), sep='\n\n')
    for key, groups in data.items():
        print(key, json.dumps(groups['total']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    flags = parser.add_mutually_exclusive_group()
    flags.add_argument('--check', action='store_true')
    flags.add_argument('--write', action='store_true', help='Refresh marked sections in both READMEs')
    args = parser.parse_args()
    meta = read(HERE/'manifest.json')
    require(meta['tasks_sha256'] == digest(HERE/'tasks.json'), 'Task archive changed')
    data = compute(read(HERE/'tasks.json'), meta)
    require(data == read(HERE/'summary.json'), 'Summary mismatch')
    report(data)
    if args.write or args.check:
        for path in (TOP, HERE/'README.md'):
            text = path.read_text(encoding='utf-8')
            for marker in ([MAIN] if path == TOP else [MAIN, REPAIR, COVERAGE, BY_SUITE]):
                sections = text.split(marker)
                require(len(sections) == 3, f'Missing delimiters {marker} at {path}')
                if marker in (COVERAGE, BY_SUITE):
                    expected = (coverage if marker == COVERAGE else by_suite)(data)
                else:
                    expected = table(data, marker == REPAIR)
                if args.check:
                    require(sections[1].strip() == expected, f'Incorrect table at {path}')
                else:
                    sections[1] = '\n\n' + expected + '\n\n'
                    text = marker.join(sections)
            if args.write:
                path.write_text(text, encoding='utf-8')


if __name__ == '__main__':
    main()
