"""Predefined cost rule for the extended models. Run after scores.py and allocation.py."""
import argparse
import json
from math import comb
import allocation
import scores


def paired(gained, lost):
    """Two-sided exact McNemar p-value, conditional on the discordant pairs."""
    n = gained + lost
    return min(1., 2*sum(comb(n, k) for k in range(min(gained, lost)+1))/2**n)


def recommend(grids):
    # All models share the same 297 tasks. Pool equally weighted model/task cells.
    candidates = {}
    for key in next(iter(grids.values())):
        values = [grid[key] for grid in grids.values()]
        row = {k: sum(v[k] for v in values) for k in ('passed', 'calls', 'tasks', 'output_tokens')}
        row.update({k: values[0][k] for k in ('builds', 'repairs', 'max_calls')})
        row.update(rate=row['passed']/row['tasks'], mean_calls=row['calls']/row['tasks'])
        candidates[key] = row
    best = max(v['passed'] for v in candidates.values())
    def choose(allowance):
        eligible = (v for v in candidates.values() if 100*(best-v['passed']) <= allowance*v['tasks'])
        return min(eligible, key=lambda v: (v['calls'], -v['passed'], v['output_tokens'], v['max_calls'], v['builds']))
    return dict(cost_choice=choose(1), peak_choice=choose(0),
                original=candidates['3+4'], extended=candidates['8+9'])


def analyze(grids, summary):
    result = {'combined': recommend(grids)}
    for model, grid in grids.items():
        row = result[model] = recommend({model: grid})
        end = grid['8+9']
        row['paired'] = dict(gained=end['gained'], lost=end['lost'],
                             exact_p=paired(end['gained'], end['lost']))
        row['active'] = {}
        prev = 2*end['tasks']
        for cap in range(3, 21):
            n = summary['extended'][model][str(cap)]['calls']
            row['active'][str(cap)] = n - prev
            prev = n
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    scores.report(check=True)
    here = scores.HERE
    grids = allocation.grids(scores.read(scores.base.HERE/'tasks.json'), scores.read(here/'tasks.json'))
    scores.require(grids == scores.read(here/'allocation.json'), 'Stale stage allocation')
    data = analyze(grids, scores.read(here/'summary.json'))
    if args.write:
        (here/'recommendation.json').write_text(json.dumps(data, indent=2)+'\n')
    scores.require(data == scores.read(here/'recommendation.json'), 'Stale cost comparison')
    for model, policies in data.items():
        print(model)
        for k in ('original', 'extended', 'cost_choice', 'peak_choice'):
            v = policies[k]
            print(k, v['builds'], v['repairs'], v['passed'], v['tasks'], f"{v['rate']:.2%}", round(v['mean_calls'], 2))
        if 'paired' in policies:
            print(policies['paired'])
