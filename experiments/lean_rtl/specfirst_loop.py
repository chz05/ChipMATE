"""CEGIS downstream of a checked spec agreement. RTL is always checked against A alone."""
import json
import guarded_loop as parent
from guarded_loop import base, pair, require, check, old, signature
from specfirst_specs import digest

MAX_EDITS=3
MAX_TOKENS=8192


def allow(statuses, replays, before, after, probes, original_issue):
    """A=B is mandatory upstream. Keep the paired Python exception on the original witness."""
    if (statuses!=['proved'] or not replays or not all(replays) or before is None
            or after is None or probes['regressions']!=0 or not original_issue):
        return False
    return after>=before or original_issue['paired_python']==original_issue['expected']


def check_design(folder,k,item,code,a):
    # The sole call to the Verilog importer and theorem builder for this candidate.
    results=old.stage(folder,k,item,code,[a])
    require(len(results)==1, 'Expected one circuit obligation')
    statuses,methods=parent.certify(folder,item,[a],results)
    return results[0],statuses,methods


def event(result,partner,revision):
    w=result['witness']
    require(w['rtl']!=w['spec'],'Invalid counterexample')
    key='inputs' if 'inputs' in w else 'rows'
    return dict(revision=revision,reading='A',actual=w['rtl'],expected=w['spec'],
                paired_python=partner.observe(w),**{key:w[key]})


def request(item,current,issues,turn,reason):
    text=parent.proposal(item,current,issues,turn,reason)
    return text.replace('The other reading and the independently paired Python model are cross-checks. null means\n'
                        'unavailable. They can be wrong.', 'The paired Python prediction is a cross-check. '
                        'null means unavailable. It can be wrong.')


def work(dest,k,item,control,approved,prior,ask):
    """The caller has validated the agreement receipt. This function never receives B."""
    dest.mkdir(parents=True,exist_ok=True)
    codes=base.pool_codes(k,item,control['turns'])
    original=codes[control['native']]
    initial=base.digest(original)
    require(initial==control['pool'][control['native']],'Changed baseline')
    log=[]
    issues=[]
    calls=0
    selected=original
    def finish(reason):
        if selected:
            check.put(dest/'Selected.sv',selected)
        return dict(original=initial,selected=base.digest(selected),reason=reason,history=log,
                    attempts=calls,issues=len(issues),files=base.fingerprint(dest))
    if approved is None:
        return finish('spec_gate')
    if not original:
        return finish('no_native')
    a=approved['spec']
    require(approved['digest']==digest(a) and approved['agreement'],'Unbound specification')
    partner=old.partners.partner(k,item,control)
    if partner.original is None:
        return finish('no_partner')
    sig=signature(item)
    check.put(dest/'SpecA.lean',old.loop.definition(sig,a))
    seen={initial}
    def evaluate(name,code):
        result,statuses,methods=check_design(dest/name,k,item,code,a)
        row=dict(name=name,rtl=base.digest(code),statuses=statuses,methods=methods)
        log.append(row)
        return result,row
    result,first=evaluate('original',original)
    if first['statuses']!=['counterexample']:
        return finish('no_witness')
    issues.append(event(result,partner,0))
    current,reason=original,'counterexample'

    def replay(code):
        return [old.reproduce(item,code,{field:w[field], 'spec':w['expected']},a)
                for w in issues for field in ['rows' if 'rows' in w else 'inputs']]

    def attempt(name,code,extend):
        nonlocal current,reason,selected
        key=base.digest(code)
        if not code or key in seen:
            reason='repeat' if code else 'invalid'
            log.append(dict(name=name,rtl=key,statuses=[reason]))
            return False
        seen.add(key)
        result,row=evaluate(name,code)
        if row['statuses']==['proved']:
            replays=replay(code)
            probes=parent.directed(item,original,code,partner,issues)
            rate=partner.agreement(code)
            ok=allow(row['statuses'],replays,partner.original,rate,probes,issues[0])
            row.update(replays=replays,probes=probes,before=partner.original,after=rate,allowed=ok)
            if ok:
                selected=code
            return True
        if extend:
            reason=row['statuses'][0]
            if reason=='counterexample':
                current=code
                issues.append(event(result,partner,len(log)-1))
        return False

    # Same candidate order as the guarded policy. Historical diagnostics are
    # deliberately discarded: they could come from a now superseded specification.
    if prior:
        require(prior['original']==initial,'Different prior submission')
        last=prior['history'][-1]
        if prior['attempts'] and set(last['statuses']) <= {'bounded','proved'}:
            code=(parent.PARENT/'repairs'/k/f"rtl_{prior['attempts']}"/'Native.sv').read_text()
            require(base.digest(code)==last['rtl'],'Changed historical RTL')
            if attempt('prior',code,False):
                return finish('accepted' if selected!=original else 'veto')
    for index,code in enumerate(codes):
        if code and base.digest(code) not in seen and all(replay(code)):
            if attempt('pool_'+str(index),code,False):
                return finish('accepted' if selected!=original else 'veto')
    for i in range(MAX_EDITS):
        prompt=request(item,current,issues,i,reason)
        if len(prompt.encode())>24000:
            return finish('context')
        answer=ask(dest/f'response{i}.json',prompt,1240+i,MAX_TOKENS)
        calls+=1
        code=old.loop.compat.normalize(pair.prompts.extract_verilog(answer),
                                      pair.sim.rtlflow.interface(item['header'])['top'])
        if attempt('new_'+str(i),code,True):
            return finish('accepted' if selected!=original else 'veto')
    return finish('exhausted')
