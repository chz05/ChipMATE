"""After scoring only, check how many reported discrepancies had the right target."""
import argparse
from collections import Counter
from pathlib import Path
import re

import bench_vev2
from property_audit import audit
from property_pilot import DEFAULT, read, seal, sha
from property_vectors import fix_prompt
from spec_variants import clean_spec
import rtlflow as rtl


def audit_feedback(root):
    if not (root/'scores.json').exists() or not (root/'reference_check.json').exists():
        raise ValueError('Score all frozen designs first')
    scores = read(root/'scores.json')
    variants = read(root/'variants.json')
    claims = read(root/'properties.json')
    contracts = read(root/'contracts.json')
    checks = {'properties.json': variants['properties'], 'pilot.json': variants['pilot'],
              'contracts.json': variants['contracts']}
    if set(scores) != set(claims) or any(sha(root/k) != h for k, h in checks.items()):
        raise ValueError('Changed inputs for post-hoc audit')
    tasks = {t['id']:t for t in bench_vev2.tasks() if t['id'] in claims}
    data, initial = {}, {}
    for arm, group in (('original', read(root/'pilot.json')), ('structured', variants)):
        data[arm], initial[arm] = {}, {}
        for k, trace in group['arms'][arm].items():
            task = tasks[k]
            io = rtl.interface(task['header'])
            spec = task['question']
            if arm == 'structured':
                spec = contracts[k]['text'] or clean_spec(spec)
            totals = Counter()
            calls = trace['calls']
            if trace['first'] is not None and claims[k]['cases']:
                folder = root/k/arm/str(trace['first'])
                lean = read(folder/'check.json')
                if lean['status'] != 'unknown':
                    # Compare the initial design to the reference on all proposed points.
                    actual_cases = [dict(inputs=c['inputs'], expected=[
                        y if target is not None else None
                        for y, target in zip(values, c['expected'], strict=True)])
                        for c, values in zip(claims[k]['cases'], lean['actual'], strict=True)]
                    out = audit(task, io, actual_cases, root/'evaluation'/k/arm/'diagnostic')
                    initial[arm][k] = {f:out[f] for f in ('matched', 'mismatched', 'unknown')}
            for i, call in enumerate(calls):
                if call.get('check') != 'fail' or i+1 == len(calls):
                    continue
                where = root/k/arm/str(call['seed'])
                actual = read(where/'check.json')['actual']
                masked, examples = [], []
                for case, values in zip(claims[k]['cases'], actual, strict=True):
                    targets = []
                    for t, (target, observed) in enumerate(zip(case['expected'], values, strict=True)):
                        use = len(examples) < 2 and target is not None and target != observed
                        if use:
                            examples.append(dict(inputs=case['inputs'][:t+1], cycle=t,
                                                 expected=target, observed=observed))
                        targets.append(target if use else None)
                    masked.append(dict(inputs=case['inputs'], expected=targets))
                expected = fix_prompt(rtl.prompt(spec, io), read(where/'response.json')['content'], io, examples)
                sent = root/k/arm/str(calls[i+1]['seed'])/'prompt.txt'
                if not examples or sent.read_text() != expected or sha(sent) != calls[i+1]['prompt']:
                    raise ValueError('Could not reconstruct the feedback prompt')
                audit_folder = root/'evaluation'/k/arm/'feedback'
                comparison = audit(task, io, masked, audit_folder)
                totals['messages'] += 1
                for field in ('matched', 'mismatched', 'unknown'):
                    totals[field] += comparison[field]
                if comparison['matched']:
                    totals['messages_with_supported_target'] += 1
                # Exported RTL may start with X even when the Lean model has an initial value.
                design = where/'Design.sv'
                if sha(design) != call['design']:
                    raise ValueError('Changed generated RTL')
                source = re.sub(r'\bmodule\s+\w+', 'module RefModule', design.read_text(), count=1)
                observed = [dict(inputs=case['inputs'], expected=[v if x is not None else None
                            for x, v in zip(case['expected'], values, strict=True)])
                            for case, values in zip(masked, actual, strict=True)]
                rtl_check = audit({'ref': source}, io, observed, audit_folder)
                for field in ('matched', 'mismatched', 'unknown'):
                    totals['rtl_' + field] += rtl_check[field]
            data[arm][k] = dict(totals)
        print(arm, sum((Counter(t) for t in data[arm].values()), Counter()))
    seal(root/'feedback.json', data)
    seal(root/'initial_outputs.json', initial)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=DEFAULT)
    audit_feedback(parser.parse_args().out)
