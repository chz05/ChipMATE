"""Optional second repair pass with edge- and bit-level diagnostics, before grading."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import tempfile
from textwrap import dedent

import arb_fresh as first
import examples_replay
from arb_fresh import OUT, PUBLIC, archive, base, pair, parent, policy, require, select, u

WORK = OUT/'trace'
SEED = first.SEED+first.N


def resume(r):
    # Changing the implementation cannot settle an uncorroborated state assumption.
    return r['action']=='generate' and not any(h['status']=='proved' for h in r['attempts'])


def bits(actual, expected):
    return {p:[i for i in range((v^actual[p]).bit_length()) if (v^actual[p])>>i & 1]
            for p,v in expected.items() if actual[p]!=v}


def details(item,spec,original,w):
    sig = select.signature(item)
    explanation = dict(differing_output_bits_LSB_zero=bits(w['rtl'],w['spec']))
    if 'rows' in w:
        rows = w['rows']
        source = examples_replay._definitions(sig,spec,spec)
        values = examples_replay._execute(source,sig,spec['bits'],spec['bits'],[rows])
        outputs = archive.trace(sig,item,original,rows)
        steps = []
        for i,(raw,_) in enumerate(values):
            expected = {}
            for name,width in reversed(sig.outputs):
                expected[name] = raw % (1<<width)
                raw >>= width
            steps.append(dict(edge=i+1,inputs=rows[i],spec=expected,next_state=raw))
            if outputs and outputs[-1]==w['rtl']:
                steps[-1]['original'] = outputs[i]
        require(steps[-1]['spec']==w['spec'],'Prediction changed on the trace')
        explanation['post_edge'] = steps
    elif not sig.clock and select.check.bits(sig)<=5:
        body = dedent(spec.split(':=',1)[1])
        body = re.sub(r'\blocal_([a-zA-Z_]\w*)',r'\1',body)
        require(select.check.lean._definition('spec',sig.inputs,sig.outputs,body)==spec,
                'Truth table not bound to spec')
        rows = select.check.domain(sig)
        values = select.check.values(sig,body,rows)
        require(values[rows.index(w['inputs'])]==w['spec'],'Prediction changed on the input')
        explanation['spec_table'] = list(zip(rows,values,strict=True))
    return json.dumps(explanation,separators=(',',':'))


def prior_witnesses(key,item,record,spec,pool):
    result = []
    for n,h in enumerate(record['attempts'],1):
        d = h['digest']
        if d:
            pool.setdefault(d,None)
        if h['status']!='counterexample':
            continue
        code = (OUT/'work'/key/f'check{n}'/'Native.sv').read_text()
        require(base.digest(code)==d,'Prior repair changed')
        with tempfile.TemporaryDirectory() as tmp:
            check = select.verify_candidate(Path(tmp)/'test',key,item,code,spec,n)
            require(check['status']=='counterexample' and
                    first.confirmed(item,code,check['witness'],spec),'Lost prior witness')
            result.append(check['witness'])
    return result


def augment(prompt,info,earlier,spec,item,n):
    sig = select.signature(item)
    model = select.old.loop.definition(sig,spec)
    if model not in prompt:
        prompt += '\nGenerated Lean model:\n'+model
    ports = ', '.join(f'{p}[{w}]' for p,w in sig.outputs)
    layout = f"Upper {spec['bits']} result bits are next state. " if isinstance(spec,dict) else ''
    hints = [
        'Derive one fixed-width expression per signal. Check bit ranges and reset polarity.',
        'Draw the transition equations mentally, then implement them directly. Avoid redundant state.',
        'Use plain continuous assignments and explicit-width slices where possible.',
        'Use a different structure. Work from output equations back to their inputs.',
        'Reconcile the public requirements with the equations and verify each port width.'
    ]
    note = f"""
Additional diagnostics from the same generated spec, not an external answer:
{info}
{layout}Packed outputs MSB to LSB (name[width]): {ports}.
In Lean, n#w is an unsigned w-bit constant n, ++ concatenates high then low,
extractLsb' i w x selects w bits starting at x[i]. Logical shifts discard overflow.
Do not hardcode vectors. {hints[n]}
"""
    history = json.dumps(earlier,separators=(',',':'))
    if earlier and len((prompt+note+history).encode())<23000:
        note += '\nOther failed revisions (actual RTL versus predicted spec):\n'+history
    require(len((prompt+note).encode())<=24000,'Trace context exceeded')
    return prompt+note


def continuation(key,item,ctrl,parent_row,prior_row,evidence,archives,folder,ask):
    spec = pair.read(parent.evidence.ROOT/'checks'/(key+'.json'))['models'][0]
    original = parent_row['baseline']
    origin = next(h for h in parent_row['history'] if h['digest']==original)
    pool = archive.programs(key,item,ctrl,archives)
    earlier = prior_witnesses(key,item,prior_row,spec,pool)
    info = details(item,spec,pool[original][2],origin['witness'])
    def send(path,prompt,seed,cap):
        n = seed-first.SEED
        return ask(path,augment(prompt,info,earlier,spec,item,n),SEED+n,cap)
    attempts = first.repair(folder,key,item,ctrl,pool,evidence,origin,spec,send)
    last = attempts[-1]
    if last['accepted']:
        code = (folder/f'check{len(attempts)}'/'Native.sv').read_text()
        require(base.digest(code)==last['digest'],'Unbound candidate')
        last['prior_replays'] = [select.old.reproduce(item,code,x,spec) for x in earlier]
        last['accepted'] = all(last['prior_replays'])
    print(key,[h['status'] for h in attempts],'accepted',last['accepted'],flush=True)
    return attempts


def verify():
    record = pair.read(PUBLIC/'choices.json')
    require(pair.read(OUT/'audit.json')==record['audit']==dict(frozen=pair.sha(OUT/'frozen.json')) and
            record['config']==first.snapshot() and record['tasks']==pair.read(OUT/'frozen.json')['tasks']
            and pair.read(OUT/'frozen.json')['files']==base.fingerprint(OUT/'work'),'Changed prefix')
    return record


def config():
    return dict(parent=pair.sha(PUBLIC/'choices.json'),script=pair.sha(Path(__file__)),
                seed=SEED,attempts=first.N)


def run(replay):
    records = verify()['tasks']
    cfg = config()
    data,controls,rows,_,archives = first.inputs()
    evidence,_ = policy.validated()
    keys = sorted(k for k,r in records.items() if resume(r))
    with ExitStack() as stack:
        if replay:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            def ask(path,prompt,seed,limit):
                record = pair.read(WORK/'work'/path.relative_to(root))
                text = u.validate(record,u.payload('V',prompt,seed,limit))
                path.parent.mkdir(parents=True,exist_ok=True)
                pair.seal(path,record)
                return text
        else:
            require(not (OUT/'evaluation').exists(),'Generation already closed')
            root = WORK/'work'
            pair.seal(WORK/'config.json',cfg)
            ask = u.Endpoint('V',stack).ask
        require(pair.read(WORK/'config.json')==cfg,'Changed continuation protocol')
        def task(k):
            return continuation(k,data[k],controls[k],rows[k],records[k],
                                evidence[k],archives,root/k,ask)
        with ThreadPoolExecutor(12) as pool:
            extra = dict(zip(keys,pool.map(task,keys),strict=True))
        files = base.fingerprint(root)
        require(files==base.fingerprint(WORK/'work') and config()==cfg,'Changed continuation')
        require({str(p.relative_to(root)) for p in root.rglob('v*.json')}==
                {f'{k}/v{i+1}.json' for k,r in extra.items() for i in range(len(r))},
                'Extra response')
        obj = dict(config=cfg,tasks=extra,files=files)
        if replay:
            require(pair.read(WORK/'frozen.json')==obj,'Replay changed')
            record = dict(config=cfg,tasks=extra,frozen=pair.sha(WORK/'frozen.json'))
            pair.seal(WORK/'audit.json',record)
            pair.seal(PUBLIC/'trace.json',record)
        else:
            pair.seal(WORK/'frozen.json',obj)
        print('Replayed' if replay else 'Frozen',len(keys),'continuations,',
              sum(map(len,extra.values())),'calls')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replay',action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    WORK.mkdir(parents=True,exist_ok=True)
    with parent.readings.locked(True):
        run(args.replay)
