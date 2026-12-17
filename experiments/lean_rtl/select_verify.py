"""Prove obligations over the baseline's frozen candidates. No scoring dependencies."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from dataclasses import replace
import fcntl
import os
import re
import subprocess

import select_base as base
import select_default
import select_import
import select_reset
import select_spec
import tri_import as importer
import tri_proof
import tri_sequence
import tri_vp
from select_base import OUT, CONTROL, fingerprint, pair, require, open_run, versions
from tri_inputs import Endpoint, check, dual, INK

DEST=OUT/'proofs'


def declaration(header):
    top,ports=pair.sim.rtlflow.ports(header.split(';',1)[0]+';')
    if not ports or any(p.array or p.kind not in ('in','out') for p in ports):
        raise ValueError('Non-scalar element type')
    return top,tuple(sorted((p.name,p.kind,p.width) for p in ports))


def interface_theorem(expected,actual):
    """Exact equality of finite named port maps. Order is immaterial for named wiring."""
    def encode(sig):
        top,ports=sig
        def number(name):
            return int.from_bytes(name.encode('ascii'),'big')
        digits=[number(top)]
        for name,direction,width in ports:
            digits.extend([number(name),int(direction=='in'),width])
        return '('+str(digits)+' : List Nat)'
    # ASCII identifier encoding is injective here. Leading NUL is not an identifier.
    op='=' if expected==actual else '≠'
    return (check.lean._PRE+'theorem verified : '+encode(expected)+' '+op+' '+encode(actual)
            +' := by\n  decide +kernel\n#print axioms verified\n')


def interface(folder,expected,code,cache):
    try:
        actual=declaration(code)
    except (ValueError, RuntimeError, KeyError, TypeError):
        return 'unknown'
    if actual not in cache:
        source=interface_theorem(expected,actual)
        ok,_=check.check_lean(source)
        cache[actual]=('proved' if actual==expected else 'refuted') if ok else 'unknown'
        if ok:
            check.put(folder/'Ports.lean',source)
    return cache[actual]


def verification_copy(item,code):
    if '#' in code.split(';',1)[0]:
        _,copy=select_default.adapt(item,code)
    else:
        copy=select_import.canonical(item,code)
    if copy!=code.strip():
        sig=pair.sim.stimuli(item['header'],pair.SEED)
        prefix=sig.top+' dut ('
        if sig.tb.count(prefix)!=1:
            raise check.Invalid('Non-unique instance')
        canonical=replace(sig,top='TopModule',tb=sig.tb.replace(prefix,'TopModule dut ('))
        observed,error=pair.sim.verilog(code,sig)
        if error or not observed or pair.sim.verilog(copy,canonical)!=(observed,None):
            raise check.Invalid('Verification copy differs')
    return copy

def refutation(sig, spec, witness):
    """Kernel-check a concrete disequality even if the RTL importer rejected the DUT."""
    x = witness['inputs']
    require(tri_vp._known(x,sig.inputs) and all(tri_vp._known(witness[k],sig.outputs)
            for k in ('rtl','spec')) and witness['rtl']!=witness['spec'], 'Bad counterexample')
    width = sum(w for _,w in sig.outputs)
    args = ''.join(f' ({x[k]}#{w})' for k,w in sig.inputs)
    observed = check.packed(sig,witness['rtl'])
    expected = check.packed(sig,witness['spec'])
    source = (check.lean._PRE+spec+f'\ntheorem verified : spec{args} = {expected}#{width} ∧ '
              f'spec{args} ≠ {observed}#{width} := by\n  decide +kernel\n#print axioms verified\n')
    return source if check.check_lean(source)[0] else None


def confirmed(sig, code, spec, witness):
    # Never infer that the design is wrong from an import failure or solver timeout.
    again,error = check.simulate(sig,code,[witness['inputs']])
    if error or again != [witness['rtl']]:
        return None
    return refutation(sig,spec,witness)


def diagnostic_witness(sig,code,spec):
    """Localize a violation of a public law. Only a proof can approve a replacement."""
    xs=check.domain(sig)
    rtl,error=check.simulate(sig,code,xs)
    if error:
        return None
    expected=check.values(sig,spec.split(':=',1)[1].strip(),xs)
    for x,y,z in zip(xs,rtl,expected,strict=True):
        if tri_vp._known(y,sig.outputs) and y!=z:
            return dict(inputs=x,rtl=y,spec=z)
    return None


def inspect(root,sig,code,spec,ask,seed,*,diagnose=True):
    imported = importer.translate(root,sig,code)
    rec = dict(status=imported['status'],sha=base.digest(code))
    if imported['status']=='imported':
        _, circuit = tri_proof.candidate(root,imported)
        rec.update(route=imported['route'],exhaustive=imported['exhaustive'])
        result = tri_proof.theorem(root,sig,code,circuit,spec,ask,seed)
        rec.update(result)
        if result['status']=='proved':
            if sig.clock:
                seq=tri_sequence.verify(sig,(root/'Proof.lean').read_text())
                check.put(root/'Sequence.lean',seq)
            return rec
    witness = rec.pop('witness', None)
    if not witness and diagnose and imported['status']=='untranslated':
        witness = diagnostic_witness(sig,code,spec)
    if witness:
        src = confirmed(sig,code,spec,witness)
        if src:
            check.put(root/'Refutation.lean',src)
            rec.update(status='counterexample',witness=witness)
        else:
            rec['status']='unknown'
    return rec


def startup(code):
    return bool(re.search(r'\binitial\b|\b(?:reg|logic|bit)\b[^;\n]*\b\w+\s*=\s*[^=]',code))


def reason(old,new,kind):
    """Require negative and positive certificates for the SAME obligation."""
    if (new['abi']!='proved' or new['reset']=='refuted' or new['status']=='counterexample'
            or old['status']=='proved' or old['startup'] or new['startup']):
        return None
    if old['abi']=='refuted':
        return 'abi'
    if old['reset']=='refuted' and new['reset']=='proved':
        return 'reset'
    if (old['status']=='counterexample' and new['status']=='proved' and
            kind not in ('single','unresolved','conflicting') and
            (kind!='agreement' or old.get('votes',[]).count('spec')>=2)):
        return 'full'
    return None


def choose(old,limit,records,kind,rank):
    # Python is only a secondary ranking signal among eligible candidates.
    choices=[]
    for i in range(limit):
        why=reason(records[old],records[i],kind)
        if why:
            score=rank(i)
            if score>=0:
                choices.append((records[i]['status']=='proved',score,-i,why))
    if not choices:
        return old,'unchanged'
    _,_,n,why=max(choices)
    return -n,why


def candidate(dest,item,code,sig,spec,kind,ask,law,expected,abi_cache):
    if not code:
        return dict(status='missing',abi='unknown',reset='unknown',startup=False)
    dest.mkdir(parents=True,exist_ok=True)
    abi=interface(dest,expected,code,abi_cache)
    reset=select_reset.certify(dest/'reset',item,code,law) if law else 'unknown'
    rec=dict(status='no_spec',abi=abi,reset=reset,startup=startup(code))
    if spec:
        rec['status']='unsupported'
        if abi=='proved':
            try:
                copy=verification_copy(item,code)
                rec.update(inspect(dest,sig,copy,spec,ask,720,
                                   diagnose=kind not in ('agreement','single')))
            except (check.Invalid,subprocess.TimeoutExpired):
                rec['status']='unknown'
    return rec


def task(key,item,baseline,obligation,ask):
    dest=DEST/key
    dest.mkdir(parents=True,exist_ok=True)
    codes=base.pool_codes(key,item,baseline['turns'])
    require([base.digest(c) for c in codes]==baseline['pool'],'Changed pool')
    sig=select_import.signature(item)
    law=select_reset.async_law(item)
    kind=obligation['kind']
    specfile=select_spec.DEST/key/'Spec.lean'
    spec=None
    if 'spec' in obligation:
        require(pair.sha(specfile)==obligation['spec'],'Changed specification')
        spec=specfile.read_text()
    expected=declaration(item['header'])
    cache,abi_cache={},{}
    records=[]
    for i,c in enumerate(codes):
        if c not in cache:
            row=candidate(dest/str(i),item,c,sig,spec,kind,ask,law,expected,abi_cache)
            cache[c]=dict(row,index=i)
        records.append(cache[c])
    pool=None
    def references():
        nonlocal pool
        if pool is None:
            signal=pair.sim.stimuli(item['header'],pair.SEED)
            pool=base.cross(signal,codes[:3],[pair.sim.verilog(c,signal) for c in codes[:3]],
                            base.responses(CONTROL/'python'/key,item))
            require(pool.record()==baseline['first'],'Reference replay changed')
        return pool
    def rank(i):
        return references().evaluate(codes[i])[0]
    picks={k:baseline[k] for k in ('pool','vp','native')}
    reasons={}
    for arm,new,limit in [('vp','lean',3),('native','native_lean',len(codes))]:
        old=records[picks[arm]]
        if old['status']=='counterexample' and 'votes' not in old:
            old['votes']=references().votes(sig,old['witness'])
        i,why=choose(picks[arm],limit,records,kind,rank)
        picks[new]=i
        reasons[new]=why
        if why!='unchanged':
            alt=records[i]
            folder=dest/str(alt['index'])
            if alt['status']=='proved':
                tri_proof.verify_bundle(folder,sig,verification_copy(item,codes[i]),spec,alt,
                                        reimport=True)
            if why=='full':
                source=confirmed(sig,verification_copy(item,codes[picks[arm]]),spec,old['witness'])
                require(source and source==(dest/str(old['index'])/'Refutation.lean').read_text(),
                        'Witness not reproducible')
    return dict(picks=picks,reasons=reasons,kind=kind,records=records,files=fingerprint(dest))


def config():
    files=['select_verify.py','select_base.py','select_spec.py','select_import.py','select_default.py',
           'select_reset.py','tri_vp.py','tri_inputs.py','tri_sequence.py','tri_import.py',
           'tri_proof.py','dual_checks.py','dual_agent.py','proof_kernel.py','livehd_import/livehd_import.py']
    return dict(scripts=versions(files),baseline=pair.sha(CONTROL/'sealed.json'),
                specs=pair.sha(select_spec.DEST/'sealed.json'),prover=list(INK),
                tactics_seed=720,importers=importer.config(dual.inputs()))


def inputs(data):
    controls=base.verify(data)
    specs=tri_proof.stage(select_spec.DEST,select_spec.config(),data.keys())
    for k in data:
        require(specs[k]['files']==fingerprint(select_spec.DEST/k),'Edited specification')
    return controls,specs


def run():
    data=pair.public()
    controls,specs=inputs(data)
    DEST.mkdir(parents=True,exist_ok=True)
    with ExitStack() as stack:
        lock=stack.enter_context((DEST/'lock').open('a'))
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        open_run(OUT)
        cfg=config()
        pair.seal(DEST/'manifest.json',cfg)
        api=Endpoint('I',stack)
        pool=stack.enter_context(ThreadPoolExecutor(28))
        keys=sorted(data,key=lambda k:('spec' not in specs[k],-len(controls[k]['pool']),k))
        jobs={pool.submit(task,k,data[k],controls[k],specs[k],api.ask):k for k in keys}
        result={}
        for n,f in enumerate(as_completed(jobs),1):
            k=jobs[f]
            try:
                result[k]=f.result()
            except Exception as e:
                for j in jobs:
                    j.cancel()
                raise RuntimeError('Verification interrupted at '+k) from e
            if n%10==0 or n==len(jobs):
                print(n,'verified tasks,',sum(r['status']=='proved' for t in result.values()
                      for r in t['records']),'proved candidates including duplicates',flush=True)
        open_run(OUT)
        require(cfg==config(),'Verification tools changed')
        pair.seal(DEST/'sealed.json',dict(manifest=pair.sha(DEST/'manifest.json'),
                                         tasks={k:result[k] for k in sorted(data)}))


if __name__=='__main__':
    os.umask(0o077)
    run()
