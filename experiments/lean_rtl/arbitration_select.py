"""Proof and selection within a frozen native V+P pool. No inference or scoring."""
import subprocess

import specfirst_loop as loop
from specfirst_loop import base, check, old, pair, parent, require, signature


def covered(prop, spec, rows, output):
    """A single conditional property can support only the output and edges it covers."""
    if prop.get('status') != 'partial' or prop.get('output') != output or not rows:
        return False
    if any(rows[-1].get(n) != x for n,x in prop['when'].items()):
        return False
    cycle = prop['cycle']
    if cycle is None:
        return isinstance(spec,str)
    if not isinstance(spec,dict):
        return False
    pin, asserted = spec['reset']
    if cycle==0:
        return rows[-1].get(pin)==asserted
    return cycle==1 and len(rows)>=2 and rows[-2].get(pin)==asserted


def disputed(prop, spec, w):
    if not w:
        return False
    rows = w['rows'] if 'rows' in w else [w['inputs']]
    changes = [k for k,v in w['spec'].items() if w['rtl'][k]!=v]
    return bool(changes) and all(covered(prop,spec,rows,k) for k in changes)


def covers_losses(prop, spec, partner, original, candidate):
    """Check each newly lost Python match, not just the change in mean."""
    # A visible-state property can depend on previous outputs. We cannot
    # substitute the native model's state when those histories diverge.
    signal = partner.signal
    if signal.offset and isinstance(spec,str):
        return False
    old_values, bad_old = pair.sim.verilog(original,signal)
    new_values, bad_new = pair.sim.verilog(candidate,signal)
    refs, bad_py = partner.trace
    if bad_old or bad_new or bad_py:
        return False
    losses = 0
    for t,(x,y,p) in enumerate(zip(old_values,new_values,refs,strict=True),signal.offset):
        for port,_ in signal.outputs:
            if x.get(port) is not None and x[port]==p.get(port) and y.get(port)!=p.get(port):
                losses += 1
                if y.get(port) is None or not covered(prop,spec,signal.rows[max(0,t-1):t+1],port):
                    return False
    return losses>0


def verdict(law, witness, replayed, before, after, regressions, python_support, justified):
    """Called only for a fully proven alternative to an unproved original."""
    if law=='conflict' or not replayed:
        return 'reject'
    if before is not None and (after is None or regressions is None):
        return 'reject'
    if before is not None and regressions==0 and (after>before or (witness and after==before)):
        return 'strict'
    # Complete requirements, including an explicit default or every table row,
    # outrank paired simulation. A generated partial law alone never does.
    if law=='proved':
        return 'complete_law'
    if not witness or before is None or regressions!=0:
        return 'reject'
    if python_support:
        return 'witness'
    if law=='partial' and justified:
        return 'dispute'
    return 'reject'


def order(choices):
    """On identical proof strength prefer the original Python partner, then earliest slot."""
    if not choices:
        return None
    return max(choices, key=lambda x: (x['after'] if x['after'] is not None else -1, -x['index']))


def decide(history, original, law):
    if not history:
        return original, original, 'empty'
    if any(h['status']=='proved' and h['digest']==original for h in history):
        return original, original, 'incumbent_proved'
    if law=='conflict':
        return original, original, 'property_conflict'
    proven = [h for h in history if h['status']=='proved']
    if not proven:
        return original, original, 'no_proof'
    safe = order([h for h in proven if h.get('decision')=='strict'])
    approved = safe or order([h for h in proven if h.get('decision') in
                             ('witness','complete_law','dispute')])
    return (safe['digest'] if safe else original, approved['digest'] if approved else original,
            approved['decision'] if approved else 'retained')


def verify_candidate(folder,k,item,code,a,index):
    try:
        result, states, methods = loop.check_design(folder,k,item,code,a)
    except (subprocess.TimeoutExpired, RecursionError, OverflowError):
        result, states, methods = {}, ['unknown'], [None]
    entry = dict(index=index, digest=base.digest(code), status=states[0], method=methods[0])
    if entry['status']=='counterexample':
        entry['witness'] = result['witness']
    if entry['status']=='proved':
        require(methods[0] in ('direct','induction'), 'Invalid method')
        proof = folder/'A'/('Proof.lean' if methods[0]=='direct' else 'Relation.lean')
        spec = old.loop.definition(signature(item),a)
        require((folder/'A'/'Spec.lean').read_text()==spec and spec in proof.read_text()
                and pair.sha(folder/'Native.sv')==entry['digest'], 'Unbound proof')
        entry['certificate'] = pair.sha(proof)
    return entry


def review(item, codes, original, partner, evidence, witness, history):
    spec = evidence['models'][0]
    prop = evidence['independent']
    before = partner.original
    prediction = partner.observe(witness) if witness and before is not None else None
    support = bool(witness and prediction==witness['spec'])
    for h in history:
        if h['status']!='proved':
            continue
        code = codes[h['index']]
        replay = not witness or old.reproduce(item,code,witness,spec)
        rate = partner.agreement(code) if before is not None else None
        # Keep the original literal-directed regression guard for combinational circuits.
        issues = [witness] if witness else []
        probes = parent.directed(item,original,code,partner,issues) if before is not None else {}
        # No literal or trace to probe is distinct from a failed nonempty simulation.
        if before is not None and not issues and probes.get('rows') == 0:
            probes = dict(rows=0, regressions=0)
        regressions = probes.get('regressions')
        relevant = disputed(prop,spec,witness)
        justified = (relevant and before is not None and rate is not None and rate<before
                     and covers_losses(prop,spec,partner,original,code))
        decision = verdict(evidence['law'],bool(witness),replay,before,rate,regressions,support,justified)
        h.update(before=before, after=rate, replayed=replay, probes=probes, python_support=support,
                 property_covers_issue=relevant, property_covers_losses=justified, decision=decision)


def work(folder,k,item,ctrl,evidence,previous):
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    codes = base.pool_codes(k,item,ctrl['turns'])
    ids = [base.digest(c) for c in codes]
    require(ids==ctrl['pool'] and len(ids)==ctrl['turns']*pair.PAIRS,'Changed pool')
    incumbent = ctrl['native']
    original = ids[incumbent]
    require(original==previous['original'], 'Changed original')
    by_hash = {}
    for i,digest in enumerate(ids):
        if digest:
            by_hash.setdefault(digest,i)
    history = []
    if evidence['gate']!='proved':
        strict, chosen, reason = original, original, 'no_agreement'
    else:
        a = evidence['models'][0]
        # No short-circuit when the winner passes. A duplicate borrows the
        # exact theorem for its byte-identical copy in this task only.
        for index in by_hash.values():
            h = verify_candidate(folder/f'v{index}',k,item,codes[index],a,index)
            history.append(h)
        first = next((h for h in history if h['digest']==original), None)
        if (first and first['status']!='proved' and evidence['law']!='conflict'
                and any(h['status']=='proved' for h in history)):
            partner = old.partners.partner(k,item,ctrl)
            review(item,codes,codes[incumbent],partner,evidence,first.get('witness'),history)
        strict,chosen,reason = decide(history,original,evidence['law'])
    prior = previous['selected']
    return dict(baseline=original, previous=prior, strict=strict, pool=chosen,
                combined=prior if prior!=original else chosen, override=chosen!=strict,
                slots=len(codes), unique=len(by_hash), checked=len(history),
                proved=sum(h['status']=='proved' for h in history), history=history,
                reason=reason, files=base.fingerprint(folder),
                **{x:evidence[x] for x in ('gate','initial','law','law_kind','spec_calls','property_calls')})
