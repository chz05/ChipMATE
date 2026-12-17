"""Post-hoc state relation search on final bounded checks. Never edits or ranks RTL."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import re
import subprocess

import examples_replay as replay
from cegis_all_specs import OUT, READINGS, pair, signature, require
from upgrade_specs import check
from cegis_relation import prove


def signatures(vectors,bits):
    return [tuple((v>>i)&1 for v in vectors) for i in range(bits)]


def relations(values,width,cb,sb):
    """Matching observed bits are conjectures. Only Lean can certify the relation."""
    c=signatures([x>>width for x,_ in values],cb)
    s=signatures([y>>width for _,y in values],sb)
    both=[(i,j) for i,x in enumerate(c) for j,y in enumerate(s) if x==y]
    dynamic=[(i,j) for i,j in both if len(set(c[i]))>1]
    # A smaller relation sometimes suffices when the implementation keeps copies.
    used=set()
    for pairs in [dynamic,both,[(i,j) for i,j in dynamic if i==j],[]]:
        if len(pairs)<=128 and tuple(pairs) not in used:
            used.add(tuple(pairs))
            yield pairs


def diagnose(sig,circuit,spec,reset):
    def width(source):
        return int(re.search(r'\(p_state : BitVec (\d+)\)',source)[1])
    cb,sb=width(circuit),width(spec)
    w=sum(n for _,n in sig.outputs)
    args=sig.inputs[:-1]
    values=replay._execute(check.lean._PRE+circuit+spec,sig,cb,sb,replay._traces(args,reset))
    require(all((x^y)&((1<<w)-1)==0 for x,y in values),'Different outputs on screened trace')
    for pairs in relations(values,w,cb,sb):
        source=prove(sig,circuit,spec,cb,sb,reset,pairs)
        if source:
            return source,dict(cbits=cb,sbits=sb,pairs=pairs,proved=True)
    states=sorted({(x>>w,y>>w) for x,y in values})
    if len(states)<=64:
        src=prove(sig,circuit,spec,cb,sb,reset,[],states=states)
        if src:
            return src,dict(cbits=cb,sbits=sb,states=len(states),proved=True)
    return None,dict(cbits=cb,sbits=sb,proved=False)


def main():
    previous=pair.sha(OUT/'frozen.json')
    tasks=pair.read(OUT/'frozen.json')['tasks']
    data=pair.public()
    scratch=OUT/'relation_audit'
    scratch.mkdir(exist_ok=True)
    jobs=[(k,i) for k,r in tasks.items() for i,status in enumerate(r['history'][-1]['statuses'])
          if status=='bounded']

    def one(job):
        k,i=job
        letter='AB'[i]
        r=tasks[k]
        d=OUT/'repairs'/k
        specfile=READINGS/'all'/k/'specs.json'
        require(pair.sha(specfile)==r['readings_sha256'],'Changed state metadata')
        model=pair.read(specfile)['variants'][i]
        def source(name):
            rel=f"rtl_{r['attempts']}/{letter}/{name}.lean"
            require(pair.sha(d/rel)==r['files'][rel],'Changed definition')
            return (d/rel).read_text()
        c,s=source('Circuit'),source('Spec')
        try:
            src,info=diagnose(signature(data[k]),c,s,model['reset'])
        except (check.Invalid,subprocess.TimeoutExpired):
            src,info=None,dict(proved=False,error='inconclusive')
        if src:
            dest=scratch/k
            dest.mkdir(parents=True,exist_ok=True)
            file=dest/f'Relation{letter}.lean'
            check.put(file,src)
            info.update(certificate=pair.sha(file))
        print(k,letter,info.get('cbits'),info.get('sbits'),info['proved'],flush=True)
        return info
    with ThreadPoolExecutor(10) as pool:
        results=dict(zip([k+'/'+'AB'[i] for k,i in jobs],pool.map(one,jobs),strict=True))
    require(pair.sha(OUT/'frozen.json')==previous,'Changed decisions')
    pair.seal(scratch/'relations.json',dict(frozen=previous,checks=results))


if __name__=='__main__':
    os.umask(0o077)
    main()
