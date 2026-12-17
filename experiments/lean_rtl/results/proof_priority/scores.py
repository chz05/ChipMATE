"""Recompute the proof-priority ablation from published selections and grades."""
from collections import Counter
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parents[1]))
from results.arbitration import scores as prior
from results.arbitration.scores import SIZES, require, sha, delta, load_csv

PARENT_MANIFEST = '535809574c3a04bcc3bbcb15f0eed46b38b32dc4c7b3290485b653bf79d8a153'
ARMS = {'baseline': 'Original V+P', 'pool': 'Previous pool arbitration',
        'witness': 'Pool with counterexample + proof', 'relaxed': 'Pool with proof alone allowed',
        'combined': 'Previous arbitration + earlier repairs',
        'new': 'Counterexample + proof with earlier repairs',
        'wide': 'Proof alone allowed with earlier repairs'}


def join(choice, old, previous, slot):
    require(choice['task'] == old['task'] == previous['task'] == slot['task'])
    require(choice['native'] == slot['native'])
    outcomes = slot['outcomes'].split('|')
    native = int(choice['native'])
    indices = []
    for part in choice['eligible'].split('|') if choice['eligible'] else []:
        require(re.fullmatch(r'[0-8]:(direct|induction)', part))
        i = int(part[0])
        require(i < len(outcomes) and i != native and i not in indices
                and outcomes[i] != 'no_submission')
        indices.append(i)
    kind = choice['witness']
    require(kind in ('none', 'comb', 'step', 'trace'))
    if indices:
        require(old['gate'] == 'proved' and old['law'] != 'conflict' and
                len(indices) <= int(old['proved']) and
                choice['original_status'] not in ('unchecked', 'proved'))
        require((kind != 'none') == (choice['original_status'] == 'counterexample'))
    else:
        require(kind == 'none')
    expected = {'witness': indices[0] if kind != 'none' else native,
                'relaxed': indices[0] if indices else native,
                'first': min(indices) if kind != 'none' else native}
    row = {k: old[k] for k in ('task', 'baseline', 'pool', 'combined')}
    for name, index in expected.items():
        require(choice[name+'_pick'] == str(index), 'Unjustified selection')
        row[name] = outcomes[index]
    for name, method in [('new', 'witness'), ('wide', 'relaxed')]:
        row[name] = previous['final'] if previous['replaced'] == '1' else row[method]
    return row


def analyze():
    freeze = json.loads((ROOT/'freeze.json').read_text())
    require(sha(ROOT.parents[1]/'proof_priority.py') == freeze['selector'])
    choices = load_csv(ROOT/'choices.csv', freeze['choices'])
    manifest = prior.ROOT/'manifest.json'
    require(sha(manifest) == PARENT_MANIFEST)
    cfg = json.loads(manifest.read_text())
    require(freeze['parent'] == cfg['frozen'] and freeze['audit'] == cfg['audit'])
    old = load_csv(prior.ROOT/'tasks.csv', cfg['csv'])
    prior.analyze(old)
    previous, slots = prior.controls()
    choices_by_key = {c['task']: c for c in choices}
    require(len(choices) == freeze['tasks'] == len(old) and choices_by_key.keys() == slots.keys())
    rows = []
    for row in old:
        k = row['task']
        rows.append(join(choices_by_key[k], row, previous[k], slots[k]))
    stats = {}
    for suite in [*SIZES, 'all']:
        group = [r for r in rows if suite == 'all' or r['task'].startswith(suite+'/')]
        counts = {name: sum(r[name] == 'pass' for r in group) for name in (*ARMS, 'first')}
        stats[suite] = dict(tasks=len(group), passed=counts,
                            pool_delta=delta(group, 'pool', 'witness'),
                            combined_delta=delta(group, 'combined', 'new'),
                            new_vs_vp=delta(group, 'baseline', 'new'),
                            relaxed_delta=delta(group, 'witness', 'relaxed'),
                            first_delta=delta(group, 'witness', 'first'))
    stats['all']['changes'] = dict(Counter(c['witness'] for c in choices if c['eligible']))
    stats['all']['ranking_changes'] = sum(c['first_pick'] != c['witness_pick'] for c in choices)
    return stats


def table(stats):
    lines = ['| Selection | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP | Overall |',
             '|---|---:|---:|---:|---:|---:|']
    for key, method in ARMS.items():
        rates = [stats[s]['passed'][key]/stats[s]['tasks'] for s in [*SIZES, 'all']]
        lines.append('| ' + ' | '.join([method] + [f'{rate:.2%}' for rate in rates]) + ' |')
    return '\n'.join(lines)


if __name__ == '__main__':
    stats = analyze()
    summary = ROOT/'summary.json'
    if sys.argv[1:] == ['--write'] and not summary.exists():
        summary.write_text(json.dumps(stats, indent=2) + '\n')
    require(json.loads(summary.read_bytes()) == stats, 'Summary changed')
    report = ROOT/'README.md'
    if report.exists():
        require(table(stats) in report.read_text(), 'Table differs')
    print(table(stats))
