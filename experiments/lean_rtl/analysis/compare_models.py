"""Recompute the cross-model report using the public, compact artifacts."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from audit_results import SIZES, audit, check

RESULTS = ROOT / 'results'
RUNS = {
    'bf16_all': 'Goedel-Prover-V3 BF16',
    'pythagoras_bf16': 'Pythagoras-Prover-32B',
    'seed_coder_bf16': 'Seed-Coder-8B-Instruct',
    'fp8_all': 'Goedel-Prover-V3 FP8',
}
SUITES = {'vev2': 'VerilogEval V2', 'rtllm': 'RTLLM V2', 'chipbench': 'ChipBench-SC',
          'cvdp': 'CVDP cid003', 'total': 'Combined'}


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def readme_table(stats):
    headings = ' | '.join(SUITES[suite] for suite in SIZES)
    lines = [f'| Model | Metric | {headings} |', '|---|---|' + '---:|' * len(SIZES)]
    for run in ('bf16_all', 'fp8_all', 'pythagoras_bf16', 'seed_coder_bf16'):
        name = RUNS[run] if run.endswith('_all') else RUNS[run] + ' BF16'
        model = f'[{name}](experiments/lean_rtl/results/{run}/summary.json)'
        for k in (1, 5):
            cells = [f"{stats[run][suite]['functional'][f'pass_at_{k}']:.2%}" for suite in SIZES]
            lines.append(f"| {model if k == 1 else ''} | pass@{k} | " + ' | '.join(cells) + ' |')
    return '\n'.join(lines) + '\n'


def report(*, readme=False):
    stats, solved, timings = {}, {}, {}
    baseline = read(RESULTS / 'bf16_all' / 'manifest.json')
    settings = read(RESULTS / 'bf16_all' / 'runtime.json')
    for run in RUNS:
        manifest, rows, summary = audit(RESULTS / run)
        for key in ('prompts', 'temperatures', 'params', 'seeds', 'chipbench_revision', 'chipbench_subset'):
            check(manifest[key] == baseline[key], f'{run} differs in {key}')
        stats[run] = summary
        solved[run] = {(s, t) for (s, t, _), row in rows.items() if row['functional'] == 'pass'}
        info = read(RESULTS / 'timings' / f'{run}.json')
        check(info['samples'] == len(rows) and info['output_tokens'] == sum(r['tokens'] for r in rows.values()),
              f'{run} timing file is inconsistent')
        check(0 < info['last_response_seconds'] <= info['wall_seconds'] + 1, f'{run} invalid elapsed time')
        runtime = settings[run.split('_')[0]] if run.endswith('_all') else read(RESULTS / run / 'runtime.json')
        check(info['max_sequence'] <= runtime['max_model_len'], f'{run} over context budget')
        check(0 <= info['rejected_def'] <= summary['total']['outcomes'].get('invalid_dsl', 0),
              f'{run} invalid def rejection count')
        timings[run] = (info, runtime['loaded_gib'])

    if readme:
        return readme_table(stats)

    lines = [
        '# Four RTL benchmarks across three model families', '',
        'All checkpoints received the same 297 specification prompts with five independent samples per task. '
        'The evaluator parsed CKTLean bodies, compiled accepted expressions with NL2Chip and simulated designs that emitted usable RTL. There was no repair loop. '
        'Pythagoras and Seed-Coder used BF16. Goedel FP8 is included once, excluding its replay.', '',
        '## Functional results', '',
        'Pass@1 counts tasks solved on the first attempt (seed 0 only). Pass@5 counts tasks solved at least once across seeds 0–4. '
        'Each rate uses the task count for its suite, or 297 for the combined results. '
        'All failures and timeouts stay in the denominator. Combined rates weight tasks equally.', '',
        '| Model | Pass@1 | Pass@5 | Strict pass@1 | Strict pass@5 |',
        '|---|---:|---:|---:|---:|']
    for run, title in RUNS.items():
        row = stats[run]['total']
        f, s = row['functional'], row['strict']
        lines.append(f"| [{title}]({run}/summary.json) | "
                     f"{f['pass_at_1']:.2%} | {f['pass_at_5']:.2%} | "
                     f"{s['pass_at_1']:.2%} | {s['pass_at_5']:.2%} |")
    lines.extend(['', 'Each cell below shows pass@1 / pass@5. Strict scoring adds eight source-level '
                  'requirements on ChipBench-SC. The other three suites have identical functional and strict rates.', '',
                  '| Suite | ' + ' | '.join(RUNS.values()) + ' |', '|---|' + '---:|' * len(RUNS)])
    for key in SIZES:
        for mode in (['functional', 'strict'] if key == 'chipbench' else ['functional']):
            cells = [summary[key][mode] for summary in stats.values()]
            name = SUITES[key] + (' strict' if mode == 'strict' else '')
            lines.append(f'| {name} | ' + ' | '.join(
                f"{r['pass_at_1']:.2%} / {r['pass_at_5']:.2%}" for r in cells) + ' |')
    lines.extend(['', '## Where samples stopped', '',
                  'The prompt asks for a function body. The parser rejects tokens outside its restricted '
                  'vocabulary before invoking Lean. The def column counts the specific diagnostic '
                  '`Unknown name: def` and is a subset of DSL rejections. These samples were never '
                  'simulated. This count does not tell us how many would pass with a different parser.', '',
                  '| Model | Output limit | DSL rejection | Of those, def | Lean compile failure | Simulation mismatch | Timeout |',
                  '|---|---:|---:|---:|---:|---:|---:|'])
    for run, title in RUNS.items():
        o = stats[run]['total']['outcomes']
        lines.append(f"| {title} | {o.get('generation_limit', 0)} | {o.get('invalid_dsl', 0)} | "
                     f"{timings[run][0]['rejected_def']} | {o.get('lean_compile_fail', 0)} | "
                     f"{o.get('mismatch', 0)} | {o.get('timeout', 0)} |")
    lines.extend(['', 'These are selected failure categories. Full outcome counts are in the linked summaries. '
                  'The diagnostic count and time measurements were taken from the original run directories.'])
    lines.extend(['', '## End-to-end efficiency', '',
                  'The runs used a single H100 80 GB, vLLM 0.19.0, 40 server sequences and 48 client workers. '
                  'Wall time runs from dispatch through the last scored sample. It includes compilation, '
                  'simulation and timeout waits, and excludes model download, server startup and post-run audits. '
                  'The memory column is vLLM’s model loading measurement, excluding the serving cache.', '',
                  '| Model | Loaded GiB | Output tokens | Last answer (s) | Batch time | Samples/min | Seconds per solved task |',
                  '|---|---:|---:|---:|---:|---:|---:|'])
    for run, title in RUNS.items():
        info, mem = timings[run]
        wall = info['wall_seconds']
        per_task = f'{wall / len(solved[run]):.1f}' if solved[run] else 'n/a'
        lines.append(f"| [{title}](timings/{run}.json) | {mem:.2f} | {info['output_tokens']:,} | "
                     f"{info['last_response_seconds']:.1f} | {wall//60}m {wall%60:02d}s | {info['samples']*60/wall:.1f} | {per_task} |")
    lines.extend(['', 'Last answer is elapsed time from the first prompt file to the final response file, '
                  'estimated from file timestamps. The runner interleaves inference with compilation and scoring. '
                  'This interval includes any queueing or backpressure. Seconds per solved task divides the entire batch time by the number of functionally '
                  'solved tasks. It is a throughput measure. Tokenizers and native chat templates differ. '
                  'Completion lengths, server memory limits, compiler workload, timeout tails and host load '
                  'can all affect elapsed time. Each checkpoint ran once.', '',
                  '## Task overlap', '',
                  'Functional pass@5 against Goedel BF16 on the same 297 tasks. Each cell counts tasks.', '',
                  '| Comparison | Both solved | Only comparison model | Only Goedel BF16 | Neither |',
                  '|---|---:|---:|---:|---:|'])
    base = solved['bf16_all']
    for run, title in RUNS.items():
        if run != 'bf16_all':
            other = solved[run]
            lines.append(f'| {title} | {len(base & other)} | {len(other-base)} | {len(base-other)} | '
                         f'{sum(SIZES.values())-len(base | other)} |')
    lines.extend(['', 'See the [evaluation protocol and limitations](README.md#protocol-and-limits). '
                  'The 33 RTLLM tasks were reconstructed using the published eligibility rule. '
                  'Passing a testbench does not establish equivalence for all inputs. '
                  'The scores describe these checkpoints under one constrained prompt and compiler.', ''])
    return '\n'.join(lines)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--readme', action='store_true', help='Print the historical CKTLean results table')
    print(report(readme=parser.parse_args().readme), end='')
