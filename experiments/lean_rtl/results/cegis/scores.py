"""Public, offline recomputation of CEGIS rates and diagnostic counts."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SIZES = {'vev2':156, 'rtllm':33, 'chipbench':30, 'cvdp':78}
ARMS = ('pilot','full')
BUDGETS = {'pilot':(3,), 'full':(3,5,10)}
VERDICTS = {'pass','mismatch','compile_fail','run_fail','compile_timeout','run_timeout',
            'bad_output','timeout','tb_incompat','simulation_error','simulation_fail','no_submission'}
REASONS = {'inactive','accepted','budget','inconclusive','context','regression','python_regression',
           'already_proved','missing_second','reset_conflict'}
STATUSES = {'invalid','unknown','unsupported','unreplayed','proved','bounded','counterexample'}
COUNTS = ('attempts','repeats','counterexamples','conflicts','missing_other','missing_python',
          'recurring','novel','tokens','length_stops')
FIELDS = ('task','baseline','final','reason','attempts','specs','agreement_first','agreement_last',
          'statuses','repeats','counterexamples','conflicts','missing_other','missing_python',
          'first_partner','recurring','novel','last_witness','all_prior_pass_cex','tokens','length_stops',
          'max_tokens','longest_output')


def check(ok):
    if not ok:
        raise ValueError('Inconsistent CEGIS archive')


def digest(raw):
    return sha256(raw).hexdigest()


def validate(row):
    check(set(row) == set(FIELDS) and row['reason'] in REASONS)
    check(row['baseline'] in VERDICTS and row['final'] in VERDICTS)
    check(row['reason']=='accepted' or row['baseline']==row['final'])
    nums = {k:int(row[k]) for k in (*COUNTS,'specs')}
    check(min(nums.values())>=0 and nums['length_stops']<=nums['attempts'])
    check(nums['repeats']<=nums['attempts'])
    limit, longest = int(row['max_tokens']), int(row['longest_output'])
    check(0<=longest<=limit and longest<=nums['tokens']<=longest*nums['attempts'])
    check(not nums['length_stops'] or longest==limit)
    c = nums['counterexamples']
    check(nums['conflicts']+nums['missing_other']<=c and nums['missing_python']<=c)
    check(nums['recurring']+nums['novel']<=c)
    check(row['all_prior_pass_cex'] in ('','0','1'))
    check(row['last_witness'] in ('none','initial','recurring','novel','mixed'))
    check(row['first_partner'] in ('none','spec','rtl','other','unavailable'))
    check((row['first_partner']=='none') == (c==0))
    for k in ('agreement_first','agreement_last'):
        check(row[k]=='' or -1<=float(row[k])<=1)
    if row['reason']=='inactive':
        check(not any(nums.values()) and not row['statuses'] and row['last_witness']=='none'
              and not row['agreement_first'] and not row['agreement_last'])
        return
    turns = [s.split('|') for s in row['statuses'].split(';')]
    check(nums['specs'] in (1,2) and len(turns)==nums['attempts']+1)
    check(all((len(t)==nums['specs'] or t==['invalid']) and set(t)<=STATUSES for t in turns))
    check(all('counterexample' in t for t in turns[:-1]))
    check(sum('counterexample' in t for t in turns)<=c<=sum(t.count('counterexample') for t in turns))
    if row['all_prior_pass_cex']=='1':
        check(len(turns)>1 and 'counterexample' in turns[-1])
    if row['reason']=='accepted':
        check(turns[-1]==['proved','proved'] and nums['attempts']>0)
        check(float(row['agreement_last'])>=float(row['agreement_first']))


def prefix(rows, budget):
    # A replacement requires acceptance. An exhausted prefix keeps the original.
    picked = [r['reason']=='accepted' and int(r['attempts'])<=budget for r in rows]
    before = [r['baseline']=='pass' for r in rows]
    after = [r['final']=='pass' if use else old
             for use,old,r in zip(picked,before,rows,strict=True)]
    n = len(rows)
    return dict(n=n, baseline=sum(before), final=sum(after), baseline_rate=sum(before)/n,
                final_rate=sum(after)/n, gained=sum(y and not x for x,y in zip(before,after)),
                lost=sum(x and not y for x,y in zip(before,after)), accepted=sum(picked),
                attempts=sum(min(int(r['attempts']),budget) for r in rows))


def aggregate(rows, budgets=()):
    n = len(rows)
    b = sum(r['baseline']=='pass' for r in rows)
    f = sum(r['final']=='pass' for r in rows)
    gained = sum(r['baseline']!='pass' and r['final']=='pass' for r in rows)
    lost = sum(r['baseline']=='pass' and r['final']!='pass' for r in rows)
    active = [r for r in rows if r['reason']!='inactive']
    result = dict(n=n,baseline=b,final=f,baseline_rate=b/n,final_rate=f/n,gained=gained,lost=lost,
                  targeted=len(active),accepted=sum(r['reason']=='accepted' for r in active))
    for key in ('reason','first_partner','last_witness'):
        result[key] = dict(Counter(r[key] for r in active))
    result['all_prior_pass_cex'] = sum(r['all_prior_pass_cex']=='1' for r in active)
    result['prior_replay_observed'] = sum(r['all_prior_pass_cex']!='' for r in active)
    result['end_status'] = dict(Counter(r['statuses'].split(';')[-1] for r in active))
    result['failed_verdicts'] = dict(Counter(r['final'] for r in rows if r['final']!='pass'))
    result.update({k:sum(int(r[k]) for r in active) for k in COUNTS})
    result['longest_output'] = max(int(r['longest_output']) for r in rows)
    result['prefixes'] = {str(b):prefix(rows,b) for b in budgets}
    if budgets:
        check(all(result[k]==v for k,v in result['prefixes'][str(budgets[-1])].items()))
    return result


def report(manifest, files):
    result = {}
    controls = None
    for arm in ARMS:
        name = arm+'.csv'
        raw = files[name]
        check(digest(raw)==manifest['sha256'][name])
        rows = list(csv.DictReader(StringIO(raw.decode(),newline=''),strict=True))
        budgets = BUDGETS[arm]
        config = manifest['inputs'][arm]
        check(config['max_edits']==budgets[-1])
        for row in rows:
            validate(row)
            check(int(row['attempts'])<=budgets[-1] and int(row['max_tokens'])==config['max_tokens'])
        labels = {r['task']:r['baseline'] for r in rows}
        check(len(labels)==len(rows) and Counter(k.partition('/')[0] for k in labels)==SIZES)
        check(controls is None or controls==labels)
        controls = labels
        result[arm] = {'all':aggregate(rows,budgets)}
        for suite in SIZES:
            result[arm][suite] = aggregate([r for r in rows if r['task'].startswith(suite+'/')],budgets)
    return result


def encoded(obj):
    return (json.dumps(obj,indent=2,sort_keys=True)+'\n').encode()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check',action='store_true')
    args = parser.parse_args()
    info = json.loads((ROOT/'manifest.json').read_bytes())
    summary = report(info,{name:(ROOT/name).read_bytes() for name in ('pilot.csv','full.csv')})
    if args.check:
        check((ROOT/'summary.json').read_bytes()==encoded(summary))
    for arm in ARMS:
        for suite, row in summary[arm].items():
            for budget, metrics in row['prefixes'].items():
                print(arm,suite,budget,f"{metrics['baseline_rate']:.2%} -> {metrics['final_rate']:.2%}",
                      f"+{metrics['gained']} -{metrics['lost']}")
