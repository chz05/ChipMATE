"""Two independent requests per public task, with bounded Lean checks before selection."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import fcntl
import os
import shutil
from pathlib import Path

import agent_a
import agent_review
import batch
import bench_vev2
import property_lean
import rtlflow as rtl
from property_vectors import failures, fix_prompt, parse_cases, property_prompt
from spec_variants import clean_spec, parse_structure, structure_prompt

COMB = (9, 16, 18, 20, 24, 27, 44, 51, 55, 72, 76, 87)
SEQ = (35, 38, 40, 41, 45, 54, 67, 86, 105, 107, 111, 115)
MODEL = batch.CHECKPOINTS['bf16']
DEFAULT = rtl.ROOT / 'runs' / 'property_pilot'
SCRIPTS = ('property_pilot', 'property_lean', 'property_vectors', 'spec_variants',
           'batch', 'client', 'rtlflow', 'agent_a', 'agent_review', 'bench_vev2', 'sparkle_tutorial')
read, sha = agent_a.read, agent_a.sha


def seal(path, value):
    if path.exists():
        if read(path) != value:
            raise ValueError(f'Frozen artifact changed at {path}')
    else:
        batch.write_json(path, value)


def public_inputs():
    tasks = {}
    for row in bench_vev2.tasks():
        key = row['id']
        num = int(key[4:7])
        if num in COMB + SEQ:
            io = rtl.interface(row['header'])
            if bool(io['clock']) != (num in SEQ) or key in tasks:
                raise ValueError(key)
            tasks[key] = (row['question'], io)
    if len(tasks) != 24:
        raise ValueError('Expected 24 distinct questions')
    return tasks


def manifest(tasks):
    sources = ('examples/verilogeval_v2.jsonl', 'paper_repro/vev2/vev2_framework.py',
               'paper_repro/vev2/spec_reword.py')
    return dict(benchmark_hashes={p: sha(bench_vev2.CHIP/p) for p in sources},
                simulators={p: sha(Path(shutil.which(p))) for p in ('iverilog', 'vvp')},
                checkpoint=asdict(MODEL), params=batch.SETTINGS, temperature=batch.TEMP['vev2'],
                compiler=rtl.TOOLCHAINS['sparkle'], design_seeds=[0, 1, 2], repair_seeds=[3, 4, 5, 6],
                property_seeds=[7, 8], structure_seed=9,
                questions={k: batch.digest(rtl.prompt(q, io).encode()) for k, (q, io) in tasks.items()},
                scripts={n: sha(rtl.ROOT / (n + '.py')) for n in SCRIPTS})


def ask(folder, msg, seed, calls, offline):
    folder.mkdir(exist_ok=True, parents=True)
    if offline and not (folder/'response.json').is_file():
        raise ValueError(f'Missing cached response {folder}')
    ans = batch.predict(msg, folder, 'vev2', seed, model=MODEL.model)
    usage = ans['usage']
    if usage['completion_tokens'] > 8192 or usage['prompt_tokens'] + 8192 > 32768:
        raise ValueError('Budget exceeded')
    calls.append(dict(seed=seed, prompt=sha(folder/'prompt.txt'), answer=sha(folder/'response.json'),
                      tokens=usage['completion_tokens'], prompt_tokens=usage['prompt_tokens'],
                      finish=ans['finish']))
    return ans


def claims(spec, io, root, offline):
    calls, cases = [], []
    original = property_prompt(spec, io)
    msg = original
    for seed in (7, 8):
        ans = ask(root / str(seed), msg, seed, calls, offline)
        try:
            if ans['finish'] != 'stop':
                raise ValueError('Truncated. Use fewer traces.')
            cases = parse_cases(ans['content'], io)
            break
        except ValueError as exc:
            calls[-1]['error'] = str(exc)
            msg = original + '\nRegenerate from scratch. Correct this format error: ' + str(exc)
    record = dict(calls=calls, cases=cases)
    seal(root / 'claims.json', record)
    return record


def contract(spec, io, root, offline):
    calls = []
    ans = ask(root / '9', structure_prompt(spec, io), 9, calls, offline)
    try:
        if ans['finish'] != 'stop':
            raise ValueError('Incomplete specification')
        text = parse_structure(ans['content'])
    except ValueError:
        # Keep the denominator and flag any fallback in the report.
        text = None
    record = dict(calls=calls, text=text)
    seal(root / 'contract.json', record)
    return record


def inspect_candidate(answer, io, cases, path):
    if not cases:
        return 'no_claims', []
    body = rtl.body_from(answer['content'], io)
    with batch.COMPILE:
        result = property_lean.check(body, io, cases, path)
    seal(path / 'check.json', result)
    evidence = list(failures(cases, result['actual'])) if result['status'] == 'fail' else []
    if (result['status'] == 'fail') != bool(evidence):
        raise RuntimeError('Contradictory Lean result')
    return result['status'], evidence


def design(spec, io, cases, root, offline):
    """One shared baseline. Only actual failed checks unlock functional repair."""
    calls = []
    original = msg = rtl.prompt(spec, io)
    first = verified = None
    seed = 0
    evidence = []
    while seed < 7:
        where = root / str(seed)
        ans = ask(where, msg, seed, calls, offline)
        call = calls[-1]
        if first is not None and ans['finish'] == 'stop' and ans['content'].strip() == 'KEEP':
            call['stage'] = 'keep'
            break
        stage, feedback = agent_review.build(ans, io, where)
        call['stage'] = stage
        if stage != 'rtl':
            msg = agent_a.repair_prompt(original, ans['content'], feedback)
            if first is not None:
                msg += '\nPreviously observed discrepancies (from last build):\n' + str(evidence[:2])
            seed += 1
            if first is None and seed == 3:
                break
            continue
        call['design'] = sha(where/'Design.sv')
        if first is None:
            first = seed
        if cases is None:
            break  # Language-only arm.
        status, evidence = inspect_candidate(ans, io, cases, where)
        call.update(check=status, mismatches=len(evidence))
        if status == 'pass':
            verified = seed
            break
        if status != 'fail':
            break
        msg = fix_prompt(original, ans['content'], io, evidence)
        seed = max(3, seed + 1)
    return dict(calls=calls, first=first, verified=verified)


def generate(tasks, root, phase, workers, offline):
    if ((root/'scores.json').exists() or (root/'evaluation').exists()) and not offline:
        raise ValueError('No generation after scoring')
    if not offline:
        batch.verify_service('bf16', model=MODEL.model)
    rtl.toolchain('sparkle')
    records = {}
    with ThreadPoolExecutor(workers) as pool:
        if phase == 'pilot':
            # The verifier has no access to proposals or simulator traces.
            props = {k: pool.submit(claims, q, io, root/k/'properties', offline)
                     for k, (q, io) in tasks.items()}
            fixed = {k: f.result() for k, f in props.items()}
            seal(root/'properties.json', fixed)
            plans = [('original', k, q, io, fixed[k]['cases']) for k, (q, io) in tasks.items()]
        else:
            fixed = read(root/'properties.json')
            prior = read(root/'pilot.json')
            if prior['properties'] != sha(root/'properties.json'):
                raise ValueError('Modified properties')
            specs = {k: pool.submit(contract, q, io, root/k/'structure', offline)
                     for k, (q, io) in tasks.items()}
            contracts = {k: f.result() for k, f in specs.items()}
            seal(root/'contracts.json', contracts)
            plans = [('clean', k, clean_spec(q), io, None) for k, (q, io) in tasks.items()]
            plans += [('structured', k, contracts[k]['text'] or clean_spec(q), io, fixed[k]['cases'])
                      for k, (q, io) in tasks.items()]
        print('Frozen properties for', sum(bool(x['cases']) for x in fixed.values()), 'tasks', flush=True)
        futures = {(arm, k): pool.submit(design, s, io, c, root/k/arm, offline)
                   for arm, k, s, io, c in plans}
        for (arm, k), f in futures.items():
            result = f.result()
            records.setdefault(arm, {})[k] = result
            print(arm, k, len(result['calls']), result['first'], result['verified'], flush=True)
    frozen = dict(properties=sha(root/'properties.json'), arms=records)
    if phase == 'variants':
        frozen.update(pilot=sha(root/'pilot.json'), contracts=sha(root/'contracts.json'))
    seal(root / (phase+'.json'), frozen)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['pilot', 'variants', 'score', 'replay'])
    parser.add_argument('--out', type=Path, default=DEFAULT)
    parser.add_argument('--workers', type=int, default=24)
    args = parser.parse_args()
    os.umask(0o077)
    root = args.out.resolve()
    if root.is_relative_to(rtl.ROOT/'results') or not 1 <= args.workers <= 40:
        parser.error('Use a private run directory and 1 to 40 workers')
    root.mkdir(exist_ok=True, parents=True)
    with (root/'.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        tasks = public_inputs()
        if args.phase == 'variants' and not (root/'pilot.json').exists():
            parser.error('Run the original two-agent pilot first')
        if args.phase in ('score', 'replay') and not (root/'variants.json').exists():
            parser.error('Freeze pilot and variants before scoring or replay')
        seal(root/'manifest.json', manifest(tasks))
        if args.phase in ('pilot', 'variants'):
            generate(tasks, root, args.phase, args.workers, False)
        else:
            if args.phase == 'replay':
                generate(tasks, root, 'pilot', args.workers, True)
                generate(tasks, root, 'variants', args.workers, True)
            from property_score import score
            score(root, args.workers)


if __name__ == '__main__':
    main()
