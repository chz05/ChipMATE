"""Check frozen ChipMATE-V + Goedel records and publish only task IDs, verdicts and counts."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

import study_summary as study

ROOT = Path(__file__).resolve().parent
OUT = ROOT/'runs/chipmate_v_lean'
DEST = ROOT/'results/chipmate_v_lean'
BASE = ROOT/'results/agent_study/tasks.csv'
BASE_SHA = '564fbe552e8c5f065ad26154bbb738e12ab03995b050697bf534a4ff42d0cd01'
SIZES = {s: n for s, (_, n) in study.SUITES.items()}
ARMS = ('qwen_lean', 'chipmate_v_lean', 'chipmate_v_first')
FIELDS = ('task', *ARMS, 'turns', 'attempts', 'exact_agreement')
NUMERIC = FIELDS[-3:]
STATUSES = study.FUNCTIONAL | {'no_submission'}


def baseline():
    records = list(csv.DictReader(StringIO(study.checked(BASE, BASE_SHA).decode())))
    grades = {r['task']: r['lean'] for r in records}
    if (len(grades) != len(records) or Counter(k.split('/')[0] for k in grades) != SIZES
            or not set(grades.values()) <= STATUSES):
        raise ValueError('Unexpected baseline tasks or verdicts')
    return grades


def audit(out, ids):
    """Rebuild the generation audit with the original read-only prompt and selection checks."""
    import chipmate_v_lean as run
    from legacy_inputs import _Archive

    data = run.pair.public()
    cfg = run.config(data)
    if (data.keys() != ids or cfg['roles'] != {'verilog': 'V', 'lean': 'L'}
            or cfg['checkpoints'] != {k: study.CHECKPOINTS[k] for k in 'VL'}
            or (cfg['pairs'], cfg['turns'], cfg['stimuli'], cfg['seed']) != (3, 3, 1000, 42)):
        raise ValueError('Unexpected tasks, models or sampling policy')
    archive = _Archive(out)
    frozen = {}
    for arm in ('first', 'lean'):
        root = out/arm
        manifest = archive.read(root/'manifest.json')
        record = archive.read(root/'frozen.json')
        if (run.canonical(manifest) != run.canonical(dict(cfg, arm=arm))
                or record['manifest_sha256'] != archive.files[arm+'/manifest.json']
                or record['tasks'].keys() != ids):
            raise ValueError('Wrong arm, settings or freeze')
        frozen[arm] = record['tasks']
    counts = Counter()
    for key, item in data.items():
        run.check_task(archive, key, item, frozen, counts)
    archive.verify_files(data)
    expected = dict(tasks=len(data), requests=dict(counts),
                    sha256=run.audit.digest(run.canonical(archive.files)))
    if run.canonical(load(out/'audit.json')) != run.canonical(expected):
        raise ValueError('Generation audit differs')
    return {a: (tasks, archive.files[a+'/frozen.json']) for a, tasks in frozen.items()}


def load(path):
    from legacy_inputs import _unique
    return json.loads(path.read_bytes(), object_pairs_hook=_unique)


def checked_grades(root, records, frozen):
    import study_score

    cfg = load(root/'scoring.json')
    doc = load(root/'scores.json')
    if (cfg != study_score.protocol(frozen, single=True, dataset=None)
            or doc['frozen_sha256'] != frozen):
        raise ValueError('Unexpected scoring protocol or freeze')
    # Also checks the scores.csv, scores.json, scoring.json and frozen.json hash chain.
    grades, upstream = study.scored(root, records.keys(), optional_nv=True)
    if upstream:
        raise ValueError('Unexpected upstream grades')
    for key, rec in records.items():
        grade = doc['tasks'][key]
        design = rec['design']
        if grade != dict(chipmate=grades[key], design_sha256=design,
                         selected_round=None, verilogeval=None):
            raise ValueError('Grade does not match frozen selection')
        path = root/'evaluation'/key/'verdict.json'
        if design:
            verdict = load(path)
            identity = dict(outcome=grades[key], design_sha256=design,
                            task_id=key.split('/')[1], scoring_sha256=doc['scoring_sha256'])
            if any(verdict[k] != v for k, v in identity.items()):
                raise ValueError('Stale evaluation cache')
        elif path.exists():
            raise ValueError('Evaluation for absent submission')
    summary = {}
    for suite in (*SIZES, 'combined'):
        group = [v for k, v in grades.items() if suite == 'combined' or k.startswith(suite+'/')]
        summary[suite] = dict(pass_rate=group.count('pass')/len(group), outcomes=dict(Counter(group)))
    if doc['summary'] != dict(chipmate=summary):
        raise ValueError('Recomputed grade totals differ')
    return grades


def export(out):
    base = baseline()
    arms = audit(out, base.keys())
    grades = {a: checked_grades(out/a, *arms[a]) for a in ('lean', 'first')}
    rows = []
    for key, before in sorted(base.items()):
        rec = arms['lean'][0][key]
        turns = len(rec['history'])
        rows.append(dict(task=key, qwen_lean=before, chipmate_v_lean=grades['lean'][key],
                         chipmate_v_first=grades['first'][key],
                         turns=turns, attempts=3*turns, exact_agreement=int(rec['best'] == 1)))
    return rows


def summarize(rows):
    base = baseline()
    if len(rows) != len(base) or [r['task'] for r in rows] != sorted(base):
        raise ValueError('Missing, duplicate or unexpected task')
    for r in rows:
        if (set(r) != set(FIELDS) or r['qwen_lean'] != base[r['task']]
                or any(r[a] not in STATUSES for a in ARMS)
                or any(type(r[k]) is not int for k in NUMERIC)
                or r['turns'] not in (1, 2, 3) or r['attempts'] != 3*r['turns']
                or r['exact_agreement'] not in (0, 1)
                or (r['turns'] < 3 and not r['exact_agreement'])
                or (r['exact_agreement'] and r['chipmate_v_lean'] == 'no_submission')):
            raise ValueError('Inconsistent verdict, attempts or agreement')
    summary = {}
    for suite in (*SIZES, 'combined'):
        group = [r for r in rows if suite == 'combined' or r['task'].startswith(suite+'/')]
        passed = {a: {r['task'] for r in group if r[a] == 'pass'} for a in ARMS}
        old, new, first = (passed[a] for a in ARMS)
        exact = {r['task'] for r in group if r['exact_agreement']}
        summary[suite] = dict(tasks=len(group), passed={a: len(passed[a]) for a in ARMS},
                              pass_rate={a: len(passed[a])/len(group) for a in ARMS},
                              outcomes={a: dict(Counter(r[a] for r in group)) for a in ARMS},
                              gained=sorted(new-old), lost=sorted(old-new),
                              gained_vs_first=sorted(new-first), lost_vs_first=sorted(first-new),
                              attempts=sum(r['attempts'] for r in group),
                              exact_agreement=len(exact), passed_with_exact_agreement=len(new & exact))
    return summary


def render(rows):
    stats = summarize(rows)
    buf = StringIO()
    writer = csv.DictWriter(buf, fieldnames=FIELDS, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    data = buf.getvalue().encode()
    summary = dict(baseline_sha256=BASE_SHA, tasks_sha256=sha256(data).hexdigest(),
                   checkpoints={k: study.CHECKPOINTS[k] for k in 'QVL'}, results=stats)
    return {'tasks.csv': data, 'summary.json': (json.dumps(summary, sort_keys=True, indent=2)+'\n').encode()}


def report(out, dest, *, write=False, public=False):
    if public:
        if write:
            raise ValueError('Writing requires a private audit')
        rows = list(csv.DictReader(StringIO((dest/'tasks.csv').read_text())))
        for r in rows:
            for field in NUMERIC:
                r[field] = int(r[field])
    else:
        rows = export(out.resolve())
    files = render(rows)
    if write:
        dest.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        if write:
            (dest/name).write_bytes(data)
        if (dest/name).read_bytes() != data:
            raise ValueError('Archive differs at '+name)
    return json.loads(files['summary.json'])['results']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=OUT, help='Private run root containing first/ and lean/')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--write', action='store_true', help='Audit and export both public files')
    mode.add_argument('--check', action='store_true', help='Compare with private records (default)')
    mode.add_argument('--public', action='store_true', help='Recompute published statistics using only public files')
    parser.add_argument('--compat',action='store_true',
                        help='Use with --public for the separately archived top-name run')
    args = parser.parse_args()
    if args.compat and not args.public:
        parser.error('Use chipmate_v_compat.py to verify or export private compatibility records')
    dest = DEST.with_name('chipmate_v_compat') if args.compat else DEST
    result = report(args.out, dest, write=args.write, public=args.public)
    for name, row in result.items():
        print(name, *(f"{a}={row['pass_rate'][a]:.2%}" for a in ARMS),
              f"gained={len(row['gained'])} lost={len(row['lost'])}")
