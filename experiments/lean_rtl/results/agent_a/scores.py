"""Check Agent A and first-export resampling offline using only the standard library."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOP = HERE.parents[3] / 'README.md'
CONTROL = HERE.parent / 'sparkle_tutorial_8192'
MARKER = '<!-- agent-a-results -->'
FIELDS = ('suite', 'task', 'round', 'stage', 'tokens', 'prompt_tokens', 'verdict', 'strict')
MODELS = {
    'goedel': 'Goedel-Prover-V3', 'pythagoras': 'Pythagoras-Prover-32B',
    'seed_coder': 'Seed-Coder-8B-Instruct', 'oprover': 'OProver-32B',
}
# Pin all independent samples, including seeds that occur after the first RTL export.
CONTROL_SHA256 = {
    'goedel': '35f63941512257f41602a940e37835d96f17679069a4f438a6bafdb245189ef2',
    'pythagoras': 'bc83251ca672b497c9be401c98d5fc391a5cceba425b7499f7708e37838b685c',
    'seed_coder': 'e7a7e12bb46d996985ce63c2ff2331fdd8b47c19f9250df345742e2abde02065',
    'oprover': 'fd569520ed0d69cb447d0069e800c4011faf828d854469d301ff9da242174a0d',
}
SIZES = {'vev2': 156, 'rtllm': 33, 'chipbench': 30, 'cvdp': 78}
STAGES = {'rtl', 'generation_limit', 'invalid_dsl', 'lean_compile_fail',
          'interface_fail', 'no_code', 'lean_timeout'}
VERDICTS = {'pass', 'mismatch', 'timeout', 'compile_fail', 'simulation_fail',
            'simulation_error', 'tb_incompat'}
LIMIT = 5
MAX_TOKENS = 8192


def require(ok, label):
    if not ok:
        raise ValueError(label)


def digest(path):
    # Read in text mode so the same files also verify on CRLF checkouts.
    return sha256(path.read_text(encoding='utf-8').encode('utf-8')).hexdigest()


def control(model):
    """Stop on the first emitted RTL even when the simulator later rejects it."""
    path = CONTROL / f'{model}.csv'
    require(digest(path) == CONTROL_SHA256[model], f'Changed control file {path}')
    groups = {}
    with path.open(encoding='utf-8', newline='') as stream:
        for row in csv.DictReader(stream):
            key = row['suite'], row['task']
            n = int(row['sample']) + 1
            trace = groups.setdefault(key, [])
            require(n == len(trace) + 1 <= LIMIT, f'Control seed order at {key}')
            emitted = row['emitted_rtl'] == '1'
            failure = 'lean_timeout' if row['functional'] == 'timeout' else row['functional']
            trace.append(dict(round=n, tokens=int(row['tokens']), stage='rtl' if emitted else failure,
                              verdict=row['functional'] if emitted else '',
                              strict=row['strict'] if emitted else ''))
    require({s: sum(key[0] == s for key in groups) for s in SIZES} == SIZES
            and len(groups) == sum(SIZES.values()), 'Control task counts')
    for key, trace in groups.items():
        require(len(trace) == LIMIT, f'Control samples at {key}')
        stop = next((row['round'] for row in trace if row['stage'] == 'rtl'), LIMIT)
        groups[key] = trace[:stop]
    return groups


def read_rows(model):
    with (HERE / f'{model}.csv').open(encoding='utf-8', newline='') as stream:
        reader = csv.DictReader(stream)
        require(reader.fieldnames == list(FIELDS), f'Unexpected columns in {model}')
        rows = list(reader)
    for row in rows:
        require(None not in row and None not in row.values(), f'Malformed row in {model}')
        for field in ('round', 'tokens', 'prompt_tokens'):
            row[field] = int(row[field])
    return rows


def check(rows, baseline):
    paths = {}
    for row in rows:
        key = row['suite'], row['task']
        require(key in baseline and row['stage'] in STAGES, f'Unexpected task or stage at {key}')
        require(0 <= row['tokens'] <= MAX_TOKENS and 0 < row['prompt_tokens'] <= 32768 - MAX_TOKENS,
                f'Unexpected token count at {key}')
        if row['stage'] == 'generation_limit':
            require(row['tokens'] == MAX_TOKENS, f'Wrong truncation limit at {key}')
        if row['stage'] == 'rtl':
            require(row['verdict'] in VERDICTS, f'Invalid functional verdict at {key}')
            require(row['strict'] == row['verdict'] or
                    (key[0] == 'chipbench' and row['verdict'] == 'pass' and row['strict'] == 'spec_violation'),
                    f'Inconsistent strict verdict at {key}')
        else:
            require(row['verdict'] == row['strict'] == '', f'Score without RTL at {key}')
        paths.setdefault(key, []).append(row)
    require(paths.keys() == baseline.keys(), 'Missing tasks')
    for key, trace in paths.items():
        trace.sort(key=lambda r: r['round'])
        require(len(trace) <= LIMIT and [r['round'] for r in trace] == list(range(1, len(trace) + 1)),
                f'Missing, duplicate or excess round at {key}')
        require(all(trace[0][f] == value for f, value in baseline[key][0].items()),
                f'First attempt differs from seed 0 at {key}')
        require(all(r['stage'] != 'rtl' for r in trace[:-1]), f'Attempt after first RTL at {key}')
        require(len(trace) == LIMIT or trace[-1]['stage'] == 'rtl', f'Premature stop at {key}')
    return paths


def stats(paths):
    """Keep stopped tasks in the denominator. Only active trajectories incur new calls."""
    result = []
    total = len(paths)
    for n in range(1, LIMIT + 1):
        used = [row for trace in paths.values() for row in trace[:n]]
        rtl = sum(r['stage'] == 'rtl' for r in used)
        passed = sum(r['verdict'] == 'pass' for r in used)
        strict = sum(r['strict'] == 'pass' for r in used)
        result.append(dict(round=n, new_calls=sum(len(p) >= n for p in paths.values()),
                           total_calls=len(used), output_tokens=sum(r['tokens'] for r in used),
                           rtl=rtl, rtl_rate=rtl/total, passed=passed, functional_rate=passed/total,
                           strict_passed=strict, strict_rate=strict/total))
    return result


def analyze(rows, baseline):
    paths = check(rows, baseline)

    def passed(group):
        return {f'{s}/{t}' for (s, t), trace in group.items() if trace[-1]['verdict'] == 'pass'}

    summary = {}
    for suite in (*SIZES, 'total'):
        control_group = {k: v for k, v in baseline.items() if suite == 'total' or k[0] == suite}
        agent_group = {k: paths[k] for k in control_group}
        before, after = passed(control_group), passed(agent_group)
        summary[suite] = dict(tasks=len(control_group), no_feedback=stats(control_group),
                              agent_a=stats(agent_group), gained=sorted(after-before), lost=sorted(before-after))
    return summary


def compute():
    manifest = json.loads((HERE / 'manifest.json').read_text(encoding='utf-8'))
    expected = {key: digest(HERE / f'{key}.csv') for key in MODELS}
    require(manifest.get('csv_sha256') == expected, 'Agent A CSV hashes disagree with manifest')
    return {model: analyze(read_rows(model), control(model)) for model in MODELS}


def table(summary):
    lines = [
        '| Model | Policy | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid003 | Combined |',
        '|---|---|---:|---:|---:|---:|---:|',
    ]
    for model, name in MODELS.items():
        for label, policy, idx in [('First attempt', 'no_feedback', 0),
                                   ('Resampling · up to 5 rounds', 'no_feedback', -1),
                                   ('Agent A · up to 5 rounds', 'agent_a', -1)]:
            link = f'[{name} BF16]({model}.csv)' if idx == 0 else ''
            rates = (summary[model][suite][policy][idx]['functional_rate'] for suite in (*SIZES, 'total'))
            lines.append(f'| {link} | {label} | ' + ' | '.join(f'{v:.2%}' for v in rates) + ' |')
    return '\n'.join(lines)


def top_table(summary):
    lines = [
        '| BF16 model | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid003 | Combined |',
        '|---|---:|---:|---:|---:|---:|',
    ]
    for model, name in MODELS.items():
        rates = [summary[model][s]['agent_a'][-1]['functional_rate'] for s in (*SIZES, 'total')]
        link = f'[{name}](experiments/lean_rtl/results/agent_a/{model}.csv)'
        lines.append(f'| {link} | ' + ' | '.join(f'{rate:.2%}' for rate in rates) + ' |')
    return '\n'.join(lines)


def replace_table(path, body):
    text = path.read_text(encoding='utf-8')
    require(text.count(MARKER) == 2, f'Expected a single pair of markers in {path}')
    before, current, after = text.split(MARKER)
    require('<!--' not in current, 'Overlapping table markers')
    return MARKER.join([before, f'\n\n{body}\n\n', after])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--write', action='store_true', help='Regenerate the summary and both README tables')
    mode.add_argument('--check', action='store_true', help='Validate the summary and both README tables')
    args = parser.parse_args()
    results = compute()
    body = table(results)
    if args.write or args.check:
        summary = HERE / 'summary.json'
        readme = HERE / 'README.md'
        pages = {readme: replace_table(readme, body), TOP: replace_table(TOP, top_table(results))}
        if args.write:
            summary.write_text(json.dumps(results, indent=2) + '\n', encoding='utf-8')
            for path, updated in pages.items():
                path.write_text(updated, encoding='utf-8')
        else:
            require(json.loads(summary.read_text(encoding='utf-8')) == results, 'Outdated Agent A summary')
            for path, updated in pages.items():
                require(path.read_text(encoding='utf-8') == updated, f'Outdated Agent A table in {path}')
    print(body)


if __name__ == '__main__':
    main()
