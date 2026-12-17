"""Post-freeze only. Recompute each pass flag and diagnose missed selections."""
from collections import Counter
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re


def require(test):
    if not test:
        raise ValueError('Inconsistent archived candidate or selection')


def load(root):
    meta=json.loads((root/'manifest.json').read_text())

    def read(name,field):
        content=(root/name).read_bytes()
        require(sha256(content).hexdigest()==meta[field+'_sha256'])
        rows=list(csv.DictReader(StringIO(content.decode(),newline=''),strict=True))
        out={r['task']:r for r in rows}
        require(len(rows)==len(out)==297)
        return out

    old=read('../lean_select/tasks.csv','old_table')
    grades=read('tasks.csv','csv')
    picks=read('diagnostics.csv','details')
    require(old.keys()==grades.keys()==picks.keys())
    for task,g in grades.items():
        o,d=old[task],picks[task]
        verdicts=o['outcomes'].split('|')
        require(len(verdicts) in (3,6,9))
        status={a:d['candidates_'+a].split('|') for a in ('A','B','state')}
        for column in status.values():
            require(len(column)==len(verdicts) and all(re.fullmatch('[a-z_]+',s) for s in column))
            require(all(s!='proved' or v!='no_submission' for s,v in zip(column,verdicts)))
        for suffix,baseline,original in [('', 'native', 'native_lean'),('_first','vp','lean')]:
            require(d['baseline'+suffix]==o[baseline] and d['original'+suffix]==o[original])
            for policy in ['baseline','original','A','B','C']:
                col=policy+suffix
                i=int(d[col])
                require(0<=i<(3 if suffix else len(verdicts)) and verdicts[i]!='compiler_crash')
                require(g[col]==str(int(verdicts[i]=='pass')))
        for a in ['A','B','C']:
            i=int(d[a])
            if a=='C':
                require(d['state_status']==status['state'][i])
                full='proved' in (status['state'][i],status['B'][i])
                require((g['bounded_C']=='1')==(not full and status['state'][i]=='bounded'))
            else:
                require(d['status_'+a]==status[a][i])
                full=status[a][i]=='proved'
            require((g['proof_'+a]=='1')==full)
        yield task,g,d,verdicts,status


def missed(rows,suffix):
    out=Counter()
    for task,g,d,verdicts,status in rows:
        out['total']+=1
        if g['baseline'+suffix]=='1':
            out['passed']+=1
            continue
        possible=verdicts[:3] if suffix else verdicts
        passing=[i for i,v in enumerate(possible) if v=='pass']
        if not passing:
            out['ungraded' if 'compiler_crash' in possible else 'no_passing_option']+=1
            continue
        out['recoverable']+=1
        out['clocked']+=int(g['clocked'])
        out['state_reading']+=int(int(d['state_readings'])>0)
        out['state_agreed']+=int(d['state_agreement'])
        if g['clocked']=='1':
            out['all_state_requests_truncated']+=int(d['C_calls']==d['C_limit']!='0')
            out['all_state_requests_unsupported']+=int(d['C_calls']==d['C_unsupported']!='0')
        for a in 'ABC':
            out['spec_'+a]+=int(g['spec_'+a])
            out['recovered_'+a]+=int(g[a+suffix])
            for field in ('calls','limit','unsupported'):
                out[a+'_'+field]+=int(d[a+'_'+field])
            cols=('B','state') if a=='C' else (a,)
            out['proof_on_passing_'+a]+=int(any(status[c][i]=='proved' for c in cols for i in passing))
    return dict(out)


def report(root):
    rows=list(load(root))
    other=[v for v in rows if not v[0].startswith('vev2/')]
    return {name:{key:missed(group,suffix) for key,suffix in [('native',''),('first','_first')]}
            for name,group in [('all',rows),('other141',other)]}


if __name__=='__main__':
    print(json.dumps(report(Path(__file__).parent),indent=2,sort_keys=True))
