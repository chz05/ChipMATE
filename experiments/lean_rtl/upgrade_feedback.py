"""Attribute checked disagreements without changing either side of the V+P baseline."""
import json

import enhanced_witness
import examples_bank
import examples_state
import upgrade_specs as u
import upgrade_prove as p
import upgrade_policy as policy
from upgrade_policy import routes
from upgrade_specs import ROOT, OLD, pair, base, require, check, LIMIT
from tri_inputs import spec_prompt

SCRIPTS=['enhanced_witness.py','upgrade_policy.py','upgrade_feedback.py']


def recover(folder,pool,groups):
    # Earlier Lean output may include inaccessible-user-name marks (e.g. p_x✝).
    count=0
    for a in policy.VISIBLE:
        if a not in groups or not groups[a]['spec']:
            continue
        home=OLD/'B/checks/all' if a=='B' else ROOT/'long_checks/all'
        spec=routes.definition(pool.key,a)
        by_code={}
        for i,r in enumerate(groups[a]['records']):
            if r['status'] in ('proved','counterexample') or r['index']!=i:
                continue
            paths=[ROOT/'routes/all'/pool.key/a/str(i)/'new']
            if r.get('reason')=='no_certificate':
                paths.insert(0,home/pool.key/str(i))
            for src in paths:
                for log in sorted(src.glob('*/diagnostic.txt')):
                    design=(src/'Design.sv').read_text()
                    require(design==routes.top(pool.item,pool.codes[i]) and
                            (src/'Spec.lean').read_text()==spec,'Stale candidate diagnostic')
                    witness=enhanced_witness.recover(folder/a/str(i),pool.sig,design,
                                (src/'Circuit.lean').read_text(),spec,log.read_text())
                    if witness:
                        by_code[pool.codes[i]]=witness
                        break
                if pool.codes[i] in by_code:
                    break
        for i,r in enumerate(groups[a]['records']):
            if pool.codes[i] in by_code:
                require(r['status']!='proved','Contradictory certificate')
                groups[a]['records'][i]=dict(r,status='counterexample',witness=by_code[pool.codes[i]])
        count+=len(by_code)
    return count


def state_source(k,a):
    home={'C':OLD/'C/specs','D_state':ROOT/'long','split':ROOT/'decomp'}[a]
    return pair.read(next(iter(sorted((home/'all'/k).glob('state[01].json')))))


def witness(pool,name,r):
    if 'witness' in r:
        return r['witness']
    if not policy.sequence(name):
        raise ValueError('Missing visible counterexample')
    home={'C':OLD/'C/checks','D_state':ROOT/'long_checks','split':ROOT/'decomp_checks'}[name]
    parent=home/'all'/pool.key
    if name!='C':
        parent=parent/'steps'
    return pair.read(parent/str(r['index'])/'trace_witness.json')


def references(pool,a,i,r,example):
    if not policy.sequence(a) and not r.get('diagnostic_only'):
        return pool.votes(a,i,r)
    # A hidden Python reference has no injectable initial state. Only feed
    # traces with a checked reset. Never treat Python as a proof.
    if r.get('diagnostic_only'):
        return []
    model=state_source(pool.key,a)
    if not model.get('reset'):
        return []
    reset=model['reset']
    if example['rows'][0].get(reset[0])!=reset[1]:
        return []
    return p.temporal.references(pool.key,pool.item,example)


def attribute(pool,groups,index):
    issues=[]
    for name,ob in groups.items():
        if not ob['records']:
            continue
        r=ob['records'][index]
        if r['status']!='counterexample':
            continue
        event=witness(pool,name,r)
        votes=references(pool,name,index,r,event)
        r['votes']=votes
        why=policy.attribute(votes)
        # Public equations outrank a vote and cannot be rewritten.
        if (why=='suspect_spec' and not policy.sequence(name) and
                ob['kind'] not in ('single','agreement')):
            why='ambiguous'
        issues.append(dict(name=name,votes=votes,why=why,witness=event,
                           diagnostic_only=bool(r.get('diagnostic_only'))))
    return issues


def repair_prompts(pool,issue):
    state=policy.sequence(issue['name'])
    event=issue['witness']
    if state:
        old=state_source(pool.key,issue['name'])
        text=json.dumps(old,sort_keys=True)
        requests=[examples_state.prompt(pool.item,pool.sig,i) for i in (0,1)]
    else:
        text=routes.definition(pool.key,issue['name'])
        prompt=examples_bank.augment(pool.item,spec_prompt(pool.item,pool.sig))
        requests=[prompt,prompt+'\nDerive each output from the original requirement independently.']
    # Only the revision sees the disputed interpretation and two observations.
    requests[0]+=(
        '\nReview this earlier specification against the public requirement. '
        'A checked disagreement is included. Neither observation is ground truth. '
        'Do not hardcode the witness. Return a complete general specification using '
        'the original format or UNSUPPORTED if the semantics are ambiguous.\n'+
        text+'\nDisagreement:\n'+json.dumps(event,sort_keys=True))
    return requests


def attempt(folder,pool,index,issue,ask):
    seq=policy.sequence(issue['name'])
    a='C' if seq else 'B'
    prompts=repair_prompts(pool,issue)
    # Conservative bound in bytes also covers the template; skip, never clip a specification.
    if any(len(q.encode())>15500 for q in prompts):
        return 'context'
    values=[]
    for i,prompt in enumerate(prompts):
        dst=folder/f'answer{i}.json'
        text=ask(dst,prompt,920+i,LIMIT)
        status,value=u.classify(a,pool.item,text,pair.read(dst)['finish'])
        if not value:
            return 'reading_'+status
        values.append(value)
    code=pool.codes[index]
    if seq:
        for i,v in enumerate(values):
            pair.seal(folder/f'state{i}.json',v)
        result=p.state_checks(folder/'check',pool.key,pool.item,[code],folder,[0,1])
        if not result['agreement']:
            return 'no_agreement'
        row=result['records'][0]
    else:
        agreement=p.verify.select_spec.certify(pool.sig,*values)
        if not agreement:
            return 'no_agreement'
        check.put(folder/'Agreement.lean',agreement)
        row=routes.verify_one(folder/'check',pool.item,code,values[0],pool.sig,primary=True)
    return row['status']


def review(folder,pool,groups,states,ask):
    restored=recover(folder/'witnesses',pool,groups)
    i=states['import']['index']
    issues=attribute(pool,groups,i)
    result=policy.apply(pool,i,groups)
    causes={r['why'] for r in issues}
    reason='none' if not causes else next(iter(causes)) if len(causes)==1 else 'ambiguous'
    retry='none'
    # Disputed interpretations cannot trigger a change by majority alone.
    if result['switch'] and reason!='suspect_rtl':
        result=policy.apply(pool,i,groups,False)
    if reason=='suspect_spec' and not result['proved'] and not any(r['diagnostic_only'] for r in issues):
        retry=attempt(folder,pool,i,issues[0],ask)
        if retry=='proved':
            result.update(proved=True,agreement=True,bounded=False)
    states['witness']=result
    return dict(states=states,recovered=restored,attribution=reason,repair=retry,
                issues=[{k:v for k,v in r.items() if k!='witness'} for r in issues],
                files=u.fingerprint(folder))


def config():
    return dict(scripts=base.versions(SCRIPTS),routes=pair.sha(ROOT/'routes/sealed.json'),
                limit=LIMIT,seeds=[920,921],inputs=routes.settings())


def run():
    from contextlib import ExitStack
    data,stages=policy.load()
    dest=ROOT/'repair'
    with ExitStack() as stack:
        endpoint=u.Fleet(stack,6)
        def one(k):
            return review(dest/'all'/k,*stages(k),endpoint.ask)
        u.execute(dest,config,sorted(data),one,min(24,endpoint.workers))


if __name__=='__main__':
    import os
    os.umask(0o077)
    run()
