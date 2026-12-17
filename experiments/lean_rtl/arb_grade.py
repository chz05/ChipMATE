"""Black-box grading only after selection, restricted to digests chosen by a frozen arm."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path

import arb_policy as policy
import arb_replay as replay
from arb_replay import OUT, PUBLIC, base, pair, require


def check():
    tasks, choices = policy.validated()
    for name in ('evidence.json','freeze.json'):
        require(pair.sha(OUT/name)==pair.sha(PUBLIC/name),'Private freeze differs')
    require(pair.read(OUT/'audited.json')==dict(evidence=pair.sha(OUT/'evidence.json'))
            and pair.read(OUT/'evidence.json')['config']==replay.config(),'Unaudited choices')
    return tasks, choices, pair.sha(OUT/'freeze.json')


def grade():
    tasks, decisions, freeze = check()
    _, data, controls, rows = replay.parent.validated()
    archive = replay.sources()
    todo = {}
    for key, decision in decisions.items():
        picked = sorted(set(decision.values())-{'original'})
        if not picked:
            continue
        pool = replay.programs(key,data[key],controls[key],archive)
        for d in picked:
            code = pool[d][2].encode()
            require(d!=rows[key]['baseline'] and tasks[key]['baseline']==rows[key]['baseline']
                    and policy.sha256(code).hexdigest()==d, 'Design mismatch')
            todo[key,d] = code

    # Keep all benchmark access in the existing evaluator, after the complete freeze.
    from specfirst_score import score
    dest = OUT/'evaluation'
    dest.mkdir(mode=0o700,exist_ok=True)
    require(dest.resolve()==dest,'Indirect cache')
    dataset = Path(os.environ['VE_DATA']).resolve()
    def protocol():
        return dict(decisions=freeze, scorer=pair.sha(Path(__file__)),
                    runner=score.protocol(freeze,dataset,data))
    config = protocol()
    identity = score.ve.seal(dest/'scoring.json',config)
    other, _ = score.study.inputs(False,{k for k in data if not k.startswith('vev2/')},None)
    def evaluate(job):
        key, digest = job
        result = score.evaluate(dest,dataset,other,identity,key,digest,todo[job])[0]
        require(result in ('pass','mismatch','compile_fail','timeout','simulation_fail','run_timeout'),
                'Unexpected evaluator status')
        return dict(task=key,digest=digest,result=result)
    with ThreadPoolExecutor(6) as pool:
        grades = list(pool.map(evaluate,sorted(todo)))
    require(check()==(tasks,decisions,freeze) and protocol()==config
            and pair.sha(dest/'scoring.json')==identity,'Scoring inputs changed')
    obj = dict(freeze=freeze,scorer=config['scorer'],protocol=identity,grades=grades)
    pair.seal(dest/'outcomes.json',obj)
    pair.seal(PUBLIC/'outcomes.json',obj)
    print('Graded',len(todo),'unique choices after replay')


if __name__=='__main__':
    os.umask(0o077)
    with replay.parent.readings.locked(True):
        grade()
