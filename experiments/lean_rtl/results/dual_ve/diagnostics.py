"""Recompute additional aggregate diagnostics from the private frozen run."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / 'runs/dual_ve'


def load(path):
    return json.loads(path.read_bytes())


def compute(root):
    tasks = load(root/'frozen.json')['tasks']
    counts = Counter()
    for key, task in tasks.items():
        work = root/'work'/key
        for path, digest in task['artifacts'].items():
            if sha256((work/path).read_bytes()).hexdigest() != digest:
                raise ValueError('Frozen artifact changed')
        requests = [load(p) for p in work.glob('*/*.json')]
        counts['calls'] += len(requests)
        counts['generation_limit'] += sum(r['finish']=='length' for r in requests)
        if task['verified']:
            counts['changed_verified_rtl'] += int(task['first'] != task['verified'])
            i = max(r['index'] for r in task['history'] if r.get('self_check'))
            source = (work/str(i)/'Spec.lean').read_text()
            spec, law = source.split('def spec ')[1].split('def law ')
            if ''.join(spec.split()) == ''.join(law.split('example')[0].split()):
                counts['identical_spec_and_law_among_proved'] += 1
        last = task['history'][-1]
        if 'spec_error' not in last:
            continue
        folder = work/str(last['index'])
        replies = {k:load(folder/(k+'.json')) for k in ('spec','law','boundary')}
        err = last['spec_error']
        counts['last_spec_check_failed'] += 1
        if any(ans['finish']=='length' for ans in replies.values()):
            counts['limit_among_last_spec_failures'] += 1
        if err.startswith('Specification cannot'):
            counts['unsupported'] += 1
        elif 'Expected a BitVec expression' in err:
            counts['no_single_expression'] += 1
            if any(replies[k]['content'].count('```')>2 for k in ('law','spec')):
                counts['extra_fences_among_missing_expressions'] += 1
        elif any(tag in err for tag in ('JSON','packed integer','per output','out of range')):
            counts['boundary_format'] += 1
            if 'module ' in replies['boundary']['content']:
                counts['module_text_among_boundary_errors'] += 1
        else:
            counts['other_spec_error'] += 1
    return dict(counts)


if __name__ == '__main__':
    print(json.dumps(compute(ROOT), indent=2, sort_keys=True))
