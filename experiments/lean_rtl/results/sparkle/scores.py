"""Recompute the Sparkle summaries and check both README tables without a GPU."""
import argparse
import csv
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
LEAN = HERE.parents[1]
sys.path.insert(0, str(LEAN))
from audit_results import CHECKPOINTS, SIZES, check, index, totals

REPO = LEAN.parents[1]
MODELS = {
    'goedel': CHECKPOINTS['bf16_all'],
    'pythagoras': CHECKPOINTS['pythagoras_bf16'],
    'seed_coder': CHECKPOINTS['seed_coder_bf16'],
    'oprover': ('bf16', 'm-a-p/OProver-32B', '81410928f35c5164ba3e5d565149f0d0a06ec5b9'),
}
SUITES = ('VerilogEval V2', 'RTLLM V2', 'ChipBench-SC', 'CVDP cid003')
FIELDS = ('suite', 'task', 'sample', 'tokens', 'finish', 'header_removed',
          'emitted_rtl', 'functional', 'strict')
PRE_RTL = {'generation_limit', 'invalid_dsl', 'no_code', 'lean_compile_fail', 'interface_fail'}
RTL = {'pass', 'mismatch', 'compile_fail', 'timeout', 'simulation_error', 'simulation_fail', 'tb_incompat'}
SEEDS = range(5)
MARKER = '<!-- sparkle-results -->'


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def validate_manifest(meta):
    check(meta['compiler'] == 'Verilean/sparkle' and meta['compiler_version'] == '0.2.2'
          and meta['revision'] == 'b50e1bbdd64a9a04795e3b9975c0ee7985616fa5'
          and meta['lean'] == '4.36.0' and meta['exact_signature'] is True,
          'Expected Sparkle 0.2.2 and Lean 4.36.0 with exact signature handling')
    check(meta['chipbench_revision'] == 'd9354fb0d73390eeb5c98c3d40056ea8a43d17f7'
          and meta['chipbench_subset'] == 'dataset_self_contain', 'ChipBench-SC selection')
    check(meta['runtime']['dtype'] == 'torch.bfloat16' and meta['runtime']['quantization'] is None,
          'Expected unquantized BF16')
    check(meta['seeds'] == list(SEEDS) and meta['temperature'] == 1.0, 'Unexpected sampling')
    check(meta['params'] == dict(top_p=0.95, top_k=20, max_tokens=4096,
                                chat_template_kwargs={'enable_thinking': False}), 'Generation settings')
    check(set(meta['models']) == set(MODELS), 'Unexpected checkpoint list')
    for key, (precision, repository, revision) in MODELS.items():
        check(meta['models'][key] == dict(precision=precision, repository=repository, revision=revision),
              f'Unexpected checkpoint for {key}')
    check(set(meta['prompts']) == set(SIZES), 'Suite list')
    for suite, size in SIZES.items():
        tasks = meta['prompts'][suite]
        check(len(tasks) == size and all(re.fullmatch('[a-f0-9]{64}', h) for h in tasks.values()), suite)
        if suite == 'chipbench':
            check(all(t.startswith('self_contain_') for t in tasks), 'Expected only self-contained tasks')


def summarize(rows, prompts):
    samples = index(rows, lambda r: (r['suite'], r['task'], r['sample']),
                    {(s, t, i) for s, tasks in prompts.items() for t in tasks for i in SEEDS}, 'samples')
    for key, r in samples.items():
        status = r['functional']
        check(status in PRE_RTL | RTL, f'Unknown verdict at {key}')
        check(r['emitted_rtl'] == int(status in RTL), f'RTL flag disagrees at {key}')
        check(r['header_removed'] in (0, 1), f'Header flag at {key}')
        check(r['strict'] == status or (r['suite'] == 'chipbench' and status == 'pass'
                                       and r['strict'] == 'spec_violation'), f'Strict verdict at {key}')
        check(r['finish'] in ('stop', 'length') and (r['finish'] == 'length') == (status == 'generation_limit'),
              f'Finish reason at {key}')
        check(0 <= r['tokens'] <= 4096, f'Token count at {key}')
    grouped = {s: [[samples[s, t, i] for i in SEEDS] for t in prompts[s]] for s in SIZES}
    return {**{s: totals(groups) for s, groups in grouped.items()},
            'total': totals([g for groups in grouped.values() for g in groups])}


def read_samples(key):
    with (HERE / f'{key}.csv').open(encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f)
        check(reader.fieldnames == list(FIELDS), f'Columns in {key}')
        for row in reader:
            check(None not in row, f'Unexpected columns in {key}')
            for field in ('sample', 'tokens', 'header_removed', 'emitted_rtl'):
                row[field] = int(row[field])
            yield row


def table(meta, results, detail=False):
    names = ['Combined', 'ChipBench-SC strict'] if detail else list(SUITES)
    lines = ['| Model | Metric | ' + ' | '.join(names) + ' |',
             '|---|---|' + '---:|' * len(names)]
    for key in MODELS:
        name = meta['models'][key]['repository'].split('/')[-1]
        prefix = '' if detail else 'experiments/lean_rtl/results/sparkle/'
        link = f'[{name} BF16]({prefix}{key}.csv)'
        groups = results[key]
        for k in (1, 5):
            scores = ([groups['total']['functional'], groups['chipbench']['strict']] if detail else
                      [groups[s]['functional'] for s in SIZES])
            values = [f"{row[f'pass_at_{k}']:.2%}" for row in scores]
            lines.append(f"| {link if k == 1 else ''} | pass@{k} | " + ' | '.join(values) + ' |')
    return '\n'.join(lines)


def update(path, body, write):
    text = path.read_text(encoding='utf-8')
    check(text.count(MARKER) == 2, f'Missing Sparkle markers in {path.name}')
    before, _, after = text.split(MARKER)
    expected = before + MARKER + '\n\n' + body + '\n\n' + MARKER + after
    if write:
        path.write_text(expected, encoding='utf-8')
    else:
        check(text == expected, f'Outdated Sparkle table in {path}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--write', action='store_true', help='Rewrite summary.json and the two marked tables')
    group.add_argument('--check', action='store_true', help='Check the published numbers and both tables')
    args = parser.parse_args()
    meta = load(HERE / 'manifest.json')
    validate_manifest(meta)
    results = {k: summarize(list(read_samples(k)), meta['prompts']) for k in MODELS}
    main_table = table(meta, results)
    if args.check or args.write:
        summary = HERE / 'summary.json'
        if args.write:
            summary.write_text(json.dumps(results, indent=2) + '\n', encoding='utf-8')
        else:
            check(load(summary) == results, 'Published Sparkle summary differs from samples')
        update(REPO / 'README.md', main_table, args.write)
        update(HERE / 'README.md', table(meta, results, detail=True), args.write)
    print(main_table)


if __name__ == '__main__':
    main()
