"""Choose native RTL solely from frozen Lean evidence and executable Python references."""
from copy import deepcopy
from functools import cached_property

import upgrade_routes as routes
import upgrade_prove as p
import upgrade_obligations as specs
from upgrade_specs import ROOT, OLD, pair, base, require, signature, check

NAMES=('prior','long','split','import','witness')
VISIBLE=('B','D')


def coverage(index,groups):
    rows=[v['records'][index] for v in groups.values() if v['records']]
    full=any(r['status']=='proved' for r in rows)
    refuted=any(r['status']=='counterexample' for r in rows)
    return dict(spec=any(v.get('spec') for v in groups.values()),
                agreement=any(v['agreement'] for v in groups.values()),
                proved=full,refuted=refuted,
                bounded=not full and any(r['status']=='bounded' for r in rows))


def attribute(votes):
    if votes.count('spec')>=2:
        return 'suspect_rtl'
    if votes.count('rtl')>=2:
        return 'suspect_spec'
    return 'ambiguous'


def decide(current,groups,meta,votes,rank):
    """Disagreement must be reproduced and approval must concern that same function."""
    if meta[current]['startup'] or coverage(current,groups)['proved']:
        return current,None
    options=[]
    for name,source in groups.items():
        if not source['agreement'] or not source['records']:
            continue
        rows=source['records']
        old=rows[current]
        if old['status']!='counterexample' or old.get('diagnostic_only'):
            continue
        if attribute(votes(name,current,old))!='suspect_rtl':
            return current,None
        for j,r in enumerate(rows):
            if (r['status']!='proved' or r.get('diagnostic_only') or meta[j]['startup']
                    or meta[j]['abi']!='proved' or meta[j]['reset']=='refuted'
                    or coverage(j,groups)['refuted']):
                continue
            score=rank(j)
            if score>=0:
                options.append((score,-j,name))
    if not options:
        return current,None
    _,neg,name=max(options)
    return -neg,name


def sequence(name):
    return name in ('C','D_state','split','repair_state')


class Pool:
    def __init__(self,key,item,control):
        self.key,self.item,self.control=key,item,control
        self.codes=p.codes_for(key,item,control)
        self.sig=signature(item)

    @cached_property
    def reference(self):
        signal=pair.sim.stimuli(self.item['header'],pair.SEED)
        r=base.cross(signal,self.codes[:3],[pair.sim.verilog(c,signal) for c in self.codes[:3]],
                     base.responses(base.CONTROL/'python'/self.key,self.item))
        require(r.record()==self.control['first'],'Frozen reference changed')
        return r

    def votes(self,name,index,rec):
        if 'votes' in rec:
            return rec['votes']
        if sequence(name) or rec.get('diagnostic_only'):
            return []
        return self.reference.votes(self.sig,rec['witness'])

    def rank(self,index):
        return self.reference.evaluate(self.codes[index])[0]


def visible(rec):
    kind=rec['kind']
    return dict(spec=kind not in ('unresolved','conflicting'),kind=kind,
                agreement=kind not in ('unresolved','conflicting','single'),
                records=rec['records'])


def sequence_group(rec,available):
    return dict(spec=available,agreement=rec['agreement'],records=rec['records'])


def enhanced(groups,upgrades):
    out=deepcopy(groups)
    for name,adds in upgrades.items():
        require(len(out[name]['records'])==len(adds),'Missing imports')
        for i,row in enumerate(adds):
            if row and row['status'] in ('proved','counterexample','bounded'):
                require(out[name]['records'][i]['status'] not in ('proved','counterexample'),
                        'Superseded original certificate')
                prior=out[name]['records'][i]
                # Preserve interface, startup and reset gates from the original audit.
                out[name]['records'][i]={**prior, **row}
    return out


def apply(pool,incumbent,groups,gate=True):
    index,name=(decide(incumbent,groups,groups['B']['records'],pool.votes,pool.rank)
                if gate else (incumbent,None))
    return dict(index=index,switch=name,**coverage(index,groups))


def load():
    data=pair.public()
    controls=base.verify(data)
    old,b,c=p.historical(data,controls)
    cs=p.fixed.spec_records('C',data)
    ds=specs.load('long',data)
    es=specs.load('decomp',data)
    d=p.check_stage('long',data)
    e=p.check_stage('decomp',data)
    extra=routes.load(data)
    def stages(k):
        pool=Pool(k,data[k],controls[k])
        groups={'B':visible(b[k]),'C':sequence_group(c[k],'spec' in cs[k])}
        old_index=old[k]['C']
        states={'prior':apply(pool,old_index,groups,False)}
        if d[k]['visible']:
            groups['D']=visible(d[k]['visible'])
        groups['D_state']=sequence_group(d[k]['state'],ds[k]['new_state'])
        states['long']=apply(pool,old_index,groups)
        groups['split']=sequence_group(e[k]['state'],es[k]['new_state'])
        states['split']=apply(pool,states['long']['index'],groups)
        groups=enhanced(groups,extra[k]['extra'])
        states['import']=apply(pool,states['split']['index'],groups)
        return pool,groups,states
    return data,stages
