"""Post-score counterexample diagnosis. No oracle access during generation or selection."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
from pathlib import Path

import proof_pilot as pilot
import proof_report
import proof_score as scoring
from proof_score import read, sha


def require(ok, label):
    if not ok:
        raise ValueError(label)


def check_run(out):
    # Verify the entire experiment before opening the benchmark, even for a single witness.
    scores = read(out/'scores.json')
    frozen, keys, designs = scoring.frozen_designs(out)
    data = pilot.selection()
    require(read(out/'manifest.json') == pilot.manifest(data), 'Pilot version changed')
    history, expected, _ = scoring.historical(keys)
    require(read(out/'scoring.json') == scoring.protocol(frozen, history), 'Scorer version changed')
    rows = scores['tasks']
    require(scores['summary'] == {b: {a: scoring.aggregate(rows, a, b) for a in scoring.ARMS}
                                  for b in scoring.ve.STATUSES}, 'Invalid score totals')
    files = proof_report.render(proof_report.export(out), out)
    published = (proof_report.DEST/'summary.json').is_file()
    if published:
        for name, text in files.items():
            require((proof_report.DEST/name).read_text() == text, 'Published archive differs')
    for key in keys:
        require(rows[key]['historical'] == expected[key], 'Historical score changed')
        for arm in pilot.ARMS:
            code = designs[key, arm]
            require(rows[key][arm]['design_sha256'] == (scoring.digest(code) if code else None),
                    'Score does not belong to frozen design')
    return data, designs, files, published


def evidence(folder, item, key):
    """Reconstruct candidate identities from the recorded prompts, without new inference."""
    trace = read(folder/'trace.json')
    contract = read(folder/'contract.json')['expression']
    require(pilot.digest(contract) == trace['contract'], 'Contract mismatch')
    require((folder/'requests').is_dir(), 'Missing requests')
    requests = pilot.Requests(folder, None)
    sig = pilot.sim.stimuli(item['header'], pilot.SEED, 1)
    require(pilot.fresh_contract(item, sig, requests) == contract, 'Contract origin mismatch')
    base = [s for _, s in pilot.initial(key, item)]
    events = []
    for arm in pilot.ARMS:
        old_v = old_r = vm = rm = ''
        witnesses = []
        for t, turn in enumerate(trace['arms'][arm]['rounds']):
            sig = pilot.sim.stimuli(item['header'], pilot.SEED + t)
            raw = base
            if t:
                msg = pilot.prompts.build_v_prompt(pilot.question(item), t, [old_v], vm)
                raw = [requests.ask('Q', msg, pilot.SEED+t*pilot.N+i).result() for i in range(pilot.N)]
            msg = pilot.lean_prompt(item, sig, False, old_r, rm)
            refs = [pilot.extract(requests.ask('L', msg, pilot.SEED+(pilot.T+t)*pilot.N+i).result())
                    for i in range(pilot.N)]
            codes = [pilot.sim.prepare_dut(pilot.prompts.extract_verilog(s), sig.top) for s in raw]
            require(turn['references'] == list(map(pilot.digest, refs)) and
                    turn['verilog'] == list(map(pilot.digest, codes)) and
                    len(turn['checks']) == pilot.N, 'Candidate origin mismatch')
            for i, check in enumerate(turn['checks']):
                ex = check['example']
                require((ex is not None) == (check['status'] == 'counterexample'), 'Missing witness')
                if ex is None:
                    continue
                require(arm == 'proof' and contract and ex['reference'] != ex['contract'] and
                        ex['new_input'] == (ex['inputs'] not in sig.rows), 'Invalid witness')
                if not any(e['inputs'] == ex['inputs'] for e in witnesses):
                    witnesses.append(ex)
                events.append((ex, refs[i], codes[i]))
            if t + 1 == len(trace['arms'][arm]['rounds']):
                break
            win = turn['winner']
            old_v, old_r = codes[win] or old_v, refs[win] or old_r
            vm, rm = pilot.next_prompt(turn['checks'][win], witnesses)
        require(len(witnesses) == trace['arms'][arm]['witnesses'], 'Witness count mismatch')
    require(requests.hashes() == trace['responses'], 'Response inventory changed')
    return sig, contract, events


def oracle(data):
    import bench_vev2 as bench
    lock = read(pilot.ROOT/'data/lock.json')['chipmate']
    for name in ('examples/verilogeval_v2.jsonl', 'paper_repro/vev2/spec_reword.py',
                 'paper_repro/vev2/vev2_framework.py'):
        require(sha(bench.CHIP/name) == lock[name], 'ChipMATE revision mismatch')
    tasks = bench.tasks()
    index = {'vev2/'+t['id']: t for t in tasks}
    require(len(tasks) == len(index) == 156, 'Wrong corpus')
    refs = {}
    for key, item in data.items():
        row = index[key]
        require(item == dict(header=row['header'], question=row['question']), 'Wrong public task')
        refs[key] = row['ref'].replace('RefModule', 'TopModule', 1)
    return refs


def diagnose(evidence, final, gold):
    sig, contract, events = evidence
    counts = Counter()
    for role in ('contract', 'control', 'proof', 'reference_at_discovery', 'rtl_at_discovery'):
        for state in ('match', 'different', 'unavailable', 'gold_unknown'):
            counts[role+'_'+state] = 0
    inputs = []
    for ex, _, _ in events:
        if ex['inputs'] not in inputs:
            inputs.append(ex['inputs'])
    counts.update(distinct_inputs=len(inputs), candidate_events=len(events),
                  control_wrong_proof_right=0, control_right_proof_wrong=0,
                  events_contract_right=0, events_reference_right=0, events_both_wrong=0)
    if not inputs:
        return counts
    signal = pilot.witness_signals(sig, inputs)
    expected, err = pilot.sim.verilog(gold, signal)
    require(not err, 'Gold simulation failed')
    spec, err = pilot.kernel.evaluate(sig.inputs, sig.outputs, contract, inputs)
    require(not err, 'Contract replay failed')

    def compare(role, i, val):
        if None in expected[i].values():
            state = 'gold_unknown'
        elif val is None:
            state = 'unavailable'
        else:
            state = 'match' if val == expected[i] else 'different'
        counts[role+'_'+state] += 1
        return state

    selected = {}
    for arm, code in final.items():
        if code is None:
            selected[arm] = [None]*len(inputs)
            continue
        text = code.decode()
        require(pilot.sim.prepare_dut(text, sig.top) == text.strip(), 'Unsafe RTL')
        rows, err = pilot.sim.verilog(text, signal)
        selected[arm] = [None]*len(inputs) if err else rows
    for i, val in enumerate(spec):
        compare('contract', i, val)
        c, p = (compare(a, i, selected[a][i]) for a in pilot.ARMS)
        counts['control_wrong_proof_right'] += c == 'different' and p == 'match'
        counts['control_right_proof_wrong'] += c == 'match' and p == 'different'
    for ex, body, code in events:
        i = inputs.index(ex['inputs'])
        one = pilot.witness_signals(sig, [inputs[i]])
        values, err = pilot.kernel.evaluate(sig.inputs, sig.outputs, body, one.rows)
        require(not err and values[0] == ex['reference'] and spec[i] == ex['contract'],
                'Lean witness replay differs')
        if ex['rtl'] is not None:
            rows, err = pilot.sim.verilog(code, one)
            require(not err and rows[0] == ex['rtl'], 'RTL witness replay differs')
        ref = compare('reference_at_discovery', i, ex['reference'])
        if ref != 'gold_unknown':
            if spec[i] == expected[i]:
                counts['events_contract_right'] += 1
            elif ref == 'match':
                counts['events_reference_right'] += 1
            else:
                counts['events_both_wrong'] += 1
        compare('rtl_at_discovery', i, ex['rtl'])
    return counts


def audit(out, workers):
    snapshot = check_run(out)
    data, designs, _, published = snapshot
    with ThreadPoolExecutor(workers) as pool:
        records = dict(zip(data, pool.map(lambda k: evidence(out/k, data[k], k), data)))
        require(check_run(out) == snapshot, 'Run changed before oracle replay')
        refs = oracle(data)

        def job(key):
            return diagnose(records[key], {a: designs[key, a] for a in pilot.ARMS}, refs[key])

        tasks = dict(zip(data, pool.map(job, data)))
    require(check_run(out) == snapshot, 'Run changed during replay')
    totals = Counter()
    for counts in tasks.values():
        totals.update(counts)
    return dict(published_digests_checked=published, tasks=tasks, totals=totals,
                tasks_with_witnesses=sum(bool(t['distinct_inputs']) for t in tasks.values()),
                units=dict(distinct_inputs='Unique within task. Contract and final control/proof use this denominator.',
                           candidate_events='One per proof round and pair finding a counterexample, including repeat inputs. Both discovery roles and events_* use this denominator.',
                           different='Any output differs, including candidate X/Z against known gold.',
                           unavailable='No submission or no simulation output.',
                           gold_unknown='At least one gold output is X/Z. Excluded from comparisons.'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=pilot.OUT)
    parser.add_argument('--workers', type=int, default=6, choices=range(1, 25))
    args = parser.parse_args()
    out = args.out.resolve()
    with (out/'lock').open('r') as run, (out/'.score.lock').open('r') as score:
        for lock in (run, score):
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        result = audit(out, args.workers)
    print(json.dumps(result, indent=2, sort_keys=True))
