"""Reconstruct paired selections without running any inference, code or simulation.

Check records are inputs to the audit. Their aggregate counts and saved mismatch
examples can be checked for consistency, but only re-simulation can confirm the
underlying outputs. Retain trace_sha256 to detect later changes to raw records.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path

import paired_agents as pair
from paired_agents import feedback, lean_reference, prompts, sim


def require(condition, message):
    if not condition:
        raise ValueError(message)


def canonical(obj):
    return json.dumps(obj, allow_nan=False, sort_keys=True, separators=(',', ':'))


def digest(code):
    return sha256(code.encode()).hexdigest()


class Archive:
    def __init__(self, out):
        self.out = out
        self.files = {}

    def read(self, path, raw=False):
        data = path.read_bytes()
        self.files[path.relative_to(self.out).as_posix()] = sha256(data).hexdigest()
        return data if raw else json.loads(data)

    def verify_files(self, data):
        # Ignore separate benchmark evaluation folders and scoring metadata.
        suites = {k.split('/')[0] for k in data}
        for arm in pair.ARMS:
            root = self.out/arm
            tasks = {f'{s}/{p.name}' for s in suites for p in (root/s).iterdir()}
            require(tasks == data.keys(), f'Unexpected task directories at {root}')
            for key in data:
                for p in (root/key).rglob('*'):
                    if p.is_file():
                        require(p.relative_to(self.out).as_posix() in self.files,
                                f'Unaccounted file at {p}')


def responses(archive, folder, role, model, prompt, seed, stats):
    result = []
    for i in range(3):
        path = folder/f'{role}{i}.json'
        row = archive.read(path)
        payload = dict(model=pair.MODELS[model][0], messages=[dict(role='user', content=prompt)],
                       temperature=1., top_p=.95, max_tokens=4096, seed=seed+i)
        if model in ('L', 'Q'):
            payload['chat_template_kwargs'] = {'enable_thinking': False}
        require(set(row) == {'payload', 'content', 'finish', 'tokens'}
                and canonical(row['payload']) == canonical(payload)
                and type(row['tokens']) is int and 0 <= row['tokens'] <= 4096
                and row['finish'] in ('stop', 'length') and isinstance(row['content'], str),
                f'Invalid prompt, payload or response at {path}')
        stats[role+'_calls'] += 1
        stats[role+'_tokens'] += row['tokens']
        stats[role+'_truncated'] += row['finish'] == 'length'
        result.append(row['content'])
    return result


def check_pair(archive, path, signals, code, ref, stats):
    record = archive.read(path)
    require(set(record) == {'verilog', 'reference', 'outcome'}
            and record['verilog'] == digest(code) and record['reference'] == digest(ref),
            f'Extraction mismatch at {path}')
    row = record['outcome']
    stats['v_empty'] += not code
    stats['r_empty'] += not ref
    if not code or not ref:
        require(row == dict(match_rate=0., meta_error='invalid extracted code', mismatches=[]),
                f'Invalid extraction verdict at {path}')
        return row, 'meta_error'
    fields = {'sv_error', 'py_error', 'match_rate', 'mismatches', 'num_tests'}
    require(fields <= set(row) and row['num_tests'] == 1000, f'Bad check fields at {path}')
    errors = [name for name in ('sv_error','py_error') if row[name] is not None]
    if errors:
        require(len(errors) == 1 and set(row) == fields and isinstance(row[errors[0]], str)
                and row[errors[0]] and row['match_rate'] == 0. and row['mismatches'] == [],
                f'Invalid execution failure at {path}')
        stats['v_failed' if errors[0]=='sv_error' else 'r_failed'] += 1
        return row, errors[0]
    outputs = dict(signals.outputs)
    total = 1000*len(outputs)
    misses = row.get('mismatched')
    require(set(row) == fields | {'total_checks', 'mismatched'} and row['total_checks'] == total
            and type(misses) is int and 0 <= misses <= total and row['match_rate'] == 1-misses/total
            and len(row['mismatches']) == min(5, misses), f'Bad agreement counts at {path}')
    previous = -1
    for position, ex in enumerate(row['mismatches']):
        i, name = ex['test'], ex['signal']
        v, r = ex['verilog'], ex['python']
        require(set(ex) == {'test','signal','verilog','python','inputs'}
                and type(i) is int and 0 <= i < 1000 and name in outputs
                and ex['inputs'] == signals.rows[i+signals.offset]
                and (v is None or type(v) is int and 0 <= v < 2**outputs[name] and v != r)
                and (r is None or type(r) is int), f'Invalid mismatch example at {path}')
        index = i*len(outputs) + list(outputs).index(name)
        require(previous < index <= total-misses + position,
                f'Bad mismatch order at {path}')
        previous = index
    stats['compared_pairs'] += 1
    return row, None


def shared_verilog(left, right, folder):
    """The same simulated RTL result backs both arms on the first turn."""
    for a, b in zip(left, right):
        if a.get('meta_error') or b.get('meta_error'):
            continue  # No simulation was consumed by at least one arm.
        require(a['sv_error'] == b['sv_error'], f'Inconsistent first RTL error at {folder}')
        values = {(m['test'],m['signal']): m['verilog'] for m in a['mismatches']}
        for m in b['mismatches']:
            key = (m['test'],m['signal'])
            require(key not in values or values[key] == m['verilog'],
                    f'Inconsistent first RTL output at {folder}')


def submission(archive, folder, frozen, code, **fields):
    path = folder/'Design.sv'
    expected = dict(fields, design=digest(code) if code else None)
    require(canonical(archive.read(folder/'choice.json')) == canonical(expected)
            and canonical(frozen) == canonical(expected), f'Wrong frozen selection at {folder}')
    require(archive.read(path, raw=True) == code.encode() if code else not path.exists(),
            f'Unexpected submitted bytes at {folder}')


def task(archive, key, row, roles, frozen, counts):
    question = row['question'].strip()+'\n\nRequired module interface:\n'+row['header'].strip()
    signals = [sim.stimuli(row['header'], 42)]
    first = archive.out/'first'/key
    shared = responses(archive, first, 'v', roles['verilog'],
                       prompts.build_v_prompt(question, 0, [], ''), 42, counts['first'])
    initial = [sim.prepare_dut(prompts.extract_verilog(s), signals[0].top) for s in shared]
    submission(archive, first, frozen['first'][key], initial[0])
    counts['first']['no_design'] += not initial[0]

    shared_checks = None
    for arm in ('python','lean'):
        stats = counts[arm]
        base = archive.out/arm/key
        vprev = rprev = vmsg = rmsg = ''
        hist, winners = [], []
        compared = stats['compared_pairs']
        for t in range(3):
            if t == len(signals):
                signals.append(sim.stimuli(row['header'], 42+t))
            x = signals[t]
            folder = base/f'turn_{t}'
            codes = initial
            if t:
                prompt = prompts.build_v_prompt(question, t, [vprev], vmsg)
                raw = responses(archive, folder, 'v', roles['verilog'], prompt, 42+3*t, stats)
                codes = [sim.prepare_dut(prompts.extract_verilog(s), x.top) for s in raw]
            if arm == 'python':
                prompt = prompts.build_p_prompt(question, t, [rprev], rmsg)
                extract = prompts.extract_python
            else:
                prompt = lean_reference.build_prompt(question, x.inputs, x.outputs, t, rprev, rmsg)
                extract = lean_reference.extract
            refs = [extract(s) for s in responses(archive, folder, 'r', roles[arm], prompt,
                                                  51+3*t, stats)]
            results, errors = zip(*(check_pair(archive, folder/str(i)/'check.json', x,
                                               codes[i], refs[i], stats) for i in range(3)))
            if t == 0:
                if shared_checks is not None:
                    shared_verilog(shared_checks, results, first)
                shared_checks = results
            rates = [r['match_rate'] for r in results]
            # Positive ties use the earliest index. Upstream uses index -1 when all scores are zero.
            best = max(rates)
            i = rates.index(best) if best else 2
            hist.append(dict(picked=i, rates=rates, errors=list(errors)))
            winners.append((best, [t,i], codes[i]))
            if best == 1.:
                break
            vprev, rprev = codes[i] or vprev, refs[i] or rprev
            vmsg = feedback.format_v_feedback(results[i])
            rmsg = feedback.format_p_feedback(results[i])
            if arm == 'lean':
                vmsg, rmsg = vmsg.replace('Python','Lean'), rmsg.replace('Python','Lean')

        # Among turn winners, strict improvement keeps the first global maximum.
        # With no positive score use the last usable turn winner, if present.
        best, picked, code = max(winners, key=lambda w:w[0])
        if best == 0:
            best = -1.
            picked, code = next(((k,v) for _,k,v in reversed(winners) if v), (None,''))
        submission(archive, base, frozen[arm][key], code, selected=picked, history=hist, best=best)
        stats['turns'] += len(hist)
        stats['perfect'] += best == 1.
        stats['no_reference_success'] += compared == stats['compared_pairs']
        stats['all_zero'] += best < 0
        stats['no_design'] += not code


def audit(out):
    data = pair.public()  # Verifies every question and port declaration against archived hashes.
    archive = Archive(out)
    if 'LEAN_BIN' not in os.environ:
        raise ValueError('Set LEAN_BIN to the same toolchain binary used by paired_agents.py')
    tags = {arm: archive.read(out/arm/'manifest.json') for arm in pair.ARMS}
    config = pair.config(data, tags['first']['roles']['verilog']=='Q')
    require((config['seed'], config['pairs'], config['turns'], config['stimuli']) == (42,3,3,1000),
            'Unexpected paired protocol')
    frozen = {}
    # The first pool accounts for the shared V requests once, outside the two repair arms.
    counts = {arm: Counter() if arm == 'first' else Counter(v_failed=0, r_failed=0, compared_pairs=0)
              for arm in pair.ARMS}
    for arm in pair.ARMS:
        record = archive.read(out/arm/'frozen.json')
        require(canonical(tags[arm]) == canonical(dict(config,arm=arm))
                and set(record) == {'tasks','manifest_sha256'}
                and record['manifest_sha256'] == archive.files[arm+'/manifest.json']
                and record['tasks'].keys() == data.keys(), f'Bad manifest or frozen task set at {arm}')
        frozen[arm] = record['tasks']
    for key, row in sorted(data.items()):
        task(archive, key, row, config['roles'], frozen, counts)
    archive.verify_files(data)
    calls = sum(c['v_calls']+c['r_calls'] for c in counts.values())
    tokens = sum(c['v_tokens']+c['r_tokens'] for c in counts.values())
    return dict(tasks=len(data), roles=config['roles'], calls=calls, tokens=tokens, **counts,
                trace_sha256=digest(canonical(archive.files)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=pair.BASE)
    args = parser.parse_args()
    print(json.dumps(audit(args.out.resolve()),sort_keys=True))
