"""Re-run the paired selection after canonicalizing a self-declared RTL top.

Each completed task in the original run is immutable. Read only its generation
records. Share identical model requests and re-run changed feedback before
opening any benchmark or grading record.
"""
import argparse
import contextlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import re
import time
from unittest.mock import patch

import chipmate_v_lean as run
from chipmate_v_lean import pair, require, ARMS

RAW = run.OUT
OUT = RAW.with_name('chipmate_v_compat')
BASE_CONFIG = run.config
PREPARE = pair.sim.prepare_dut


def normalize(code,top):
    """Normalize a sole top declaration, never an instance of a peer module."""
    original = PREPARE(code,top)
    if original or not code or len(code)>64000 or 'RefModule' not in code:
        return original
    clean = re.sub(r'//[^\n]*|/\*[\s\S]*?\*/',' ',code).strip()
    if (re.findall(r'\bmodule\b',clean)!=['module']
            or not re.search(r'\bmodule\s+RefModule\b',clean)
            or len(re.findall(r'\bendmodule\b',clean))!=1
            or '"' in clean or '\\' in clean):
        return ''
    # normalize_module_name also updates a matching endmodule label.
    # All remaining forbidden identifiers are still rejected by the original guard.
    fixed = pair.sim.cv.normalize_module_name(clean,top)
    return PREPARE(fixed,top)


def config(data):
    cfg = BASE_CONFIG(data)
    cfg['scripts']['chipmate_v_compat.py'] = pair.sha(Path(__file__).resolve())
    cfg['canonicalize_sole_refmodule_declaration'] = True
    return cfg


@contextlib.contextmanager
def adapter():
    # Use only in a standalone process, spanning every worker and the archive audit.
    with patch.object(pair.sim,'prepare_dut',normalize),patch.object(run,'config',config):
        yield


class Shared:
    def __init__(self,key,backend):
        self.key,self.backend = key,backend

    def submit(self,path,prompt,seed):
        prior = RAW/path.relative_to(OUT)
        if prior.is_file():
            row = pair.read(prior)
            payload = dict(model=pair.MODELS[self.key][0],seed=seed,
                           messages=[dict(role='user',content=prompt)],**pair.PARAMS)
            if self.key=='L':
                payload['chat_template_kwargs'] = dict(enable_thinking=False)
            if row['payload']==payload:
                pair.seal(path,row)
        # The original backend validates the complete payload and generates
        # only when the target file does not already exist.
        return self.backend.submit(path,prompt,seed)


def process(key,item,agents,simulator,checks):
    top = pair.sim.stimuli(item['header'],pair.SEED,2).top
    changed = False
    for arm in ARMS:
        for path in (RAW/arm/key).rglob('v[0-9].json'):
            code = pair.prompts.extract_verilog(pair.read(path)['content'])
            if normalize(code,top)!=PREPARE(code,top):
                changed = True
                break
        if changed:
            break
    if changed:
        return run.trajectory(OUT,key,item,agents,simulator,checks),True
    # Only byte-for-byte unaffected trajectories may reuse their internal checks.
    for arm in ARMS:
        base = RAW/arm/key
        dest = OUT/arm/key
        for p in base.rglob('*'):
            require(not p.is_symlink(),'Indirect task record')
            if p.is_file():
                target = dest/p.relative_to(base)
                target.parent.mkdir(parents=True,exist_ok=True)
                if target.exists():
                    require(pair.sha(p)==pair.sha(target),'Changed cached trajectory')
                else:
                    target.write_bytes(p.read_bytes())
    return {a:pair.read(OUT/a/key/'choice.json') for a in ARMS},False


def ready(data,wait):
    pending = set(data)
    while pending:
        available = sorted(k for k in pending if (RAW/'lean'/k/'choice.json').is_file())
        if not available:
            require(wait and not (RAW/'audit.json').exists(),'Incomplete raw inputs')
            time.sleep(3)
        pending.difference_update(available)
        yield from available


def generate(data,workers,wait):
    pair.space(OUT)
    cfg = config(data)
    for arm in ARMS:
        folder = OUT/arm
        folder.mkdir(parents=True,exist_ok=True)
        require(not any((folder/f).exists() for f in ('scores.json','scoring.json','evaluation')),
                'Generation closed')
        pair.seal(folder/'manifest.json',dict(cfg,arm=arm))
        require(run.canonical(pair.read(RAW/arm/'manifest.json'))==
                run.canonical(dict(BASE_CONFIG(data),arm=arm)), 'Raw input settings changed')
    completed, modified = {}, []
    with ExitStack() as stack:
        agents = {role:Shared(k,pair.Inference(k,stack)) for role,k in cfg['roles'].items()}
        sim,checks,active = [stack.enter_context(ThreadPoolExecutor(n)) for n in (14,18,workers)]
        jobs = {}
        for key in ready(data,wait):
            jobs[active.submit(process,key,data[key],agents,sim,checks)] = key
            print('Submitted',len(jobs),key,flush=True)
        for job in as_completed(jobs):
            k = jobs[job]
            completed[k],changed = job.result()
            if changed:
                modified.append(k)
            if len(completed)%20==0 or len(completed)==len(data):
                print('Completed',len(completed),flush=True)
    while wait and not (RAW/'audit.json').is_file():
        time.sleep(2)
    require((RAW/'audit.json').is_file() and config(pair.public())==cfg,'Incomplete source audit')
    for arm in ARMS:
        root = OUT/arm
        pair.seal(root/'frozen.json',dict(manifest_sha256=pair.sha(root/'manifest.json'),
                  tasks={k:completed[k][arm] for k in sorted(data)}))
    pair.seal(OUT/'source.json',dict(updated=sorted(modified),raw_audit_sha256=pair.sha(RAW/'audit.json')))
    run.verify(OUT,data,cfg)


def check_source(data):
    run.verify(RAW,data,BASE_CONFIG(data))
    source = pair.read(OUT/'source.json')
    require(pair.sha(RAW/'audit.json')==source['raw_audit_sha256'],'Raw generation changed')
    reused, fresh = 0, 0
    for arm in ARMS:
        for k in data:
            for p in (OUT/arm/k).rglob('[vr][0-9].json'):
                old = RAW/p.relative_to(OUT)
                if old.exists() and pair.read(old)['payload']==pair.read(p)['payload']:
                    require(pair.read(p)==pair.read(old),'Changed answer to identical prompt')
                    reused+=1
                else:
                    require(k in source['updated'] and arm=='lean' and p.parent.name!='turn_0',
                            'Unexpected new request')
                    fresh+=1
    print('Re-evaluated tasks',len(source['updated']),'reused requests',reused,'new requests',fresh)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase',choices=('generate','audit','export','check','agreement'))
    parser.add_argument('--workers',type=int,default=64,choices=range(1,129),metavar='N')
    parser.add_argument('--wait-for-source',action='store_true')
    args=parser.parse_args()
    os.umask(0o077)
    OUT.mkdir(parents=True,exist_ok=True)
    data=pair.public()
    with (OUT/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if args.phase=='generate':
            with adapter():
                generate(data,args.workers,args.wait_for_source)
        check_source(data)
        if args.phase!='generate':
            with adapter():
                run.verify(OUT,data,config(data))
                if args.phase in ('export','check'):
                    import chipmate_v_report as report
                    result=report.report(OUT,report.DEST.with_name(OUT.name),write=args.phase=='export')
                    print(result['combined']['pass_rate'])
                if args.phase=='agreement':
                    import paired_agreement
                    with patch.object(run,'OUT',OUT):
                        print(paired_agreement.run(OUT))
