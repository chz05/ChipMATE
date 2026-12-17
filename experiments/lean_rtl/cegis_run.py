"""Run or independently reconstruct the eight-task RTL repair pilot without a scorer."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import tempfile

import cegis_loop as loop
import cegis_partner as partners
import cegis_readings as readings
from cegis_readings import u,OUT,READINGS,pair,base,require

SCRIPTS=['cegis_run.py','cegis_loop.py','cegis_state.py','cegis_partner.py',
         'cegis_readings.py','upgrade_layout.py','examples_replay.py','examples_proof.py',
         'upgrade_machine.py','tri_inputs.py','tri_vp.py','tri_import.py','select_base.py',
         'paired_agents.py','select_verify.py','dual_checks.py','proof_kernel.py','mate_sim.py']


def config():
    return dict(readings=pair.sha(READINGS/'sealed.json'),parent=readings.PARENT,
                scripts=base.versions(SCRIPTS),control=pair.sha(base.CONTROL/'sealed.json'),
                v=list(pair.MODELS['V']),p=list(pair.MODELS['P']),lean=list(u.INK),
                max_edits=loop.BUDGET,start=980,request=u.payload('V','',980,4096))


def work(stage,k,item,ctrl,job,reading,ask):
    specs=readings.definitions(k,job,reading)
    partner=partners.partner(k,item,ctrl)
    native=base.pool_codes(k,item,ctrl['turns'])[ctrl['native']]
    require(base.digest(native)==ctrl['pool'][ctrl['native']],'Wrong baseline')
    dest=stage/k
    row=loop.trajectory(dest,k,item,native,specs,partner,ask)
    require('counterexample' in row['history'][0]['statuses'] and
            row['original']==ctrl['pool'][ctrl['native']],'Original disagreement missing')
    require(row['selected']==pair.sha(dest/'Selected.sv'),'Selected source drift')
    return dict(row,files=u.fingerprint(dest))


def run(replay=False):
    with (OUT/'lock').open('a') as lock,ExitStack() as stack:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        data=pair.public()
        jobs,controls=readings.inventory(data)
        second=readings.load(data,jobs)
        cfg=config()
        stage=OUT/'repairs'
        if replay:
            prior=pair.read(OUT/'frozen.json')
            require(prior['manifest']==cfg,'Configuration drift')
            stage=Path(stack.enter_context(tempfile.TemporaryDirectory()))
            def ask(path,prompt,seed,limit):
                rec=pair.read(OUT/'repairs'/path.relative_to(stage))
                pair.seal(path,rec)
                return u.validate(rec,u.payload('V',prompt,seed,limit))
        else:
            u.open_run(OUT)
            pair.seal(OUT/'manifest.json',cfg)
            ask=u.Endpoint('V',stack).ask

        def one(k):
            result=work(stage,k,data[k],controls[k],jobs[k],second[k],ask)
            print(k,result['reason'],result['attempts'],[v['statuses'] for v in result['history']],flush=True)
            if replay:
                require(result==prior['tasks'][k] and result['files']==u.fingerprint(OUT/'repairs'/k),
                        'Replay failed '+k)
            return result

        with ThreadPoolExecutor(8) as pool:
            tasks=dict(zip(jobs,pool.map(one,jobs),strict=True))
        require(cfg==config() and controls==base.verify(data) and second==readings.load(data,jobs),
                'Inputs changed')
        all_designs={k:r['pool'][r['native']] for k,r in controls.items()}
        all_designs.update({k:v['selected'] for k,v in tasks.items()})
        record=dict(manifest=cfg,tasks=tasks,selected=all_designs)
        if replay:
            require(record==prior,'Frozen result changed')
            print('Replayed all decisions and proofs')
        else:
            u.open_run(OUT)
            pair.seal(OUT/'frozen.json',record)
            print('Frozen',len(tasks),'repairs and',len(all_designs),'choices')


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument('--replay',action='store_true')
    run(parser.parse_args().replay)
