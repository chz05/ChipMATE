"""Freeze mathematical obligations from public text before examining any candidate."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import fcntl
import os

import loop_laws
import loop_tables
import loop_transitions
import select_import
import tri_proof
from select_base import (OUT, PREVIOUS, ROOT, fingerprint, open_run, pair, require, versions)
from tri_inputs import (Endpoint, check, parse_spec, spec_prompt)

DEST = OUT/'specs'
def normal_form(item,sig):
    rules = []
    for name,parser in [('table',loop_tables),('transitions',loop_transitions)]:
        result=parser.derive(item,sig)
        if result:
            rules.append((name,*result))
    other=loop_laws.derive(item,sig)
    if other:
        rules.append(other)
    if len(rules)!=1:
        return None
    kind,body,hint=rules[0]
    return kind,check.lean._definition('spec',sig.inputs,sig.outputs,body),hint


def certify(sig, proposition, proposed):
    """A second mathematical reading must agree for every input, including wide words."""
    circuit=proposed.replace('def spec ', 'def circuit ',1)
    assert circuit.startswith('def circuit ')
    prefix=check.lean._PRE+circuit+proposition+'\n'+check.goal(sig)+'\n'
    tactic=('intros\n' if sig.inputs else '')+'unfold circuit spec\nbv_decide'
    for text in ([tactic,'decide +kernel'] if check.bits(sig)<=8 else [tactic]):
        src=prefix+check.tactic(sig,text)+'\n#print axioms verified\n'
        if check.check_lean(src)[0]:
            return src
    return None


def independent(folder, item, sig, variant, ask):
    approach = ['Derive a direct whole-word equation from the public requirement.',
                'Derive each output independently, check bit ordering and concatenate them.'][variant]
    extra = ('\n'+approach+' Work at the declared default parameter values. '
             'Do not invent a missing state, clock edge, latency or reset. If the computation '
             'does not fit the interface supplied above, return only UNSUPPORTED.')
    prev = diagnostic = ''
    for attempt in range(2):
        prompt=spec_prompt(item,sig,prev,diagnostic)+extra
        answer=ask(folder/f'reading{variant}_{attempt}.json',prompt,830+3*variant+attempt,3072)
        if 'UNSUPPORTED' in answer:
            return None
        try:
            return parse_spec(sig,answer)
        except check.Invalid as exc:
            prev,diagnostic=answer[:2800],str(exc)[:600]
    return None


def build(key,item,prior,ask):
    folder=DEST/key
    folder.mkdir(parents=True,exist_ok=True)
    sig=select_import.signature(item)
    old=key.startswith('vev2/')
    models={}
    if old:
        name=key.split('/')[1]
        models={r:(PREVIOUS/'initial'/r/name/'Spec.lean').read_text()
                for r in ('I','G') if prior[r][name]['status']=='typed'}
    else:
        for i,label in enumerate(('A','B')):
            result=independent(folder,item,sig,i,ask)
            if result:
                models[label]=result
                check.put(folder/(label+'.lean'),result)
    rule=normal_form(item,sig)
    record=dict(kind='unresolved',readings=list(models),verified_readings=[])
    if rule:
        kind,formula,hint=rule
        check.put(folder/'Law.lean',formula)
        record['kind']=kind
        for name,definition in models.items():
            proof=certify(sig,formula,definition)
            if proof:
                check.put(folder/(name+'Agreement.lean'),proof)
                record['verified_readings'].append(name)
        if not record['verified_readings']:
            prompt=(spec_prompt(item,sig)+'\nCheck the following interpretation of the public text. '
                    'Formalize the general equation in Lean 4 BitVec syntax.\n'+hint)
            raw=ask(folder/'revision.json',prompt,840,3072)
            try:
                revised=parse_spec(sig,raw)
            except check.Invalid:
                revised=None
            if revised and (proof:=certify(sig,formula,revised)):
                check.put(folder/'revisionAgreement.lean',proof)
                record['verified_readings'].append('revision')
                models['revision']=revised
        source=next(iter(record['verified_readings']),'normalized')
        record['source']=source
        spec=models.get(source,formula)
    elif len(models)==2 and (proof:=certify(sig,*models.values())):
        check.put(folder/'Agreement.lean',proof)
        record.update(kind='agreement',verified_readings=list(models),source=next(iter(models)))
        spec=next(iter(models.values()))
    elif len(models)==1:
        # Useful for coverage analysis only. Never displace a baseline on this evidence.
        record.update(kind='single',source=next(iter(models)))
        spec=next(iter(models.values()))
    else:
        if models:
            record['kind']='conflicting'
        spec=None
    if spec:
        check.put(folder/'Spec.lean',spec)
        record['spec']=pair.sha(folder/'Spec.lean')
    return dict(record,files=fingerprint(folder))


def config():
    deps=['select_spec.py','select_import.py','select_base.py','tri_inputs.py','tri_proof.py',
          'dual_checks.py','proof_pilot.py','proof_kernel.py','loop_tables.py','loop_laws.py',
          'loop_transitions.py']
    return dict(scripts=versions(deps),public=[pair.sha(p/'inputs.json') for p in (pair.pr.OUT,pair.more.OUT)],
                originals={r:pair.sha(PREVIOUS/'initial'/r/'sealed.json') for r in ('G','I')},
                seed=830,limit=3072)


def main():
    data=pair.public()
    ve={k.split('/')[1]:v for k,v in data.items() if k.startswith('vev2/')}
    prior={r:tri_proof.prepared(r,ve) for r in ('I','G')}
    DEST.mkdir(parents=True,exist_ok=True)
    with ExitStack() as stack:
        lock=stack.enter_context((DEST/'lock').open('a'))
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        open_run(OUT)
        cfg=config()
        pair.seal(DEST/'manifest.json',cfg)
        api=Endpoint('I',stack)
        pool=stack.enter_context(ThreadPoolExecutor(40))
        keys=sorted(data,key=lambda k:(k.startswith('vev2/'),-len(data[k]['question'])))
        jobs={pool.submit(build,k,data[k],prior,api.ask):k for k in keys}
        records={}
        for n,f in enumerate(as_completed(jobs),1):
            records[jobs[f]]=f.result()
            if n%20==0 or n==len(data):
                print(n,'specifications,',sum('spec'in r for r in records.values()),'typed',flush=True)
        open_run(OUT)
        require(cfg==config(),'Specification inputs changed')
        pair.seal(DEST/'sealed.json',dict(manifest=pair.sha(DEST/'manifest.json'),
                                         tasks={k:records[k] for k in sorted(data)}))


if __name__=='__main__':
    os.umask(0o077)
    main()
