"""Export task-level functional verdicts and pass rates from frozen study runs."""
import argparse
import csv
from hashlib import sha256
import io
import json
from math import comb
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SUITES = {'vev2': ('VerilogEval V2', 156), 'rtllm': ('RTLLM V2', 33),
          'chipbench': ('ChipBench-SC', 30), 'cvdp': ('CVDP cid003', 78)}
# Keep this offline reader independent of the GPU and simulator environment.
CHECKPOINTS = {
    'V': ['ChipMATE-V-9B', '3f3b66e96077801d8420058b407bccb6bf522eb8'],
    'P': ['ChipMATE-P-9B', 'dc888404ec7f09239cf790576386841af0b972f1'],
    'Q': ['Qwen3.5-9B', 'c202236235762e1c871ad0ccb60c8ee5ba337b9a'],
    'L': ['Goedel-Prover-V3', 'a3c768ef80fa584bee63777bc68eecaf6c0858ca'],
}
FUNCTIONAL = {'pass', 'mismatch', 'timeout', 'compile_fail', 'tb_incompat',
              'simulation_error', 'simulation_fail'}
UPSTREAM = {'pass', 'mismatch', 'compile_timeout', 'run_timeout', 'compile_fail',
            'run_fail', 'bad_output'}
NV_REV = 'c498220d0a52248f8e3fdffe279075215bde2da6'
NV_SHA = 'f6af045a2c08b9fe60ac8f32f26c9b2bffd6369c21e75490e8bbdd7bf670c9e2'


def checked(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f'Changed file {path.name}')
    return data


def paired_models(base):
    """Read only approved model names from the matching, frozen manifests."""
    common = None
    for name in ('first', 'python', 'lean'):
        folder = base/name
        if name == 'first' and not folder.exists():
            continue
        freeze = json.loads((folder/'frozen.json').read_bytes())
        manifest = json.loads(checked(folder/'manifest.json', freeze['manifest_sha256']))
        if manifest.pop('arm', None) != name:
            raise ValueError(f'Wrong manifest arm for {name}')
        if common is not None and common != manifest:
            raise ValueError('Paired generation settings differ between arms')
        common = manifest
    roles = common['roles']
    if roles not in (dict(verilog='V', python='P', lean='L'),
                     dict(verilog='Q', python='Q', lean='L')):
        raise ValueError('Unexpected paired model roles')
    checkpoints = common['checkpoints']
    if checkpoints != {k: CHECKPOINTS[k] for k in roles.values()}:
        raise ValueError('Unexpected paired checkpoint name or revision')
    return {role: checkpoints[k][0] for role, k in roles.items()}


def verdict(key, outcome, submitted, allowed):
    if outcome not in (allowed if submitted else {'no_submission'}):
        raise ValueError(f'Unexpected verdict or inconsistent submission at {key}')
    return outcome


def scored(folder, expected, *, pilot=False, optional_nv=False):
    """Read either scorer format, retaining only the final selected design."""
    doc = json.loads((folder/'scores.json').read_bytes())
    cfg = json.loads(checked(folder/'scoring.json', doc['scoring_sha256']))
    checked(folder/'frozen.json', doc['frozen_sha256'])
    data = checked(folder/'scores.csv', doc['csv_sha256'])
    raw = doc['tasks']
    if cfg['frozen_sha256'] != doc['frozen_sha256'] or len(raw) != len(expected):
        raise ValueError(f'Incomplete or stale results at {folder}')
    if pilot:
        revision, dataset = cfg['verilogeval_revision'], cfg['dataset_sha256']
        main, nv, design = 'chipmate_selected', 'verilogeval_selected', 'selected_sha256'
    else:
        revision, dataset = cfg['upstream_revision'], cfg['upstream_sha256']
        main, nv, design = 'chipmate', 'verilogeval', 'design_sha256'
    need_nv = any(k.startswith('vev2/') for k in expected)
    if optional_nv and revision is None:
        need_nv = False
    if (revision, dataset) != ((NV_REV, NV_SHA) if need_nv else (None, None)):
        raise ValueError(f'Unexpected VerilogEval dataset at {folder}')

    scores, upstream = {}, {}
    for record in csv.DictReader(io.StringIO(data.decode())):
        name = record['task']
        key = 'vev2/'+name if pilot else name
        if key not in expected or key in scores or name not in raw:
            raise ValueError(f'Unknown or duplicate task at {folder}')
        row = raw[name]
        if any(record[f] != (row[f] or '') for f in (main, nv, design)):
            raise ValueError(f'CSV and JSON disagree at {key}')
        submitted = row[design] is not None
        scores[key] = verdict(key, row[main], submitted, FUNCTIONAL)
        if need_nv and key.startswith('vev2/'):
            upstream[key] = verdict(key, row[nv], submitted, UPSTREAM)
        elif row[nv] is not None:
            raise ValueError(f'Unexpected upstream verdict at {key}')
    if scores.keys() != expected:
        raise ValueError(f'Incomplete task set at {folder}')
    return scores, upstream


def collect(root, paired):
    archive = root/'results'
    prompts = json.loads((archive/'sparkle_tutorial_8192/manifest.json').read_bytes())['prompts']
    if any(len(prompts[s]) != size for s, (_, size) in SUITES.items()):
        raise ValueError('Unexpected archived task counts')
    ids = {s+'/'+name for s in SUITES for name in prompts[s]}
    ve = {key for key in ids if key.startswith('vev2/')}
    budget = archive/'property_budget'
    digest = json.loads((budget/'manifest.json').read_bytes())['tasks_sha256']
    history = {}
    for row in json.loads(checked(budget/'tasks.json', digest)):
        if row['model'] == 'goedel':
            key = row['task']
            if key in history:
                raise ValueError(f'Duplicate archived task {key}')
            history[key] = verdict(key, row['verdicts']['selected'], row['selected'] is not None, FUNCTIONAL)
    if history.keys() != ids:
        raise ValueError('Unexpected historical tasks')

    runs = root/'runs'
    pilot, nv = scored(runs/'plan_review_ve/goedel', ve, pilot=True)
    more, _ = scored(runs/'plan_review_more/goedel', ids-ve)
    arms = {'extended': history, 'plan': pilot | more}
    upstream = {'plan': nv}
    models = {}
    if paired:
        models = paired_models(runs/'paired_agents')
        protocol = None
        for name in ('first', 'python', 'lean'):
            path = runs/'paired_agents'/name
            if name == 'first' and not (path/'scores.json').exists():
                continue
            arms[name], extra = scored(path, ids, optional_nv=(name == 'first'))
            if extra:
                upstream[name] = extra
            if name != 'first':
                cfg = json.loads((path/'scoring.json').read_bytes())
                del cfg['frozen_sha256']
                if protocol is not None and cfg != protocol:
                    raise ValueError('Different scoring settings for Python and Lean')
                protocol = cfg
    return arms, upstream, models


def paired_test(before, after):
    """Gained, lost and two-sided exact McNemar p, conditional on discordances."""
    if before.keys() != after.keys():
        raise ValueError('Unpaired tasks')
    gained = sum(before[k] != 'pass' and after[k] == 'pass' for k in before)
    lost = sum(before[k] == 'pass' and after[k] != 'pass' for k in before)
    n = gained + lost
    p = min(1.0, 2 * sum(comb(n, i) for i in range(min(gained, lost)+1)) / 2**n)
    return gained, lost, p


def rate(scores, suite=''):
    selected = [v for k, v in scores.items() if not suite or k.startswith(suite+'/')]
    return f"{selected.count('pass') / len(selected):.2%}"


def markdown(arms, upstream, models):
    labels = {
        'extended': 'Goedel-Prover-V3 · extended math agent',
        'plan': 'Goedel-Prover-V3 · plan and review',
    }
    if models:
        verilog = models['verilog']
        labels['first'] = f'{verilog} · first candidate'
        labels['python'] = f"{verilog} + {models['python']} (Python)"
        labels['lean'] = f"{verilog} + {models['lean']} (Lean)"
    lines = [
        '# Functional pass rates',
        '',
        'Each workflow makes one final submission per task. Missing submissions and timeouts count as '
        'failures. The combined rate weights each of the 297 tasks equally. ChipBench-SC uses the '
        '30 self-contained tasks and functional checks only.',
        '',
        '| Workflow | ' + ' | '.join(label for label, _ in SUITES.values()) + ' | Combined |',
        '|---|---:|---:|---:|---:|---:|',
    ]
    for name, rows in arms.items():
        values = [rate(rows, s) for s in SUITES] + [rate(rows)]
        lines.append(f'| {labels[name]} | ' + ' | '.join(values) + ' |')
    lines.extend([
        '',
        'The two Goedel-Prover-V3 BF16 design workflows compile Lean to RTL through Sparkle. '
        'The extended math agent uses the archived selections. Plan and review reuses the completed '
        'VerilogEval run and adds the other three suites.',
    ])
    if 'lean' in arms:
        gained, lost, p = paired_test(arms['python'], arms['lean'])
        delta = 100 * (gained - lost) / len(arms['lean'])
        lines.extend(['', '## Changing the reference agent', ''])
        if verilog == 'Qwen3.5-9B':
            lines.extend([
                'The paired experiment used ChipMATE prompts and cross-verification policy with '
                'base Qwen3.5-9B for Verilog and Python because the fine-tuned ChipMATE weights '
                'were unavailable.',
                '',
            ])
        lines.extend([
            f'With {verilog} generating Verilog, the Lean reference gained {gained} tasks and '
            f'lost {lost} relative to Python. The combined change was {delta:+.2f} percentage points '
            f'(two-sided exact McNemar p = {p:.4g}).',
            '',
            'Both the reference language and model changed. This comparison measures their joint '
            'effect on a single run per task. Agreement between the two agents does not count as a '
            'benchmark pass.',
        ])
    lines.extend([
        '',
        '## VerilogEval V2 cross-check',
        '',
        'The main table uses ChipMATE simulation. These rates use the '
        f'[NVlabs testbenches](https://github.com/NVlabs/verilog-eval/tree/{NV_REV}/dataset_spec-to-rtl) '
        'on the same 156 tasks and selected designs. They are reported separately.',
        '',
        '| Workflow | NVlabs VerilogEval V2 |',
        '|---|---:|',
    ])
    for name, rows in upstream.items():
        lines.append(f'| {labels[name]} | {rate(rows)} |')
    lines.extend(['', '[Task-level verdicts](tasks.csv) use the suffix `_nvlabs` for supplemental scores.', ''])
    return '\n'.join(lines)


def export(root, out, paired):
    arms, upstream, models = collect(root, paired)
    columns = {**arms, **{k+'_nvlabs': v for k, v in upstream.items()}}
    stream = io.StringIO()
    writer = csv.writer(stream, lineterminator='\n')
    writer.writerow(['task', *columns])
    for task in sorted(arms['plan']):
        writer.writerow([task, *(scores.get(task, '') for scores in columns.values())])
    report = markdown(arms, upstream, models)
    out.mkdir(parents=True, exist_ok=True)
    dest = out/'tasks.csv'
    if dest.exists() and not paired and 'lean' in dest.read_text().splitlines()[0].split(','):
        raise ValueError('Use --paired to preserve existing paired results')
    dest.write_text(stream.getvalue())
    (out/'RESULTS.md').write_text(report)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--paired', action='store_true', help='Include both reference agents')
    parser.add_argument('--out', type=Path, default=ROOT/'results/agent_study')
    args = parser.parse_args()
    print(export(ROOT, args.out, args.paired), end='')
