"""Offline reconstruction of new choices and Lean certificate validation."""
from concurrent.futures import ThreadPoolExecutor
import fcntl
import os
from pathlib import Path
import tempfile

import upgrade_feedback as fb
import upgrade_policy as policy
from upgrade_specs import ROOT, pair, check, require, validate, payload, open_run
from upgrade_prove import u

STAGES=('cap','long','long_checks','split','decomp','decomp_checks','routes','repair','layout')


def sources():
    return dict(stages={s:pair.sha(ROOT/s/'sealed.json') for s in STAGES},
                version=pair.sha(Path(__file__)),feedback=fb.config())


def certify():
    # Intermediate solver attempts can fail. Validate precisely the successful
    # certificates in the stage manifests, including bounded ones.
    files={}
    for stage in ('long_checks','decomp_checks','routes','repair','layout'):
        rows=pair.read(ROOT/stage/'sealed.json')['tasks']
        for k,r in rows.items():
            dest=ROOT/stage/'all'/k
            manifest=r['files']
            hashes=set()
            def collect(v):
                if isinstance(v,dict):
                    if v.get('status') in ('proved','bounded'):
                        hashes.add(v['proof'])
                    for name,field in v.items():
                        if name!='files':
                            collect(field)
                elif isinstance(v,list):
                    for field in v:
                        collect(field)
            if stage!='repair':
                collect(r)
            for file,digest in manifest.items():
                path=dest/file
                if stage=='layout' and path.name=='Proof.lean' and r.get('status')!='proved':
                    continue
                if path.name in ('Proof.lean','TraceRefutation.lean','Refutation.lean',
                                  'Agreement.lean','VisibleReset.lean','Initialized.lean',
                                  'Sequence.lean','Visible.lean') and path.parent.name not in (
                                  'solver','kernel','agent'):
                    require(pair.sha(path)==digest,'Changed certificate')
                    hashes.discard(digest)
                    files[digest]=path
            require(not hashes,'Unbound certificate '+stage+' '+k)
    def verify(path):
        source=path.read_text()
        if path.name=='Sequence.lean':
            rc,log=check.lean._check(source)
            valid=rc==0 and log.startswith("'all_steps' ") and check.lean._trusted(
                log.replace("'all_steps'", "'verified'", 1))
        else:
            valid=check.check_lean(source)[0]
        require(valid,'Cannot recheck '+str(path))
    with ThreadPoolExecutor(18) as pool:
        list(pool.map(verify,files.values()))
    return len(files)


def replay():
    data,stages=policy.load()
    rows=u.gen.check_stage(ROOT/'repair',fb.config(),data.keys())
    def one(key):
        pool,groups,states=stages(key)
        with tempfile.TemporaryDirectory() as td:
            def ask(path,prompt,seed,limit):
                record=pair.read(ROOT/'repair/all'/key/path.name)
                pair.seal(path,record)
                return validate(record,payload('I',prompt,seed,limit))
            row=fb.review(Path(td),pool,groups,states,ask)
            require(row==rows[key],'Changed decision '+key)
            return dict(baseline=pool.control['native'],pool=pool.control['pool'],
                        states=row['states'])
    with ThreadPoolExecutor(16) as workers:
        return dict(zip(data,workers.map(one,data),strict=True))


def freeze():
    with (ROOT/'freeze.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        open_run(ROOT)
        import upgrade_layout as layout
        cfg=sources()
        layout.load(pair.public())
        tasks=replay()
        n=certify()
        require(cfg==sources() and len(tasks)==297,'Configuration drift')
        pair.seal(ROOT/'frozen.json',dict(sources=cfg,tasks=tasks,rechecked=n))
        print('Frozen',len(tasks),'tasks,',n,'distinct Lean certificates rechecked')


if __name__=='__main__':
    os.umask(0o077)
    freeze()
