"""Counterexample-guided repair with frozen specifications and evidence-based fallback.

No grader imports or serialized scores. The two policies see identical proofs and
native replays. Neither accepts sampled or bounded agreement as a certificate.
"""
from dataclasses import replace
import json
import re
import subprocess

import cegis_all_run as old
import cegis_diagnose as induction
from guarded_specs import base, pair, require, signature, PARENT

check = old.check
POLICIES = ('strict','witness')
EXTRA_EDITS = 3


def public_rows(text, inputs):
    """Exact public literals, immediate neighbours, and truncations at byte boundaries."""
    values = set()
    for width,radix,digits,hx in re.findall(
            r"(?i)\b(?:(\d{1,4})'([hbod])([0-9a-f_]{1,128})|0x([0-9a-f_]{1,128}))\b",text):
        try:
            value = int((digits or hx).replace('_',''),dict(h=16,b=2,o=8,d=10)[radix.lower() or 'h'])
        except ValueError:
            continue
        if width and value.bit_length() > int(width):
            continue
        values.add(value)
    rows = []
    zero = dict.fromkeys((n for n,_ in inputs),0)
    for n,w in inputs:
        for v in sorted(values):
            if v.bit_length() > w:
                continue
            for x in [v,v-1,v+1]+[v % (1<<b) for b in range(8,v.bit_length(),8)]:
                if 0 <= x < 1<<w:
                    rows.append(zero | {n:x})
                    if len(rows) == 256:
                        return rows
    return rows


def directed(item, original, code, partner, issues):
    # Only combinational inputs can be assigned without a reset or an injected state.
    sig = signature(item)
    if sig.clock:
        return dict(rows=0,regressions=0)
    rows = [w['inputs'] for w in issues] + public_rows(item['question'],sig.inputs)
    unique = {tuple(sorted(r.items())):r for r in rows}
    rows = list(unique.values())
    if not rows or partner.original is None:
        return dict(rows=0,regressions=None)
    try:
        ref,err = pair.sim.python(partner.reference,replace(partner.signal,rows=rows,offset=0,tb=''))
        v0,e0 = check.simulate(sig,old.loop.upgrade_routes.top(item,original),rows)
        v1,e1 = check.simulate(sig,old.loop.upgrade_routes.top(item,code),rows)
        if err or e0 or e1:
            return dict(rows=len(rows),regressions=None)
        count = sum(x == p and y != p for x,y,p in zip(v0,v1,ref,strict=True))
        return dict(rows=len(rows),regressions=count)
    except (check.Invalid, subprocess.TimeoutExpired):
        return dict(rows=len(rows),regressions=None)


def gate(statuses, replays, before, after, probes, original_issues):
    if (statuses != ['proved','proved'] or not replays or not all(replays)
            or not original_issues or probes['regressions'] != 0 or before is None or after is None):
        return []
    if after >= before:
        return list(POLICIES)
    # Exploratory variant only. Respect unanimous, executable support on every
    # original counterexample even if average agreement falls on other inputs.
    if all(w['paired_python'] == w['expected'] == w['other_reading'] for w in original_issues):
        return ['witness']
    return []


def certify(folder, item, models, results):
    methods, statuses = [], []
    for i,r in enumerate(results):
        dst = folder/'AB'[i]
        state = r['status']
        method = 'direct' if state == 'proved' else None
        if state == 'bounded':
            c,s = [(dst/(name+'.lean')).read_text() for name in ('Circuit','Spec')]
            try:
                src,_ = induction.diagnose(signature(item),c,s,models[i]['reset'])
            except (check.Invalid,subprocess.TimeoutExpired):
                src = None
            if src:
                check.put(dst/'Relation.lean',src)
                state,method = 'proved','induction'
        if state == 'proved':
            name = 'Relation.lean' if method == 'induction' else 'Proof.lean'
            require(check.check_lean((dst/name).read_text())[0], 'Certificate failed recheck')
        statuses.append(state)
        methods.append(method)
    return statuses, methods


def regressions(item,code,models,issues):
    return [old.reproduce(item,code,{key:w[key], 'spec':w['expected']},
                          models['AB'.index(w['reading'])])
            for w in issues for key in ['rows' if 'rows' in w else 'inputs']]


def events(results,models,sig,partner,turn):
    evidence = []
    for i,r in enumerate(results):
        if r['status'] != 'counterexample':
            continue
        w = r['witness']
        field = 'rows' if 'rows' in w else 'inputs'
        if any(x.get(field)==w[field] and x['expected']==w['spec'] for x in evidence):
            continue
        require(w['rtl'] != w['spec'], 'Invalid discrepancy')
        evidence.append(dict(revision=turn,reading='AB'[i],actual=w['rtl'],expected=w['spec'],
                             paired_python=partner.observe(w),
                             other_reading=old.loop.expected_at(sig,models[1-i],w),
                             **{field:w[field]}))
    return evidence


def proposal(item, current, issues, i, reason):
    # Keep distinct constraints. Repeated failures need a different derivation,
    # not multiple identical copies of the previous text.
    distinct = {json.dumps([x.get('inputs',x.get('rows')),x['expected']],sort_keys=True):x
                for x in issues}
    extra = [
        'Re-derive the equations from the requirement. Track every bit through each update. '
        'For a table implement all rows including the default. Avoid reusing a failed equation.',
        'Start over with a different representation. Separate combinational next values from registers. '
        'Check old versus new state, edge priority, output latency and the first post-reset transaction.',
        'Derive a minimal direct implementation. Check field order, all public literals, signedness, '
        'and bit widths against the requirement. Do not truncate a constant to a smaller key.'
    ][i]
    if reason in ('invalid','unsupported','unknown','unreplayed'):
        extra += (' The previous implementation could not be verified. Prefer plain bitwise expressions, '
                  'concatenations, ternaries, explicit constants and simple register assignments. '
                  'Avoid loops, arrays, functions, generate blocks, procedural temporary variables and macros.')
    if reason == 'repeat':
        extra += ' You repeated a previous implementation. Use a structurally different expression.'
    return (old.loop.prompt(item,current,list(distinct.values()))+'\n'+extra+
            '\nThe listed actual values refer to earlier revisions. Recheck all constraints. '
            'If present, previous is the visible pre-edge output, packed MSB first.')


def work(dest,key,item,control,models,prior,ask):
    dest.mkdir(parents=True,exist_ok=True)
    codes = base.pool_codes(key,item,control['turns'])
    original = codes[control['native']]
    initial = base.digest(original)
    require(initial == control['pool'][control['native']], 'Incumbent changed')
    sig = signature(item)
    log, issues, accepted = [], [], {}
    calls = 0

    def finish(reason):
        main = accepted.get('strict',original)
        if main:
            check.put(dest/'Selected.sv',main)
        if 'witness' in accepted:
            check.put(dest/'Witness.sv',accepted['witness'])
        return dict(original=initial,selected=base.digest(main),
                    witness=base.digest(accepted.get('witness',original)),
                    reason='accepted' if 'strict' in accepted else reason,history=log,
                    attempts=calls,issues=len(issues),files=base.fingerprint(dest))

    if len(models)!=2 or not original:
        return finish('missing_pair' if original else 'no_native')
    if isinstance(models[0],dict) and (not models[0]['reset'] or models[0]['reset']!=models[1]['reset']):
        return finish('reset_conflict')
    for ch,model in zip('AB',models):
        check.put(dest/f'Spec{ch}.lean',old.loop.definition(sig,model))
    partner = old.partners.partner(key,item,control)
    if partner.original is None:
        return finish('no_partner')
    seen = {initial}
    def evaluate(name,code):
        folder = dest/name
        results = old.stage(folder,key,item,code,models)
        statuses,methods = certify(folder,item,models,results)
        row = dict(name=name,rtl=base.digest(code),statuses=statuses,methods=methods)
        log.append(row)
        return results,row

    results,first = evaluate('original',original)
    issues.extend(events(results,models,sig,partner,0))
    if not issues:
        return finish('no_witness')
    first_issues = issues.copy()
    current,reason = original,'counterexample'
    if prior:
        require(prior['original']==initial, 'Parent design changed')
        for event in (w for step in prior['history'] for w in step['issues']):
            if event not in issues:
                issues.append(event)
    # If the frozen interpretations contradict each other on a real trace, a
    # single design cannot meet both. Do not let the RTL agent rewrite them.
    def conflict():
        return any(w['other_reading'] is not None and w['other_reading']!=w['expected'] for w in issues)
    if conflict():
        return finish('conflicting_specs')

    def attempt(name,code,extend):
        nonlocal current,reason
        digest = base.digest(code)
        if not code or digest in seen:
            reason = 'repeat' if code else 'invalid'
            log.append(dict(name=name,rtl=digest,statuses=[reason]))
            return False
        seen.add(digest)
        results,row = evaluate(name,code)
        statuses = row['statuses']
        if statuses == ['proved','proved']:
            replays = regressions(item,code,models,issues)
            probes = directed(item,original,code,partner,issues)
            rate = partner.agreement(code)
            allowed = gate(statuses,replays,partner.original,rate,probes,first_issues)
            row.update(replays=replays,probes=probes,before=partner.original,after=rate,allowed=allowed)
            for policy in allowed:
                accepted[policy]=code
            # Once a full proof is reached, do not tune a proved design to match Python.
            return True
        if extend:
            new = events(results,models,sig,partner,len(log)-1)
            if new:
                current,reason = code,'counterexample'
                issues.extend(new)
            else:
                reason = next((s for s in statuses if s!='proved'),'unknown')
        return False

    # First re-verify a fully or partially certified terminal repair, if available.
    if prior:
        last = prior['history'][-1]
        if set(last['statuses']) <= {'bounded','proved'} and prior['attempts']:
            code = (PARENT/'repairs'/key/f"rtl_{prior['attempts']}"/'Native.sv').read_text()
            require(base.digest(code)==last['rtl'],'Archive changed')
            if attempt('prior',code,False):
                return finish('veto')
    for index,code in enumerate(codes):
        if not code or base.digest(code) in seen:
            continue
        if all(regressions(item,code,models,issues)) and attempt('pool_'+str(index),code,False):
            return finish('veto')
    # A fresh branch always starts from the original. No score, testbench or
    # implementation of either reference language is supplied to the RTL model.
    if prior:
        seen.update(v['rtl'] for v in prior['history'] if v['rtl'])
    for i in range(EXTRA_EDITS):
        prompt = proposal(item,current,issues,i,reason)
        if len(prompt.encode()) > 24000:
            return finish('context')
        answer = ask(dest/f'response{i}.json',prompt,1240+i,8192)
        calls += 1
        code = old.loop.compat.normalize(pair.prompts.extract_verilog(answer),
                                         pair.sim.rtlflow.interface(item['header'])['top'])
        if attempt('new_'+str(i),code,True):
            return finish('veto')
        if conflict():
            return finish('conflicting_specs')
    return finish('exhausted')
