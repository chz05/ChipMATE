"""Evaluate only frozen alternatives after both phases pass offline replay."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import os
from pathlib import Path

import arb_fresh as runner
from arb_fresh import OUT, PUBLIC, base, pair, parent, require
import arb_trace as trace


def frozen():
    record = trace.verify()
    extra = pair.read(PUBLIC/'trace.json')
    f = pair.read(trace.WORK/'frozen.json')
    require(extra==pair.read(trace.WORK/'audit.json') and
            extra['frozen']==pair.sha(trace.WORK/'frozen.json') and
            extra['config']==trace.config()==f['config'] and extra['tasks']==f['tasks']
            and f['files']==base.fingerprint(trace.WORK/'work'),'Changed continuation')
    require(len(record['tasks'])==297 and extra['tasks'].keys()=={
        k for k,r in record['tasks'].items() if trace.resume(r)},'Wrong continuation set')
    return (pair.sha(PUBLIC/'choices.json'),pair.sha(PUBLIC/'trace.json'),
            record['tasks'],extra['tasks'])


def jobs():
    digest,continuation,rows,extra = frozen()
    data,ctrl,records,decisions,_ = runner.inputs()
    require(rows.keys()==data.keys(),'Incomplete task set')
    todo = {}
    def add(k,d,code):
        require(d!=records[k]['baseline'] and sha256(code).hexdigest()==d,'Changed design')
        todo[k,d] = code
    for k,r in rows.items():
        require(r['control']==decisions[k]['guarded_step'],'Changed control')
        if r['action']=='keep':
            continue
        require(r['control']=='original' and records[k]['gate']=='proved'
                and records[k]['law']!='conflict','Ineligible change')
        if r['promotion']:
            require(r['action']=='promote' and not r['attempts'],'Mixed branches')
            offer = r['promotion'][0]
            require(offer['digest']==ctrl[k]['pool'][offer['slot']],'Wrong slot')
            code = base.pool_codes(k,data[k],ctrl[k]['turns'])[offer['slot']].encode()
            add(k,offer['digest'],code)
        # Include all fully proved, replay-correct candidates for a diagnostic only.
        # No verdict can be used to choose between them.
        for folder,attempts in [(OUT,r['attempts']),(trace.WORK,extra.get(k,[]))]:
            for n,h in enumerate(attempts,1):
                if h['status']!='proved' or not h['replayed'] or not all(h.get('prior_replays',[])):
                    continue
                require(h['certificate'] and h['method'] in ('direct','induction') and
                        h['replays'] and all(h['replays']),'Invalid certificate')
                add(k,h['digest'],(folder/'work'/k/f'check{n}'/'Native.sv').read_bytes())
    return digest,continuation,data,todo


def grade():
    digest,continuation,data,todo = jobs()
    from specfirst_score import score
    dest = OUT/'evaluation'
    dest.mkdir(mode=0o700,exist_ok=True)
    require(dest.resolve()==dest,'Unexpected evaluation path')
    dataset = Path(os.environ['VE_DATA']).resolve()
    def config():
        return dict(choices=digest,continuation=continuation,grader=pair.sha(Path(__file__)),
                    runner=score.protocol(digest,dataset,data))
    cfg = config()
    identity = score.ve.seal(dest/'scoring.json',cfg)
    other = {}
    if any(not k.startswith('vev2/') for k,d in todo):
        other,_ = score.study.inputs(False,{k for k in data if not k.startswith('vev2/')},None)
    def evaluate(job):
        k,d = job
        status = score.evaluate(dest,dataset,other,identity,k,d,todo[job])[0]
        require(status in {'pass','mismatch','compile_fail','simulation_fail','timeout','run_timeout'},
                'Unexpected evaluator status')
        return dict(task=k,digest=d,result=status)
    with ThreadPoolExecutor(6) as pool:
        grades = list(pool.map(evaluate,sorted(todo)))
    require(frozen()[:2]==(digest,continuation) and config()==cfg and pair.sha(dest/'scoring.json')==identity,
            'Benchmark inputs changed')
    output = dict(choices=digest,continuation=continuation,grader=cfg['grader'],protocol=identity,grades=grades)
    pair.seal(dest/'outcomes.json',output)
    pair.seal(PUBLIC/'outcomes.json',output)
    print('Evaluated',len(todo),'distinct approved or diagnostic designs')


if __name__=='__main__':
    os.umask(0o077)
    with parent.readings.locked(True):
        grade()
