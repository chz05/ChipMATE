"""Separate more attempts to compile a first design from more repairs after a mismatch."""
import argparse
import json
import scores

HERE = scores.HERE
MARKER = '<!-- property-budget-stages -->'


def stage_prefix(requests, builds, repairs):
    start = next(i for i, call in enumerate(requests) if 'stage' in call)
    stop = start + builds
    for n, call in enumerate(requests[start:stop], start):
        if call['stage'] == 'rtl':
            stop = n + 1 + repairs
            break
    return requests[:stop]


def grids(original, extra):
    data = scores.compute(original, extra)
    index = {(r['model'], r['task']): r for r in extra}
    result = {}
    for model in scores.EXTENDED:
        tasks = [r for r in original if r['model'] == model]
        full = {r['task']: scores.trajectory(r, index[model, r['task']]) for r in tasks}
        base = {r['task']: scores.trajectory(r) for r in tasks}
        _, before = scores.snapshot(base, 10)
        result[model] = {}
        for builds in range(1, 9):
            for repairs in range(10):
                limited = {k: (stage_prefix(path, builds, repairs), verdicts)
                           for k, (path, verdicts) in full.items()}
                row, passed = scores.snapshot(limited, 3 + builds + repairs)
                if (builds, repairs) in ((3, 4), (8, 9)):
                    policy, cap = ('original', '10') if builds == 3 else ('extended', '20')
                    expected = data[policy][model][cap]
                    scores.require(all(expected[k] == v for k, v in row.items()), 'Endpoint changed')
                    if builds == 3:
                        scores.require(before == passed, 'Baseline selection changed')
                row.update(builds=builds, repairs=repairs, max_calls=3 + builds + repairs,
                           gained=len(passed-before), lost=len(before-passed))
                result[model][f'{builds}+{repairs}'] = row
    return result


def table(data):
    lines = ['| Build cap | Repair cap | Max calls | ' + ' | '.join(scores.EXTENDED.values()) + ' |',
             '|' + '---:|' * (3+len(scores.EXTENDED))]
    for b, r in ((3, 0), (3, 4), (3, 9), (8, 0), (8, 4), (8, 9)):
        values = [f"{data[m][f'{b}+{r}']['rate']:.2%}" for m in scores.EXTENDED]
        lines.append('| ' + ' | '.join([str(b), str(r), str(3+b+r), *values]) + ' |')
    return '\n'.join(lines)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    scores.report(check=True)
    data = grids(scores.read(scores.base.HERE/'tasks.json'), scores.read(HERE/'tasks.json'))
    display = table(data)
    report = HERE/'README.md'
    archive = HERE/'allocation.json'
    sections = report.read_text().split(MARKER)
    scores.require(len(sections) == 3, 'Missing allocation table markers')
    if args.write:
        sections[1] = '\n\n' + display + '\n\n'
        report.write_text(MARKER.join(sections))
        archive.write_text(json.dumps(data, indent=2)+'\n')
    scores.require(scores.read(archive) == data and sections[1].strip() == display, 'Stale allocation data')
    print(display)
