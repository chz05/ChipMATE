"""Offline black-box evaluation. Verify both immutable arms before opening any grade."""
import fcntl
import json
import os
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import cegis_score as primary
from cegis_score import base, pair, require, score
from guarded_run import OUT, specs, config, loop


def frozen():
    digest, data, controls, strict, changes = primary.frozen(OUT)
    record = pair.read(OUT/'frozen.json')
    audit = pair.read(OUT/'audited.json')
    _,_,plan = specs.source()
    require(audit == dict(frozen=digest,replayed=len(plan)) and
            record['tasks'].keys()==plan.keys() and record['manifest']==config(data,plan),
            'Replay is required before evaluation')
    witness = record['witness']
    require(witness.keys() == strict.keys(), 'Incomplete comparison')
    native = {k:c['pool'][c['native']] for k,c in controls.items()}
    for k,choice in witness.items():
        require(strict[k] in (native[k],choice),'Strict decisions are not a subset')
        if choice == native[k]:
            continue
        row = record['tasks'][k]
        entry = row['history'][-1]
        expected = list(loop.POLICIES) if strict[k]!=native[k] else ['witness']
        require(row['witness']==choice==entry['rtl'] and entry['statuses']==['proved','proved']
                and entry['allowed']==expected and entry['replays'] and all(entry['replays'])
                and entry['probes']['regressions']==0 and len(record['sources'][k])==2,
                'Missing proof, witness or policy evidence')
        path = OUT/'repairs'/k
        for name,method in zip('AB',entry['methods'],strict=True):
            certificate='Relation.lean' if method=='induction' else 'Proof.lean'
            proof=score.read_file(path/entry['name']/name/certificate).decode()
            require(loop.check.check_lean(proof)[0], 'Certificate did not replay')
        code = score.read_file(path/'Witness.sv')
        top = score.mate_sim.rtlflow.interface(data[k]['header'])['top']
        require(score.ve.digest(code)==choice and
                score.mate_sim.prepare_dut(code.decode(),top)==code.decode().strip(),
                'Invalid submission')
        changes[k] = code
    return digest,data,controls,native,strict,witness,changes


def grade():
    with (OUT/'run.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        snapshot=frozen()
        digest,data,controls,native,strict,witness,changes=snapshot
        # Reuse only the exact original V+P grades. Simulate every replacement
        # again, including any circuit already graded in the previous study.
        original,missing=primary.plan(data,controls,native,{})
        require(not missing,'Missing frozen control score')
        dest=OUT/'evaluation'
        dest.mkdir(mode=0o700,exist_ok=True)
        require(dest.resolve()==dest, 'Indirect grading path')
        dataset=Path(os.environ['VE_DATA']).resolve()
        def protocol():
            return dict(runner=score.protocol(digest,dataset,data),control=primary.archive.OLD_CSV,
                        scripts=base.versions(['guarded_score.py','cegis_score.py','examples_export.py']))
        cfg=protocol()
        identity=score.ve.seal(dest/'scoring.json',cfg)
        other={}
        if any(not k.startswith('vev2/') for k in changes):
            other,_=score.study.inputs(False,{k for k in data if not k.startswith('vev2/')},None)
        def evaluate(k):
            return score.evaluate(dest,dataset,other,identity,k,witness[k],changes[k])[0]
        with ThreadPoolExecutor(6) as pool:
            results=dict(zip(changes,pool.map(evaluate,changes),strict=True))
        require(snapshot==frozen() and cfg==protocol(), 'Scoring inputs changed')
        rows={}
        for k in data:
            old=original[k]['baseline']
            rows[k]=dict(baseline=old,strict=results[k] if strict[k]!=native[k] else old,
                         witness=results.get(k,old))
        summary={a:primary.summarize({k:dict(baseline=r['baseline'],final=r[a])
                                    for k,r in rows.items()}) for a in loop.POLICIES}
        score.ve.seal(dest/'scores.json',dict(frozen=digest,protocol=identity,tasks=rows,
                                              simulations=len(changes),summary=summary))
        print(json.dumps(summary,indent=2))


if __name__=='__main__':
    os.umask(0o077)
    grade()
