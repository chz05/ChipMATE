"""Offline sensitivity check on frozen choices. Preserve all relative Lean indentation."""
from pathlib import Path
from textwrap import dedent
import os
import subprocess

import upgrade_policy as policy
import upgrade_feedback as feedback
import upgrade_routes as routes
import upgrade_prove as p
from upgrade_specs import ROOT, OLD, check, pair, base, require, fingerprint, signature
import tri_proof
import tri_sequence


def rhs(definition):
    """Strip a shared margin, never just the first let binding's spaces."""
    return dedent(definition.split(':=',1)[1]).strip()


def recheck(folder,sig,code,circuit,spec):
    # Change only the extraction used in the finite screen. Both definitions
    # in the proof goal retain their exact original bytes.
    folder.mkdir(parents=True,exist_ok=True)
    rows=check.domain(sig)
    cy,sy=[check.values(sig,rhs(d),rows) for d in (circuit,spec)]
    actual,error=check.simulate(sig,code,rows)
    if error or actual!=cy:
        return dict(status='unreplayed')
    for name,src in [('Circuit.lean',circuit),('Spec.lean',spec),('Design.sv',code)]:
        check.put(folder/name,src)
    tactic=('intros\n' if sig.inputs else '')+'unfold circuit spec\nbv_decide'
    try:
        witness=check.prove(folder,sig,circuit,spec,tactic,cy,sy)
    except check.Invalid as exc:
        witness=feedback.enhanced_witness.recover(folder,sig,code,circuit,spec,str(exc))
        if witness is None:
            return dict(status='unknown')
    if witness is not None:
        proof=p.verify.confirmed(sig,code,spec,witness)
        require(proof,'Could not replay the layout witness')
        check.put(folder/'Refutation.lean',proof)
        return dict(status='counterexample',witness=witness)
    result=dict(status='proved',proof=pair.sha(folder/'Proof.lean'))
    tri_proof.verify_bundle(folder,sig,code,spec,result)
    if sig.clock:
        check.put(folder/'Sequence.lean',tri_sequence.verify(sig,(folder/'Proof.lean').read_text()))
    return result


def options(data,ctrl):
    _,b,_=p.historical(data,ctrl)
    d=p.check_stage('long',data)
    t=routes.load(data)
    for k in data:
        candidates=[('prior','B',b[k]['records'],OLD/'B/checks/all'/k)]
        if d[k]['visible']:
            candidates.append(('long','D',d[k]['visible']['records'],ROOT/'long_checks/all'/k))
        for a,ls in t[k]['extra'].items():
            if a in policy.VISIBLE:
                candidates.append(('routes',a,ls,ROOT/'routes/all'/k/a))
        for stage,a,ls,root in candidates:
            for i,r in enumerate(ls):
                if r and r['index']==i and r.get('reason')=='replay':
                    src=root/str(i)
                    yield f'{k}/{stage}_{a}_{i}', (k,a,i,src/'new' if stage=='routes' else src)


def config():
    return dict(prior=p.PIN,script=pair.sha(Path(__file__)),feedback=feedback.config(),
                parent=pair.sha(ROOT/'repair/sealed.json'))


def run():
    data=pair.public()
    ctrl=base.verify(data)
    jobs=dict(options(data,ctrl))
    dest=ROOT/'layout'
    def one(j):
        k,a,i,folder=jobs[j]
        sig=signature(data[k])
        code=p.codes_for(k,data[k],ctrl[k])[i]
        native=(folder/'Design.sv').read_text()
        circuit=(folder/'Circuit.lean').read_text()
        spec=(folder/'Spec.lean').read_text()
        require(native==routes.top(data[k],code) and spec==routes.definition(k,a),
                'Input changed during supplementary replay')
        target=dest/'all'/j
        try:
            row=recheck(target,sig,native,circuit,spec)
        except (check.Invalid,subprocess.TimeoutExpired):
            row=dict(status='unknown')
        return dict(row,task=k,index=i,channel=a,files=fingerprint(target))
    p.u.execute(dest,config,sorted(jobs),one,12)


def load(data):
    ctrl=base.verify(data)
    keys=set(dict(options(data,ctrl)))
    return p.u.gen.check_stage(ROOT/'layout',config(),keys)


if __name__=='__main__':
    os.umask(0o077)
    run()
