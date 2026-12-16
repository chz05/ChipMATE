"""Export task counts and functional verdicts only after the two-arm replay and scoring."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
from io import StringIO
import json
import re
from pathlib import Path

import proof_more as m
from proof_more_score import read, sha, frozen_designs, ARMS, SIZES
from proof_report import request_counts, STATES

DEST = m.pilot.ROOT/'results/proof_more'
VERDICTS = {'pass','mismatch','timeout','compile_fail','simulation_error',
            'simulation_fail','tb_incompat','no_submission'}


def evidence(trace, key, item):
    arms = trace['arms']
    first = [arms[a]['rounds'][0] for a in m.pilot.ARMS]
    if any(first[0][k]!=first[1][k] for k in ('verilog','references','winner')):
        raise ValueError('Unequal starting pairs')
    if [x['check'] for x in first[0]['checks']] != [x['check'] for x in first[1]['checks']]:
        raise ValueError('Unequal initial simulation')
    if any(c['status']!='unchecked' or c['example'] for t in arms['control']['rounds'] for c in t['checks']):
        raise ValueError('Proof feedback leaked into control')
    sig = m.stimuli(key,item,m.SEED,2)
    mode = m.mode(key,sig)
    if trace['mode']!=mode:
        raise ValueError('Inconsistent interface')
    contract = trace['contract']!=m.digest('')
    calls = sum(k.startswith(('L-901-','L-902-')) for k in trace['responses'])
    if not ((mode=='time_dependent' and not calls and not contract) or
            (mode!='time_dependent' and calls in (1,2))):
        raise ValueError('Unexpected specification count')
    proof = arms['proof']
    checks = [check for turn in proof['rounds'] for check in turn['checks']]
    counts = Counter(c['status'] for c in checks)
    if (set(counts)-set(STATES) or not contract and counts['unchecked']!=len(checks)
            or any(len(t['checks'])!=m.N for t in proof['rounds'])):
        raise ValueError('Malformed proof record')
    examples = [c['example'] for c in checks if c['example']]
    unique = {json.dumps(ex['inputs'],sort_keys=True) for ex in examples}
    if (counts['counterexample']!=len(examples) or len(unique)!=proof['witnesses']
            or any(ex['contract']==ex['reference'] for ex in examples)):
        raise ValueError('Counterexample mismatch')
    status = 'none'
    if proof['selected'] is not None:
        t,i = proof['selected']
        chosen = proof['rounds'][t]['checks'][i]
        status = chosen['status']
        if m.pilot.eligible(chosen)!=(proof['stop']=='proved_and_matched'):
            raise ValueError('Proof acceptance mismatch')
    if not contract and arms['control']!=proof:
        raise ValueError('Fallback changed despite no usable contract')
    return dict(mode=mode, reset_override=int(key in m.LOW),
                fixed_trace=int(bool(sig.offset) and all(m.sim.cv.is_reset(n) for n,_ in sig.inputs)),
                control_turns=len(arms['control']['rounds']),proof_turns=len(proof['rounds']),
                contract_calls=calls,contract=int(contract),**{k:counts[k] for k in STATES},
                witnesses=len(unique), feedback_turns=sum(t['feedback_with_witness'] for t in proof['rounds']),
                selected_status=status, accepted=int(proof['stop']=='proved_and_matched'),
                witness_replay_errors=sum(bool(c.get('replay_error')) for c in checks))


def contract_outcome(folder,key,item,row):
    """Recheck the last failed formalization without any benchmark information."""
    if row['contract']:
        return 'usable'
    if row['mode']=='time_dependent':
        return 'simulation_only'
    path,=list((folder/'requests').glob('L-902-*.json'))
    last = read(path)
    if last['finish']=='length':
        return 'output_limit'
    sig = m.stimuli(key,item,m.SEED,2)
    _,error = m.run_lean(sig,m.pilot.extract(last['content']))
    if not error:
        raise ValueError('Rejected contract now executes')
    if error.startswith(('Expected a BitVec expression','Unsupported character',
                         'Unknown name','Expected a fresh','Invalid let','Oversized BitVec',
                         'No block comments','Expected a complete')):
        return 'expression_filter'
    if re.match(r'Eval[.]lean:\d+:\d+: error: (unexpected token|expected )',error):
        return 'lean_syntax'
    if re.match(r'Eval[.]lean:\d+:\d+: error(?:\(lean[.]synthInstanceFailed\)|: (?:Application type|Type mismatch))',error):
        return 'lean_type'
    return 'other'


def export(out):
    frozen,keys,designs = frozen_designs(out)
    cfg = read(out/'manifest.json')
    scores = read(out/'scores.json')
    hashes = read(out/'traces.json')
    data = m.selection()
    if (m.manifest(data)!=cfg or scores['frozen_sha256']!=frozen or
            scores['scoring_sha256']!=sha(out/'scoring.json') or scores['tasks'].keys()!=set(keys)
            or hashes.keys()!=set(keys) or read(out/'frozen.json')['traces_sha256']!=sha(out/'traces.json')):
        raise ValueError('Changed run')
    rows = []
    for key in keys:
        folder = out/key
        trace = read(folder/'trace.json')
        if (sha(folder/'trace.json')!=hashes[key] or
                m.digest(read(folder/'contract.json')['expression'])!=trace['contract']):
            raise ValueError('Changed trace or contract')
        row = dict(task=key,**evidence(trace,key,data[key]),**request_counts(folder,trace))
        row['formalization'] = contract_outcome(folder,key,data[key],row)
        for arm in ARMS:
            result = scores['tasks'][key][arm]
            status = result['chipmate']
            if status not in VERDICTS:
                raise ValueError('Unrecognized grade')
            row[arm] = status
            if arm in m.pilot.ARMS:
                record = trace['arms'][arm]
                expected = None
                if record['selected'] is not None:
                    t,i = record['selected']
                    expected = record['rounds'][t]['verilog'][i]
                code = designs[key,arm]
                if expected!=result['design_sha256'] or expected!=(sha256(code).hexdigest() if code else None):
                    raise ValueError('Selected design differs from scored design')
        row['changed'] = int(designs[key,'control']!=designs[key,'proof'])
        rows.append(row)
    return rows


def summarize(rows):
    if Counter(r['task'].split('/')[0] for r in rows)!=SIZES or len(set(r['task'] for r in rows))!=len(rows):
        raise ValueError('Wrong input set')
    summary = {}
    for suite in [*SIZES,'combined']:
        group = [r for r in rows if suite=='combined' or r['task'].startswith(suite+'/')]
        passed = {a:{r['task'] for r in group if r[a]=='pass'} for a in ARMS}
        counts = {k:sum(bool(r[k]) for r in group) for k in
                  ('reset_override','fixed_trace','contract','proved','counterexample','unknown',
                   'feedback_turns','accepted','changed','witness_replay_errors')}
        for k in ('changed','accepted','counterexample'):
            counts[k+'_and_feedback'] = sum(bool(r[k] and r['feedback_turns']) for r in group)
        result = dict(tasks=len(group),passed={a:len(v) for a,v in passed.items()},
                      pass_rate={a:len(v)/len(group) for a,v in passed.items()},
                      outcomes={a:dict(Counter(r[a] for r in group)) for a in ARMS},
                      gained=sorted(passed['proof']-passed['control']),
                      lost=sorted(passed['control']-passed['proof']),
                      accepted_but_failed=[r['task'] for r in group if r['accepted'] and r['proof']!='pass'],
                      task_counts=counts,modes=dict(Counter(r['mode'] for r in group)))
        result['formalizations'] = dict(Counter(r['formalization'] for r in group))
        result['totals'] = {k:sum(r[k] for r in group) for k in
                            (*STATES,'contract_calls','witnesses','L','Q','L_length','Q_length')}
        result['logical_calls'] = {
            a:sum(2*m.N*r[a+'_turns']+(r['contract_calls'] if a=='proof' else 0) for r in group)
            for a in m.pilot.ARMS}
        summary[suite] = result
    return summary


def render(out):
    rows = export(out)
    results = summarize(rows)
    grades = read(out/'scores.json')['summary']['chipmate']
    for suite,r in results.items():
        for a in ARMS:
            if (grades[suite][a]['outcomes']!=r['outcomes'][a] or
                    grades[suite][a]['passed']!=r['passed'][a] or
                    grades[suite][a]['pass_rate']!=r['pass_rate'][a]):
                raise ValueError('Public summary differs from original scoring')
    buf = StringIO()
    writer = csv.DictWriter(buf,fieldnames=list(rows[0]),lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    hashes = {name:sha(out/name) for name in
              ('manifest.json','traces.json','frozen.json','scoring.json','scores.json')}
    hashes['tasks.csv'] = m.digest(buf.getvalue())
    return {'tasks.csv':buf.getvalue(),
            'summary.json':json.dumps(dict(summary=results,digests=hashes),indent=2,sort_keys=True)+'\n'}


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=m.OUT)
    parser.add_argument('--write',action='store_true')
    args = parser.parse_args()
    files = render(args.out.resolve())
    for name,text in files.items():
        path = DEST/name
        if args.write:
            DEST.mkdir(exist_ok=True)
            path.write_text(text)
        elif path.read_text()!=text:
            raise ValueError(f'Different export at {path}')
    for suite,r in json.loads(files['summary.json'])['summary'].items():
        print(suite,r['passed'],r['logical_calls'],r['gained'],r['lost'])
