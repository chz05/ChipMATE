"""Audit proofs and compare the frozen agents on the same NVlabs evaluation."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
from io import StringIO
import tempfile
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ARCHIVE = ROOT/'results/dual_ve'
FIELDS = ['task', 'kind', 'status', 'importer', 'rounds', 'calls', 'translation',
          'spec_checked', 'counterexamples', 'blame', 'previous', 'first', 'verified']
VERDICTS = {'pass', 'mismatch', 'compile_fail', 'run_fail', 'bad_output',
            'compile_timeout', 'run_timeout', 'no_submission'}


def require(condition, why):
    if not condition:
        raise ValueError(why)


def get(path):
    return json.loads(path.read_bytes())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def recheck(out, k, record, item):
    import dual_checks as c
    from dual_agent import decide, judge_prompt, routes, spec_requests, v_request
    sig = c.interface(item)
    d = out/'work'/k
    require({str(p.relative_to(d)): digest(p) for p in d.rglob('*') if p.is_file()} ==
            record['artifacts'], 'Generation artifacts changed')
    hist = record['history']
    require(1 <= len(hist) <= 3, 'Invalid round count')
    spec = None
    for i, row in enumerate(hist):
        folder = d/str(i)
        require(i == row['index'], 'Wrong round')
        if not i:
            prompts = dict(rtl=v_request(item,sig,'',''), **spec_requests(item,sig,''))
            for which, text in prompts.items():
                call = get(folder/(which+'.json'))
                require(call['payload']['messages']==[dict(role='user', content=text)],
                        'Initial request is not independent')
        if row.get('self_check'):
            source = (folder/'Spec.lean').read_text()
            spec = source[len(c.lean._PRE):source.index('def law ')]
        if 'fault' in row:
            replies = [get(folder/f'judge_{key}.json') for key in ('V','L')]
            require(replies[0]['payload']['messages']==replies[1]['payload']['messages'],
                    'Judges did not have the same evidence')
            require(replies[0]['payload']['messages']==[dict(role='user',
                    content=judge_prompt(item,sig,row['witness']))], 'Extra attribution context')
            v, error = c.simulate(sig, (folder/'Design.sv').read_text(), [row['witness']['inputs']])
            require(not error and v == [row['witness']['rtl']], 'Unreproducible RTL witness')
            verdict = decide(sig, row['witness'], dict(zip(('V','L'), (r['content'] for r in replies))))
            require(verdict == row['fault'], 'Attribution mismatch')
            if i+1 < len(hist):
                require(verdict in ('RTL', 'SPEC') and hist[i+1]['requested'] == [verdict],
                        'Wrong repair target')
    if record['status'] != 'proved':
        require(record['verified'] is None, 'Unproved RTL')
        return
    p = folder/f"check_{row['proof_attempt']}"
    require('witness' not in row and digest(p/'Design.sv') == record['verified'] ==
            digest(folder/'Design.sv'), 'Wrong proven design')
    circ = (folder/'Circuit.lean').read_text()
    require(spec == (folder/'SpecFunction.lean').read_text(), 'Proof spec changed')
    with tempfile.TemporaryDirectory() as tmp:
        backend = row['importer']
        importer = dict(routes(sig))[backend]
        _, model, _, _ = c.translate(Path(tmp), sig, (p/'Design.sv').read_text(),
                                     [(backend, importer)])
        require(model == circ, 'Re-import changed the Lean circuit')
    reply = get(folder/f"proof_{row['proof_attempt']}.json")['content']
    expected = (c.lean._PRE + circ + spec + '\n' + c.goal(sig) + '\n' +
                c.tactic(sig, reply) + '\n#print axioms verified\n')
    require(expected == (p/'Proof.lean').read_text(), 'Theorem changed')
    for doc in (source, expected):
        passed, log = c.check_lean(doc)
        require(passed, f'Lean replay failed for {k}: {log}')


def audit(out, workers):
    import dual_agent as a
    data = a.inputs()
    frozen = get(out/'frozen.json')
    require(digest(out/'manifest.json') == frozen['manifest'] and
            a.manifest(data) == get(out/'manifest.json') and
            frozen['tasks'].keys() == data.keys(), 'Protocol mismatch')
    with ThreadPoolExecutor(workers) as pool:
        jobs = [pool.submit(recheck, out, k, row, data[k])
                for k, row in frozen['tasks'].items()]
        for job in jobs:
            job.result()
    from dual_score import seal
    seal(out/'proof_audit.json', dict(frozen=digest(out/'frozen.json'),
                                    proved=sum(r['status']=='proved' for r in frozen['tasks'].values())))
    print('Verified proof replay', get(out/'proof_audit.json')['proved'])


def previous(out, baseline, dataset, workers):
    """Blindly rescore the old selected designs. No generation or changes to that run."""
    import dual_score as scorer
    frozen, tasks, _ = scorer.frozen(out)
    require(get(out/'proof_audit.json')['frozen'] == frozen, 'Recheck proofs first')
    designs = {}
    old = get(baseline/'frozen.json')['tasks']
    for k in tasks:
        name = 'vev2/'+k
        path = baseline/name/'Design.sv'
        require(digest(path) == old[name]['design'], 'Older submission changed')
        designs[k] = path.read_bytes()
    config = scorer.protocol(frozen, dataset, tasks)
    config.update(previous=digest(baseline/'frozen.json'), report=digest(Path(__file__)))
    scorer.seal(out/'previous_protocol.json',config)
    with ThreadPoolExecutor(workers) as pool:
        jobs = {k:pool.submit(scorer.simulate, dataset, k, code) for k,code in designs.items()}
        grades = {k:job.result() for k,job in jobs.items()}
    require(scorer.identity(dataset,tasks) == config['dataset_metadata_sha256'], 'Dataset changed')
    scorer.seal(out/'previous.json', dict(tasks={k:v[0] for k,v in grades.items()},
                waveform_compatibility=sorted(k for k,v in grades.items() if v[1]),
                protocol=digest(out/'previous_protocol.json')))


def collect(out):
    import dual_score
    frozen, tasks, _ = dual_score.frozen(out)
    prev = get(out/'previous.json')
    scores = get(out/'scores.json')
    require(frozen == scores['frozen_sha256'] == get(out/'proof_audit.json')['frozen']
            == get(out/'previous_protocol.json')['frozen_sha256'], 'Record mismatch')
    require(digest(out/'previous_protocol.json') == prev['protocol'] and
            digest(out/'scoring.json') == scores['scoring_sha256'], 'Score protocol changed')
    require(tasks.keys() == scores['tasks'].keys() == prev['tasks'].keys(), 'Coverage mismatch')
    for field in ('dataset_metadata_sha256', 'tools', 'script_sha256'):
        require(get(out/'previous_protocol.json')[field] == get(out/'scoring.json')[field],
                'Previous and current scoring conditions differ')
    for k, r in sorted(tasks.items()):
        h = r['history']
        backends = [t['importer'] for t in h if 'importer' in t]
        faults = [t['fault'] for t in h if 'fault' in t]
        yield dict(task=k, status=r['status'], kind=r['kind'], rounds=len(h),
                   calls=sum(x.endswith('.json') for x in r['artifacts']),
                   importer=backends[-1] if backends else 'none',
                   translation='exhaustive' if r['input_bits'] <= 8 else 'sampled',
                   spec_checked=int(any(t.get('self_check') for t in h)),
                   counterexamples=len(faults), blame='/'.join(faults),
                   previous=prev['tasks'][k], **scores['tasks'][k])


def summarize(rows):
    require(len(rows) == 156 and {int(r['task'][4:7]) for r in rows} == set(range(1,157)),
            'Expected 156 tasks')
    arms = ['previous','first','verified']
    for r in rows:
        require(set(r) == set(FIELDS) and all(r[a] in VERDICTS for a in arms), 'Invalid verdict')
        require((r['status'] == 'proved') == (r['verified'] != 'no_submission'),
                'Mismatch between status and score')
    def group(rs):
        n = len(rs)
        ok = [r for r in rs if r['status']=='proved']
        results = {a:{r['task'] for r in rs if r[a]=='pass'} for a in arms}
        return dict(tasks=n, proved=len(ok), calls=sum(int(r['calls']) for r in rs),
                    proof_fraction=len(ok)/n, checked_specs=sum(int(r['spec_checked']) for r in rs),
                    statuses=dict(Counter(r['status'] for r in rs)),
                    importers=dict(Counter(r['importer'] for r in ok)),
                    comparisons=dict(Counter(r['translation'] for r in ok)),
                    counterexamples=sum(int(r['counterexamples']) for r in rs),
                    diagnoses=dict(Counter(f for r in rs for f in r['blame'].split('/') if f)),
                    pass_rate={a:len(results[a])/n for a in arms},
                    passed={a:len(results[a]) for a in arms},
                    among_proved={a:sum(r[a]=='pass' for r in ok) for a in arms},
                    gained={a:len(results['verified']-results[a]) for a in arms[:-1]},
                    lost={a:len(results[a]-results['verified']) for a in arms[:-1]},
                    outcomes={a:dict(Counter(r[a] for r in rs)) for a in arms})
    return {k:group([r for r in rows if k=='all' or r['kind']==k]) for k in ('comb','step','all')}


def publish(out, write):
    if write:
        rows = list(collect(out))
        data = StringIO()
        writer = csv.DictWriter(data, fieldnames=FIELDS, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
        ARCHIVE.mkdir(exist_ok=True)
        (ARCHIVE/'tasks.csv').write_text(data.getvalue())
    with (ARCHIVE/'tasks.csv').open() as f:
        result = summarize(list(csv.DictReader(f)))
    doc = dict(sha256=digest(ARCHIVE/'tasks.csv'), results=result)
    if write:
        (ARCHIVE/'summary.json').write_text(json.dumps(doc,sort_keys=True,indent=2)+'\n')
    require(get(ARCHIVE/'summary.json') == doc, 'Public report differs')
    for k,r in result.items():
        print(k, r['proved'], r['passed'], r['diagnoses'], r['importers'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase',choices=['audit','previous','export','check'])
    parser.add_argument('--out', type=Path, default=ROOT/'runs/dual_ve')
    parser.add_argument('--baseline', type=Path, default=ROOT/'runs/chipmate_v_compat/lean')
    parser.add_argument('--dataset',type=Path)
    parser.add_argument('--workers',type=int,default=12)
    args = parser.parse_args()
    if args.phase == 'audit':
        audit(args.out.resolve(),args.workers)
    elif args.phase == 'previous':
        if not args.dataset:
            parser.error('--dataset is required')
        previous(args.out.resolve(),args.baseline,args.dataset.resolve(),args.workers)
    else:
        publish(args.out.resolve(),args.phase=='export')
