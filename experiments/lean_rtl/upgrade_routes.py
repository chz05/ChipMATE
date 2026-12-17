"""Additional verification-only import routes. Never edit a submitted RTL file."""
import os
import subprocess

import enhanced_import
import upgrade_machine
import sampled_reset
import tri_proof
import tri_sequence
import upgrade_prove as p
import upgrade_obligations as obligations
from upgrade_specs import ROOT, OLD, pair, base, require, signature, fingerprint, check

EXTRA=['upgrade_routes.py','enhanced_import.py','sampled_reset.py','upgrade_machine.py']


def settings():
    cfg=p.cfg('long')
    cfg.update(extra=base.versions(EXTRA),
               parents={k:pair.sha(ROOT/k/'sealed.json') for k in
                        ('long_checks','decomp','decomp_checks')})
    return cfg


def checked_definition(path,sha):
    require(pair.sha(path)==sha,'Specification changed')
    return path.read_text()


def definition(key,source):
    if source=='B':
        return (OLD/'B/specs/all'/key/'Spec.lean').read_text()
    if source=='D':
        return (ROOT/'long/all'/key/'Spec.lean').read_text()
    raise ValueError('Not a visible obligation')


def top(item,code):
    try:
        return p.verify.verification_copy(item,code)
    except check.Invalid:
        return enhanced_import.verification_copy(item,code)


def theorem(folder,sig,copy,spec,imported):
    # Match the original tactic whitelist. The unrestricted statement and both
    # functions are fixed, including when a proof proposal is generated locally.
    _,circuit=tri_proof.candidate(folder,imported)
    def tactic(*args):
        return 'intros\nrfl' if sig.inputs else 'rfl'
    row=tri_proof.theorem(folder,sig,copy,circuit,spec,tactic,720)
    if row['status']=='proved':
        tri_proof.verify_bundle(folder,sig,copy,spec,row)
        if sig.clock:
            seq=tri_sequence.verify(sig,(folder/'Proof.lean').read_text())
            check.put(folder/'Sequence.lean',seq)
    elif row['status']=='counterexample':
        text=p.verify.confirmed(sig,copy,spec,row['witness'])
        require(text,'Lost native witness')
        check.put(folder/'Refutation.lean',text)
    return dict(row,route=imported['route'],exhaustive=imported['exhaustive'])


def verify_one(folder,item,code,spec,sig,*,primary=False):
    """Use the old translation first for a fresh obligation. Never change the RTL."""
    outcome=dict(status='unsupported')
    try:
        copy=top(item,code)
        if primary:
            old=p.verify.importer.translate(folder/'old',sig,copy)
            if old['status']=='imported':
                return theorem(folder/'old',sig,copy,spec,old)
        extra=enhanced_import.translate(folder/'new',sig,copy)
        if extra['status']=='imported':
            outcome=theorem(folder/'new',sig,copy,spec,extra)
        else:
            outcome=dict(status='untranslated')
    except (check.Invalid,subprocess.TimeoutExpired) as exc:
        outcome=dict(status='unknown',error=type(exc).__name__)
    if sig.clock and outcome['status'] not in ('proved','counterexample'):
        result=sampled_reset.verify(folder/'reset',item,code,spec)
        if result['status'] in ('proved','bounded','counterexample'):
            return dict(result,route='sampled_reset')
    return outcome


def additions(folder,item,codes,spec,records):
    sig=signature(item)
    cache={}
    for i,code in enumerate(codes):
        rec=records[i]
        if (not code or rec['status'] in ('counterexample','proved') or
                rec['abi']!='proved' or rec['startup'] or rec['reset']=='refuted'):
            continue
        if code not in cache:
            row=verify_one(folder/str(i),item,code,spec,sig)
            cache[code]=dict(row,index=i)
    return [cache.get(code) for code in codes]


def one(dest,key,item,ctrl,earlier,b_spec,long,d_spec,sequential):
    codes=p.codes_for(key,item,ctrl)
    result={}
    for a,sig,rows in [('B',b_spec.get('spec'),earlier),
                       ('D',d_spec.get('visible_sha'),long['visible'])]:
        if not sig:
            continue
        topdir=OLD/'B/specs' if a=='B' else ROOT/'long'
        spec=checked_definition(topdir/'all'/key/'Spec.lean',sig)
        result[a]=additions(dest/a,item,codes,spec,rows['records'])
    result.update(upgrade_machine.extra(dest,key,item,codes,sequential))
    return dict(extra=result,files=fingerprint(dest))


def load(data):
    return p.u.gen.check_stage(ROOT/'routes',settings(),data.keys())


def run():
    data=pair.public()
    controls=base.verify(data)
    _,b,c=p.historical(data,controls)
    bspec=p.fixed.spec_records('B',data)
    dspec=obligations.load('long',data)
    d=p.check_stage('long',data)
    e=p.check_stage('decomp',data)
    dest=ROOT/'routes'
    def job(k):
        return one(dest/'all'/k,k,data[k],controls[k],b[k],bspec[k],d[k],dspec[k],
                   dict(C=c[k],D_state=d[k]['state'],split=e[k]['state']))
    p.u.execute(dest,settings,sorted(data),job,20)
    require(base.verify(data)==controls,'Control changed during import')


if __name__=='__main__':
    os.umask(0o077)
    run()
