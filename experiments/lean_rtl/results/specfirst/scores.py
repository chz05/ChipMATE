"""Recompute the published rates and transitions using only sanitized CSVs."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
PREVIOUS = ROOT.parent/'guarded_cegis'/'tasks.csv'
PREVIOUS_SHA = 'c335d63a63ba31d2911a6bd69fbacd813b79155a328a1c2e70ae9f522cd8863b'
SIZES = {'vev2':156, 'rtllm':33, 'chipbench':30, 'cvdp':78}
METHODS = ('baseline', 'previous', 'final')
HEAD = ('task', *METHODS, 'initial', 'gate', 'spec_calls', 'attempts', 'replaced', 'proofs', 'reason')
GATES = ('proved', 'conflict', 'unknown', 'missing', 'reset_conflict')
REASONS = ('spec_gate', 'missing_pair', 'no_native', 'no_partner', 'reset_conflict',
           'no_witness', 'conflicting_specs', 'exhausted', 'context', 'veto', 'accepted')
OUTCOMES = ('pass', 'mismatch', 'timeout', 'compile_fail', 'tb_incompat', 'simulation_fail',
            'simulation_error', 'run_fail', 'bad_output', 'no_submission', 'compile_timeout', 'run_timeout')


def require(ok):
    if not ok:
        raise ValueError('Inconsistent specification-first results')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def previous():
    require(sha(PREVIOUS) == PREVIOUS_SHA)
    with PREVIOUS.open() as f:
        return {r['task']:r for r in csv.DictReader(f)}


def validate(r, old):
    require(tuple(r) == HEAD and r['baseline'] == old['baseline'] and r['previous'] == old['witness'])
    require(all(r[m] in OUTCOMES for m in METHODS))
    require(r['initial'] in GATES and r['gate'] in GATES and r['reason'] in REASONS)
    require(r['spec_calls'].isascii() and r['spec_calls'].isdecimal() and r['attempts'] in ('0','1','2','3'))
    require(r['proofs'] in ('', 'direct', 'induction'))
    require(r['replaced'] in ('0','1') and (r['replaced'] == '1') == (r['reason'] == 'accepted'))
    if r['gate'] != 'proved':
        require(r['reason'] == 'spec_gate' and r['attempts'] == '0' and not r['proofs'])
    if r['replaced'] == '1':
        require(r['proofs'] and r['gate'] == 'proved')
    else:
        require(r['baseline'] == r['final'])


def delta(group, old, new):
    return dict(gained=[r['task'] for r in group if r[old] != 'pass' and r[new] == 'pass'],
                lost=[r['task'] for r in group if r[old] == 'pass' and r[new] != 'pass'])


def analyze(rows):
    control = previous()
    require(len(rows) == len(control) == sum(SIZES.values()) and
            {r['task'] for r in rows} == control.keys() and
            Counter(r['task'].split('/')[0] for r in rows) == SIZES)
    for r in rows:
        validate(r, control[r['task']])
    stats = {}
    for name in [*SIZES, 'all']:
        group = [r for r in rows if name == 'all' or r['task'].startswith(name+'/')]
        n = len(group)
        stats[name] = summary = dict(n=n)
        for method in METHODS:
            count = sum(r[method] == 'pass' for r in group)
            summary[method] = dict(passed=count, rate=count/n, **delta(group, 'baseline', method))
        summary['vs_previous'] = delta(group, 'previous', 'final')
        summary['initial'] = dict(Counter(r['initial'] for r in group))
        summary['gate'] = dict(Counter(r['gate'] for r in group))
        summary['conflicts_resolved'] = [r['task'] for r in group
                                         if r['initial'] == 'conflict' and r['gate'] == 'proved']
        for field in ('spec_calls', 'attempts', 'replaced'):
            summary[field] = sum(int(r[field]) for r in group)
    return stats


def table(stats):
    lines = ['| Method | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP | Overall |',
             '|---|---:|---:|---:|---:|---:|']
    for m, label in zip(METHODS, ('Original V+P', 'Guarded repair with witness exception',
                                  'Specification-first repair'), strict=True):
        rates = [f"{stats[s][m]['rate']:.2%}" for s in [*SIZES, 'all']]
        lines.append('| '+' | '.join([label, *rates])+' |')
    return '\n'.join(lines)


if __name__ == '__main__':
    manifest = json.loads((ROOT/'manifest.json').read_text())
    require(manifest['previous'] == PREVIOUS_SHA and manifest['csv'] == sha(ROOT/'tasks.csv'))
    with (ROOT/'tasks.csv').open() as f:
        stats = analyze(list(csv.DictReader(f)))
    require(stats == json.loads((ROOT/'summary.json').read_text()))
    if (ROOT/'README.md').exists():
        require(table(stats) in (ROOT/'README.md').read_text())
    print(table(stats))
