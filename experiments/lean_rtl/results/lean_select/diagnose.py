"""Recompute the non-VerilogEval failure breakdown using only the public CSVs."""
import csv
from collections import Counter
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

if __package__:
    from . import scores
else:
    import scores


def load(root):
    manifest=json.loads((root/'manifest.json').read_text())
    files=[]
    for name,key in [('tasks.csv','csv_sha256'),('details.csv','details_sha256')]:
        data=(root/name).read_bytes()
        if sha256(data).hexdigest()!=manifest[key]:
            raise ValueError('Changed file '+name)
        files.append(list(csv.DictReader(StringIO(data.decode(),newline=''),strict=True)))
    raw,details=files
    scores.summarize(raw)
    if [x['task'] for x in raw]!=[x['task'] for x in details]:
        raise ValueError('Task lists differ')
    rows=[]
    for original,extra in zip(raw,details,strict=True):
        row=scores.validated(original)
        if (extra['clocked'] not in ('0','1') or
                set(extra)&set(row)!={'task'} or
                len(extra['waveform'].split('|'))!=len(row['outcomes'])):
            raise ValueError('Incorrect diagnostic fields')
        rows.append(row|extra)
    return rows


def breakdown(rows,arm,limit):
    outcome=Counter()
    status=Counter()
    for r in rows:
        i=r[arm]
        pool=r['outcomes'][:limit]
        if pool[i]=='pass':
            outcome['passed']+=1
        elif 'pass' in pool:
            outcome['selection_misses']+=1
            status[r['kind']]+=1
            outcome['clocked_misses']+=int(r['clocked'])
            outcome['both_unsupported_misses']+=r['reading_a']==r['reading_b']=='unsupported'
            outcome['certified_passing_alternatives']+=any(
                a=='pass' and b=='proved' for a,b in zip(pool,r['full']))
        elif 'compiler_crash' in pool:
            outcome['undetermined']+=1
        else:
            outcome['no_pass_in_pool']+=1
    return dict(tasks=len(rows),passed=outcome['passed'],missing=outcome['no_pass_in_pool'],
                undetermined=outcome['undetermined'],missed=outcome['selection_misses'],
                missed_clocked=outcome['clocked_misses'],missed_spec=dict(status),
                both_unsupported_misses=outcome['both_unsupported_misses'],
                missed_with_proved_pass=outcome['certified_passing_alternatives'])


def summary(rows):
    hard=[r for r in rows if r['suite']!='vev2']
    result={a:breakdown(hard,a,n) for a,n in [('vp',3),('native',9)]}
    for clocked,label in [('0','combinational'),('1','clocked')]:
        group=[r for r in hard if r['clocked']==clocked]
        result[label]=dict(tasks=len(group),specs=dict(Counter(r['kind'] for r in group)),
                           both_unsupported=sum(r['reading_a']==r['reading_b']=='unsupported' for r in group),
                           verification=dict(Counter(r['full'][r['vp']] for r in group)))
    return result


if __name__=='__main__':
    print(json.dumps(summary(load(Path(__file__).parent)),indent=2,sort_keys=True))
