"""Compare the matched first choice, Goedel and Inkling using one RTL submission per task."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import io
import json
from pathlib import Path

import chipmate_v_report as previous
import study_summary as study

ROOT = Path(__file__).resolve().parent
DEST = ROOT / 'results/inkling_pair'
BASE = ROOT / 'results/chipmate_v_compat/tasks.csv'
BASE_SHA = '08e9aec095341ea81eefa41a3eb8aea4490eff4d90319a9aa6177905b4fdce1a'
COLUMNS = ('task', 'first', 'goedel', 'inkling', 'turns', 'exact_agreement')


def baseline():
    rows = csv.DictReader(io.StringIO(study.checked(BASE, BASE_SHA).decode()))
    records = {r['task']: (r['chipmate_v_first'], r['chipmate_v_lean']) for r in rows}
    if Counter(k.split('/')[0] for k in records) != previous.SIZES:
        raise ValueError('Unexpected baseline inventory')
    return records


def first_round(exp, choices):
    """Compare matched prompts and record whether the trajectory ever found a positive score."""
    old_root = exp.compat.OUT / 'lean'
    new_root = exp.OUT / 'lean'
    old = previous.load(old_root / 'frozen.json')['tasks']
    output = []
    for key in sorted(choices):
        row = dict(task=key)
        expected = None
        for tag, root, tasks in [('goedel', old_root, old), ('inkling', new_root, choices)]:
            answers = [previous.load(root / key / 'turn_0' / f'r{i}.json') for i in range(3)]
            requests = [{k: v for k, v in a['payload'].items()
                         if k not in ('model', 'chat_template_kwargs', 'reasoning_effort')}
                        for a in answers]
            if expected is not None and requests != expected:
                raise ValueError('Starting Lean requests differ')
            expected = requests
            row[tag+'_length'] = sum(a['finish'] == 'length' for a in answers)
            row[tag+'_empty'] = sum(not a['content'] for a in answers)
            row[tag+'_fallback'] = int(tasks[key]['best'] < 0)
        output.append(row)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=output[0], lineterminator='\n')
    writer.writeheader()
    writer.writerows(output)
    return buf.getvalue().encode()


def export():
    import inkling_pair as exp
    import inkling_compile_check as compiler
    from inkling_pair import pair, run, OUT
    with exp.adapter():
        data = pair.public()
        exp.verify_pool(OUT / 'first', data)
        run.verify(OUT, data, exp.config(data))
    first = previous.load(OUT / 'first/frozen.json')['tasks']
    if first != previous.load(exp.compat.OUT / 'first/frozen.json')['tasks']:
        raise ValueError('First submissions changed')
    root = OUT / 'lean'
    choices = previous.load(root / 'frozen.json')['tasks']
    grades = previous.checked_grades(root, choices, pair.sha(root / 'frozen.json'))
    check_path = root / 'compiler_check.json'
    if check_path.exists():
        check = previous.load(check_path)
        check_log = root / 'evaluation' / compiler.TASK / 'cvdp.log'
        if (check['task'] != compiler.TASK or check['design_sha256'] != choices[compiler.TASK]['design']
                or check['log_sha256'] != pair.sha(check_log)
                or check['script_sha256'] != pair.sha(Path(compiler.__file__))
                or check['diagnostics'] != compiler.diagnose((root / compiler.TASK / 'Design.sv').read_text())
                or check['outcome'] != 'compile_fail' or grades[compiler.TASK] != check['outcome']):
            raise ValueError('Compiler crash review differs')
    rows = []
    for key, (start, old) in sorted(baseline().items()):
        record = choices[key]
        rows.append(dict(task=key, first=start, goedel=old, inkling=grades[key],
                         turns=len(record['history']), exact_agreement=int(record['best'] == 1)))
    return rows, first_round(exp, choices)


def summarize(rows):
    base = baseline()
    if [r['task'] for r in rows] != sorted(base):
        raise ValueError('Unexpected tasks')
    for r in rows:
        if (set(r) != set(COLUMNS) or base[r['task']] != (r['first'], r['goedel'])
                or r['inkling'] not in previous.STATUSES or r['turns'] not in (1, 2, 3)
                or r['exact_agreement'] not in (0, 1)
                or (r['turns'] < 3 and not r['exact_agreement'])
                or (r['exact_agreement'] and r['inkling'] == 'no_submission')):
            raise ValueError('Inconsistent results')
    results = {}
    for suite in (*study.SUITES, 'combined'):
        group = [r for r in rows if suite == 'combined' or r['task'].startswith(suite+'/')]
        arms = {a: {r['task']: r[a] for r in group} for a in ('first', 'goedel', 'inkling')}
        gained, lost, p = study.paired_test(arms['goedel'], arms['inkling'])
        results[suite] = dict(tasks=len(group), rates={a: study.rate(v) for a, v in arms.items()},
                              gained_vs_goedel=gained, lost_vs_goedel=lost, paired_p=p,
                              outcomes=dict(Counter(arms['inkling'].values())),
                              pairs=sum(3*r['turns'] for r in group),
                              agreements=sum(r['exact_agreement'] for r in group),
                              passed_with_agreement=sum(r['exact_agreement'] for r in group
                                                        if r['inkling'] == 'pass'))
    return results


def diagnostic(raw):
    rows = list(csv.DictReader(io.StringIO(raw.decode())))
    fields = [f'{name}_{n}' for n in (4096, 8192) for name in ('length', 'empty', 'runnable')]
    if [r['task'] for r in rows] != sorted(k for k in baseline() if k.startswith('cvdp/')):
        raise ValueError('Unexpected CVDP diagnostic tasks')
    for row in rows:
        if set(row) != {'task', *fields} or any(row[f] not in ('0', '1') for f in fields):
            raise ValueError('Invalid CVDP diagnostic flag')
        for n in (4096, 8192):
            if row[f'empty_{n}'] == row[f'runnable_{n}'] == '1':
                raise ValueError('Empty output cannot be executable')
    return dict(sha256=sha256(raw).hexdigest(), tasks=len(rows),
                **{k: sum(int(r[k]) for r in rows) for k in fields})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--export', action='store_true', help='Verify private records and export')
    opts = parser.parse_args()
    if opts.export:
        rows, initial = export()
    else:
        initial = (DEST / 'first_round.csv').read_bytes()
        with (DEST / 'tasks.csv').open() as stream:
            rows = list(csv.DictReader(stream))
        for r in rows:
            for key in ('turns', 'exact_agreement'):
                r[key] = int(r[key])
    results = summarize(rows)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    raw = buf.getvalue().encode()
    counts = list(csv.DictReader(io.StringIO(initial.decode())))
    if [r['task'] for r in counts] != [r['task'] for r in rows]:
        raise ValueError('Mismatched response totals')
    totals = {}
    for tag in ('goedel', 'inkling'):
        for metric in ('length', 'empty', 'fallback'):
            key = tag+'_'+metric
            values = [int(r[key]) for r in counts]
            if not all(0 <= n <= (1 if metric == 'fallback' else 3) for n in values):
                raise ValueError('Unexpected response count')
            totals[key] = sum(values)
    doc = dict(first_round_sha256=sha256(initial).hexdigest(), counts=totals,
               baseline_sha256=BASE_SHA, tasks_sha256=sha256(raw).hexdigest(), results=results,
               cvdp_limit=diagnostic((DEST / 'cvdp_limit.csv').read_bytes()))
    files = {'tasks.csv': raw, 'first_round.csv': initial,
             'summary.json': (json.dumps(doc, indent=2)+'\n').encode()}
    for name, data in files.items():
        path = DEST / name
        if path.exists() and path.read_bytes() != data:
            raise ValueError(f'Archive differs at {name}')
    if opts.export:
        DEST.mkdir(exist_ok=True)
        for name, data in files.items():
            (DEST / name).write_bytes(data)
    else:
        for name, data in files.items():
            study.checked(DEST / name, sha256(data).hexdigest())
    for suite, result in results.items():
        print(suite, result['rates'], result['gained_vs_goedel'], result['lost_vs_goedel'])


if __name__ == '__main__':
    main()
