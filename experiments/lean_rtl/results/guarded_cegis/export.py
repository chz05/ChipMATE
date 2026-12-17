"""Export only validated identifiers, categorical outcomes, numbers and digests."""
from collections import Counter
import csv
from io import StringIO
from pathlib import Path
import json
import os
import sys

import scores as public

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import guarded_score
from guarded_run import base, pair, require, OUT, SPECS, direct


def export():
    freeze,_,_,native,strict,witness,changes=guarded_score.frozen()
    dest=OUT/'evaluation'
    scores=pair.read(dest/'scores.json')
    require(scores['frozen']==freeze and scores['protocol']==pair.sha(dest/'scoring.json') and
            scores['simulations']==len(changes),'Mismatched evaluation')
    with public.PREVIOUS.open() as f:
        previous={r['task']:r for r in csv.DictReader(f)}
    rec=pair.read(OUT/'frozen.json')
    output=StringIO()
    writer=csv.DictWriter(output,public.HEAD,lineterminator='\n')
    writer.writeheader()
    for k in sorted(native):
        row=rec['tasks'].get(k,{})
        last=(row.get('history') or [{}])[-1]
        probes=last.get('probes',{})
        proof=last.get('allowed') is not None
        decision=scores['tasks'][k]
        if k in changes:
            receipt=pair.read(dest/k/(witness[k]+'.json'))
            require(receipt['design_sha256']==witness[k] and receipt['task']==k and
                    receipt['scoring_sha256']==scores['protocol'] and
                    receipt['outcome']==decision['witness'],'Incorrect verdict')
        writer.writerow(dict(task=k,**decision,previous=previous[k]['final'],
              strict_replaced=int(native[k]!=strict[k]),witness_replaced=int(native[k]!=witness[k]),
              checked=int(bool(row)),source=last['name'].split('_')[0] if proof else '',
              proofs='+'.join(last['methods']) if proof else '',attempts=row.get('attempts',0),
              spec_count=len(rec['sources'][k]) if row else '',
              directed_rows=probes.get('rows',0),directed_regressions=probes.get('regressions',0),
              reason=row.get('reason','inactive')))
    raw=output.getvalue()
    stats=public.analyze(list(csv.DictReader(StringIO(raw))))
    for policy,values in scores['summary'].items():
        for suite,r in values.items():
            s=stats[suite][policy]
            require((s['passed'],s['rate'],len(s['gained']),len(s['lost']))==
                    (r['final'],r['final_rate'],r['gained'],r['lost']),'Mismatched aggregates')
    generation={}
    for label,path in [('chat',SPECS),('direct',direct.DIRECT)]:
        records=pair.read(path/'sealed.json')['tasks']
        items=[r for v in records.values() for r in v.values()]
        counts=Counter(x['status'] for x in items)
        require(set(counts)<={'limit','invalid','context','typed','unsupported'},'Unexpected status')
        generation[label]=dict(status=counts,tokens=sum(x['tokens'] for x in items))
    responses=list((OUT/'repairs').glob('*/*/response*.json'))
    generation['verilog']=dict(requests=len(responses),
                               tokens=sum(pair.read(p)['tokens'] for p in responses))
    manifest=dict(previous=public.sha(public.PREVIOUS),csv=guarded_score.score.ve.digest(raw.encode()),
                  frozen=freeze,audit=pair.sha(OUT/'audited.json'),scores=pair.sha(dest/'scores.json'),
                  settings=pair.sha(OUT/'manifest.json'),protocol=scores['protocol'],
                  sources=base.versions(['guarded_specs.py','guarded_direct.py','guarded_run.py',
                          'guarded_loop.py','guarded_score.py','results/guarded_cegis/export.py',
                          'results/guarded_cegis/scores.py']),generation=generation)
    for name,data in [('tasks.csv',raw),('summary.json',json.dumps(stats,indent=2)+'\n'),
                      ('manifest.json',json.dumps(manifest,indent=2,sort_keys=True)+'\n')]:
        path=public.ROOT/name
        if path.exists():
            require(path.read_text()==data, 'Archive contents differ')
        else:
            path.write_text(data)
    print(public.table(stats))


if __name__=='__main__':
    os.umask(0o077)
    export()
